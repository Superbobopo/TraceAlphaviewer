"""Réception OLE de fichiers locaux ou virtuels, sans lecture de trace dans Tk."""
import ctypes as C
from ctypes import wintypes as W
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
import threading

from Models.report_storage import desktop_reports_dir
from Models.trace_archive import ARCHIVE_SUFFIXES, discard_archive, extract_trace_archive
from Models.trace_import import (ImportCancelled, check_cancelled, receive_trace,
                                 recovery_root, trace_pharmacy_directory, validate_trace_name, validate_windows_name)
from Widgets.windows_trace_dialog import GUID, IID_UNKNOWN, IID_SHELL_ITEM, _call, _check


IID_DATA = GUID.parse('0000010e-0000-0000-c000-000000000046')
IID_DROP = GUID.parse('00000122-0000-0000-c000-000000000046')
IID_PROGRESS = GUID.parse('04b0f1a7-9490-44bc-96e1-4296a31252e2')
IID_ASYNC = GUID.parse('3d8b0590-f691-11d2-8ea9-006097df5bd4')
IID_OPERATION = GUID.parse('947aab5f-0a5c-4c13-b4d6-4bf7836fc9f8')
CLSID_OPERATION = GUID.parse('3ad05575-8857-4850-9277-11b85bdb8e09')
CANCELLED = -2147023673


class FormatEtc(C.Structure):
    _fields_ = [('format', W.WORD), ('target', C.c_void_p), ('aspect', W.DWORD),
                ('index', W.LONG), ('medium', W.DWORD)]


class Medium(C.Structure):
    _fields_ = [('kind', W.DWORD), ('value', C.c_void_p), ('owner', C.c_void_p)]


class FileDescriptorW(C.Structure):
    _fields_ = [('flags', W.DWORD), ('clsid', GUID), ('size', W.LONG * 2),
                ('point', W.LONG * 2), ('attributes', W.DWORD), ('times', W.FILETIME * 3),
                ('high', W.DWORD), ('low', W.DWORD), ('name', W.WCHAR * 260)]


class FileDescriptorA(C.Structure):
    _fields_ = FileDescriptorW._fields_[:-1] + [('name', C.c_char * 260)]


@dataclass(frozen=True)
class FileSource:
    name: str
    path: Path | None = None
    size: int | None = None


class WindowsApi:
    def __init__(self):
        self.ole = C.OleDLL('ole32')
        self.user = C.WinDLL('user32', use_last_error=True)
        self.shell = C.OleDLL('shell32')
        self.kernel = C.WinDLL('kernel32', use_last_error=True)
        for name, args in {
            'OleInitialize': [C.c_void_p],
            'OleGetClipboard': [C.c_void_p],
            'RegisterDragDrop': [W.HWND, C.c_void_p],
            'RevokeDragDrop': [W.HWND],
            'CoMarshalInterThreadInterfaceInStream': [C.c_void_p, C.c_void_p, C.c_void_p],
            'CoGetInterfaceAndReleaseStream': [C.c_void_p, C.c_void_p, C.c_void_p],
            'CoCreateInstance': [C.c_void_p, C.c_void_p, W.DWORD, C.c_void_p, C.c_void_p],
            'ReleaseStgMedium': [C.c_void_p],
        }.items():
            getattr(self.ole, name).argtypes = args
        self.ole.ReleaseStgMedium.restype = None
        self.ole.OleUninitialize.argtypes = []
        self.ole.OleUninitialize.restype = None
        self.shell.DragQueryFileW.argtypes = [W.HANDLE, W.UINT, W.LPWSTR, W.UINT]
        self.shell.DragQueryFileW.restype = W.UINT
        self.shell.SHCreateItemFromParsingName.argtypes = [W.LPCWSTR, C.c_void_p, C.c_void_p, C.c_void_p]
        self.user.RegisterClipboardFormatW.argtypes = [W.LPCWSTR]
        self.user.RegisterClipboardFormatW.restype = W.UINT
        self.kernel.GlobalLock.argtypes = [W.HGLOBAL]
        self.kernel.GlobalLock.restype = C.c_void_p
        self.kernel.GlobalUnlock.argtypes = [W.HGLOBAL]
        self.kernel.GlobalSize.argtypes = [W.HGLOBAL]
        self.kernel.GlobalSize.restype = C.c_size_t


@contextmanager
def get_medium(api, data, format_id):
    medium = Medium()
    request = FormatEtc(format_id, None, 1, -1, 1)
    _check(_call(data, 3, (C.c_void_p, C.c_void_p), C.byref(request), C.byref(medium)))
    try:
        if medium.kind != 1 or not medium.value:
            raise OSError('Format de fichier Windows non exploitable.')
        yield medium.value
    finally:
        api.ole.ReleaseStgMedium(C.byref(medium))


def supports(data, format_id):
    request = FormatEtc(format_id, None, 1, -1, 1)
    return _call(data, 5, (C.c_void_p,), C.byref(request)) == 0


def _validate_received_name(name):
    name = validate_windows_name(name)
    return name if Path(name).suffix.casefold() in ARCHIVE_SUFFIXES else validate_trace_name(name)


def describe_source(api, data):
    has_paths = supports(data, 15)
    if has_paths:
        with get_medium(api, data, 15) as handle:
            if api.shell.DragQueryFileW(handle, 0xffffffff, None, 0) != 1:
                raise ValueError('Collez ou déposez un seul fichier à la fois.')
            length = api.shell.DragQueryFileW(handle, 0, None, 0)
            buffer = C.create_unicode_buffer(length + 1)
            api.shell.DragQueryFileW(handle, 0, buffer, length + 1)
            path = Path(buffer.value)
            name = _validate_received_name(path.name)
            if path.is_dir():
                raise ValueError('Déposez un fichier de trace, pas un dossier.')
            if path.is_file():
                return FileSource(name, path, path.stat().st_size)
    # Les fichiers distants peuvent fournir du contenu sans chemin local existant.
    for format_name, descriptor_type in [('FileGroupDescriptorW', FileDescriptorW),
                                          ('FileGroupDescriptor', FileDescriptorA)]:
        format_id = api.user.RegisterClipboardFormatW(format_name)
        if not supports(data, format_id):
            continue
        with get_medium(api, data, format_id) as handle:
            length = api.kernel.GlobalSize(handle)
            address = api.kernel.GlobalLock(handle)
            if not address:
                raise C.WinError(C.get_last_error())
            try:
                if length < 4 or C.c_uint32.from_address(address).value != 1:
                    raise ValueError('Collez ou déposez un seul fichier à la fois.')
                if length < 4 + C.sizeof(descriptor_type):
                    raise OSError('Description du fichier distant incomplète.')
                item = descriptor_type.from_buffer_copy(C.string_at(address + 4, C.sizeof(descriptor_type)))
                if item.flags & 4 and item.attributes & 0x10:
                    raise ValueError('Déposez un fichier de trace, pas un dossier.')
                name = item.name if descriptor_type is FileDescriptorW else item.name.decode('mbcs')
                size = (item.high << 32) | item.low if item.flags & 0x40 else None
                return FileSource(_validate_received_name(name), size=size)
            finally:
                api.kernel.GlobalUnlock(handle)
    if not has_paths:
        raise ValueError('Copiez une trace .old ou .txt ou une archive .zip ou .rar dans l’Explorateur. '
                         'Avec TeamViewer, le transfert de fichiers doit être disponible.')
    raise OSError('Le fichier n’est pas accessible sur ce poste. '
                  'Vérifiez le transfert de fichiers TeamViewer, puis recopiez la trace.')


class ComSink:
    """Propriétaire Python des pointeurs et callbacks COM."""
    def __init__(self, iid, methods):
        self.iid = iid
        self.references = 1
        signatures = [(C.c_long, (C.c_void_p, C.c_void_p), self.query),
                      (W.ULONG, (), self.addref), (W.ULONG, (), self.release)]
        signatures += [(C.c_long, args, method) for args, method in methods]
        self.callbacks = [C.WINFUNCTYPE(result, C.c_void_p, *args)(method)
                          for result, args, method in signatures]
        self.table = (C.c_void_p * len(self.callbacks))(
            *(C.cast(callback, C.c_void_p).value for callback in self.callbacks))
        self.object = C.c_void_p(C.addressof(self.table))
        self.pointer = C.cast(C.byref(self.object), C.c_void_p)

    def query(self, this, iid, output):
        target = C.cast(output, C.POINTER(C.c_void_p))
        if C.string_at(iid, 16) in (bytes(self.iid), bytes(IID_UNKNOWN)):
            target[0] = self.pointer.value
            self.references += 1
            return 0
        target[0] = None
        return -2147467262

    def addref(self, this):
        self.references += 1
        return self.references

    def release(self, this):
        self.references -= 1
        return self.references


class CopyProgress(ComSink):
    def __init__(self, cancel):
        self.cancel = cancel
        self.error = None
        ptr, uint, text, hr = C.c_void_p, W.DWORD, W.LPCWSTR, C.c_long
        super().__init__(IID_PROGRESS, [
            ((), self.pre), ((hr,), self.finish),
            ((uint, ptr, text), self.pre), ((uint, ptr, text, hr, ptr), self.post),
            ((uint, ptr, ptr, text), self.pre), ((uint, ptr, ptr, text, hr, ptr), self.post),
            ((uint, ptr, ptr, text), self.pre), ((uint, ptr, ptr, text, hr, ptr), self.post),
            ((uint, ptr), self.pre), ((uint, ptr, hr, ptr), self.post),
            ((uint, ptr, text), self.pre), ((uint, ptr, text, text, uint, hr, ptr), self.post),
            ((W.UINT, W.UINT), self.pre), ((), self.pre), ((), self.pre), ((), self.pre)])

    def pre(self, this, *args):
        return CANCELLED if self.cancel.is_set() else 0

    def post(self, this, *args):
        result = args[-2]
        if result < 0:
            self.error = result
        return self.pre(this)

    def finish(self, this, result):
        if result < 0:
            self.error = result
        return 0


def shell_copy(api, data, destination, cancel):
    operation, folder = C.c_void_p(), C.c_void_p()
    cookie = W.DWORD()
    advised = False
    sink = CopyProgress(cancel)
    try:
        _check(api.ole.CoCreateInstance(C.byref(CLSID_OPERATION), None, 1,
                                        C.byref(IID_OPERATION), C.byref(operation)))
        _check(api.shell.SHCreateItemFromParsingName(str(destination), None,
                                                    C.byref(IID_SHELL_ITEM), C.byref(folder)))
        _check(_call(operation, 5, (W.DWORD,), 0x614))
        _check(_call(operation, 3, (C.c_void_p, C.c_void_p), sink.pointer, C.byref(cookie)))
        advised = True
        _check(_call(operation, 17, (C.c_void_p, C.c_void_p), data, folder))
        _check(_call(operation, 21))
        aborted = W.BOOL()
        _check(_call(operation, 22, (C.c_void_p,), C.byref(aborted)))
        check_cancelled(cancel)
        if aborted.value:
            raise OSError('Le transfert a été interrompu avant la réception complète du fichier.')
        if sink.error is not None:
            _check(sink.error)
    finally:
        if advised:
            _call(operation, 4, (W.DWORD,), cookie)
        if folder:
            _call(folder, 2)
        if operation:
            _call(operation, 2)


def import_data(api, data, dropped, cancel, destination_factory=None, progress=None):
    check_cancelled(cancel)
    source = describe_source(api, data)
    check_cancelled(cancel)
    is_archive = Path(source.name).suffix.casefold() in ARCHIVE_SUFFIXES
    if dropped and not is_archive and source.path is not None:
        return source.path.resolve()
    destination = (destination_factory() if destination_factory else
                   desktop_reports_dir().parent / 'trace alpha').resolve()
    if is_archive and source.path is not None:
        return extract_trace_archive(source.path, cancel, progress, destination=destination)
    if source.path is not None:
        local = source.path.resolve()
        if local.is_relative_to(destination) and local.parent != destination:
            if recovery_root(local) is not None:
                return local
            pharmacy = trace_pharmacy_directory(local, destination)
            check_cancelled(cancel)
            if local.parent == pharmacy:
                return local
    def copy(stage):
        try:
            shell_copy(api, data, stage, cancel)
        except OSError:
            check_cancelled(cancel)
            if source.path is not None:
                raise
            # Certains fournisseurs virtuels ne sont pas reconnus par le Shell.
            for item in stage.iterdir():
                if item.name != source.name or not item.is_file() or item.is_symlink():
                    raise OSError('Contenu inattendu dans le transfert Windows.')
                item.unlink()
            copy_virtual_contents(api, data, stage / source.name, source.size, cancel)
    if is_archive:
        with TemporaryDirectory(prefix='TraceAlphaViewer-reception-') as temporary:
            stage = Path(temporary)
            copy(stage)
            check_cancelled(cancel)
            path = stage / source.name
            if list(stage.iterdir()) != [path] or path.is_symlink() or not path.is_file():
                raise OSError('Le transfert n’a pas fourni une archive complète.')
            if source.size is not None and path.stat().st_size != source.size:
                raise OSError('La taille de l’archive reçue diffère de la taille annoncée.')
            return extract_trace_archive(path, cancel, progress, destination=destination)
    return receive_trace(source.name, destination, copy, cancel, source.size)


def copy_virtual_contents(api, data, target, expected_size, cancel):
    format_id = api.user.RegisterClipboardFormatW('FileContents')
    request = FormatEtc(format_id, None, 1, 0, 5)
    medium = Medium()
    try:
        _check(_call(data, 3, (C.c_void_p, C.c_void_p), C.byref(request), C.byref(medium)))
    except OSError as exc:
        raise OSError('Le fournisseur distant ne peut pas transmettre le fichier. '
                      'Vérifiez le transfert de fichiers TeamViewer et recopiez la trace. ' + str(exc)) from exc
    try:
        with target.open('xb') as output:
            if medium.kind == 4 and medium.value:
                buffer = C.create_string_buffer(1024 * 1024)
                while True:
                    check_cancelled(cancel)
                    count = W.ULONG()
                    result = _call(medium.value, 3, (C.c_void_p, W.ULONG, C.c_void_p),
                                   buffer, len(buffer), C.byref(count))
                    _check(result)
                    if count.value > len(buffer):
                        raise OSError('Taille de bloc distant invalide.')
                    output.write(buffer.raw[:count.value])
                    if result == 1 or count.value == 0:
                        break
            elif medium.kind == 1 and medium.value:
                size = api.kernel.GlobalSize(medium.value)
                if expected_size is not None:
                    if size < expected_size:
                        raise OSError('Contenu du fichier distant tronqué.')
                    size = expected_size
                address = api.kernel.GlobalLock(medium.value)
                if not address:
                    raise C.WinError(C.get_last_error())
                try:
                    for offset in range(0, size, 1024 * 1024):
                        check_cancelled(cancel)
                        output.write(C.string_at(address + offset, min(1024 * 1024, size - offset)))
                finally:
                    api.kernel.GlobalUnlock(medium.value)
            else:
                raise OSError('Le fournisseur distant ne fournit pas le contenu du fichier.')
    finally:
        api.ole.ReleaseStgMedium(C.byref(medium))


class DropTarget(ComSink):
    def __init__(self, receiver):
        self.receiver = receiver
        self.acceptable = False
        super().__init__(IID_DROP, [
            ((C.c_void_p, W.DWORD, W.POINT, C.c_void_p), self.enter),
            ((W.DWORD, W.POINT, C.c_void_p), self.over), ((), self.leave),
            ((C.c_void_p, W.DWORD, W.POINT, C.c_void_p), self.drop)])

    def effect(self, output, allowed):
        value = C.cast(output, C.POINTER(W.DWORD))
        value[0] = 1 if allowed and value[0] & 1 and self.receiver.available else 0

    def enter(self, this, data, keys, point, output):
        try:
            self.acceptable = any(supports(data, kind) for kind in self.receiver.formats)
            if not self.acceptable and self.receiver.available:
                self.receiver.report('Déposez une trace .old ou .txt ou une archive .zip ou .rar.')
            self.effect(output, self.acceptable)
        except Exception as exc:
            self.acceptable = False
            self.effect(output, False)
            self.receiver.report(str(exc))
        return 0

    def over(self, this, keys, point, output):
        self.effect(output, self.acceptable)
        return 0

    def leave(self, this):
        self.acceptable = False
        return 0

    def drop(self, this, data, keys, point, output):
        effect = C.cast(output, C.POINTER(W.DWORD))
        try:
            effect[0] = 1 if effect[0] & 1 and self.receiver.start(data, dropped=True) else 0
        except Exception as exc:
            effect[0] = 0
            self.receiver.report(str(exc))
        self.acceptable = False
        return 0


def _query(pointer, iid):
    result = C.c_void_p()
    _check(_call(pointer, 0, (C.c_void_p, C.c_void_p), C.byref(iid), C.byref(result)))
    return result


def _async_start(data):
    try:
        capability = _query(data, IID_ASYNC)
    except OSError:
        return False
    try:
        _check(_call(capability, 3, (W.BOOL,), True))
        _check(_call(capability, 5, (C.c_void_p,), None))
        return True
    finally:
        _call(capability, 2)


def _async_end(data, success):
    capability = _query(data, IID_ASYNC)
    try:
        _check(_call(capability, 7, (C.c_long, C.c_void_p, W.DWORD),
                     0 if success else CANCELLED, None, 1 if success else 0))
    finally:
        _call(capability, 2)


class WindowsTraceReceiver:
    """Une réception à la fois ; les résultats passent par la file UI fournie."""
    def __init__(self, hwnd, post, on_started, on_finished, on_error, destination_factory=None, *, on_progress=None):
        self.api = WindowsApi()
        self.hwnd = hwnd
        self.post = post
        self.on_started = on_started
        self.on_finished = on_finished
        self.on_error = on_error
        self.on_progress = on_progress
        self.destination_factory = destination_factory
        self.busy = False
        self.enabled = True
        self.closed = False
        self.cancel = threading.Event()
        self.token = 0
        self._registered = False
        self._initialized = False
        try:
            _check(self.api.ole.OleInitialize(None))
            self._initialized = True
            self.formats = (15, self.api.user.RegisterClipboardFormatW('FileGroupDescriptorW'),
                            self.api.user.RegisterClipboardFormatW('FileGroupDescriptor'))
            self.target = DropTarget(self)
            _check(self.api.ole.RegisterDragDrop(hwnd, self.target.pointer))
            self._registered = True
        except Exception:
            self.close()
            raise

    @property
    def available(self):
        return self.enabled and not self.closed and not self.busy

    def report(self, error):
        if not self.closed:
            self.post(self.on_error, self, error)

    def paste(self):
        if not self.available:
            return
        data = C.c_void_p()
        try:
            _check(self.api.ole.OleGetClipboard(C.byref(data)))
            if not data:
                raise ValueError('Le presse-papiers ne contient aucun fichier.')
            self.start(data, dropped=False)
        except OSError as exc:
            self.report('Presse-papiers indisponible. Recopiez le fichier puis réessayez. ' + str(exc))
        except ValueError as exc:
            self.report(str(exc))
        finally:
            if data:
                _call(data, 2)

    def start(self, data, dropped):
        if not self.available:
            return False
        stream = C.c_void_p()
        asynchronous = _async_start(data) if dropped else False
        try:
            _check(self.api.ole.CoMarshalInterThreadInterfaceInStream(
                C.byref(IID_DATA), data, C.byref(stream)))
        except Exception:
            if asynchronous:
                _async_end(data, False)
            raise
        self.token += 1
        token = self.token
        self.cancel = threading.Event()
        self.busy = True
        self.post(self.on_started, self, token)
        try:
            threading.Thread(target=self._run, args=(stream, dropped, asynchronous, token, self.cancel),
                             name='Réception trace', daemon=True).start()
        except Exception as exc:
            restored = C.c_void_p()
            try:
                self.api.ole.CoGetInterfaceAndReleaseStream(stream, C.byref(IID_DATA), C.byref(restored))
            except OSError:
                pass
            finally:
                if restored:
                    _call(restored, 2)
                if asynchronous:
                    try:
                        _async_end(data, False)
                    except OSError:
                        pass
            self.post(self.on_finished, self, token, None,
                      'Impossible de démarrer la réception : ' + str(exc), None)
            return False
        return True

    def _run(self, stream, dropped, asynchronous, token, cancel):
        api = WindowsApi()
        data = C.c_void_p()
        initialized = False
        path, error = None, None
        try:
            _check(api.ole.OleInitialize(None))
            initialized = True
            saved_stream, stream = stream, None
            _check(api.ole.CoGetInterfaceAndReleaseStream(saved_stream, C.byref(IID_DATA), C.byref(data)))
            def progress(message):
                self.post(self.on_progress, self, token, message)

            path = import_data(api, data, dropped, cancel, self.destination_factory, progress if self.on_progress else None)
            if cancel.is_set():
                discard_archive(path)
                path = None
        except ImportCancelled:
            pass
        except Exception as exc:
            error = 'Impossible de recevoir la trace : ' + str(exc)
        finally:
            if data:
                if asynchronous:
                    try:
                        _async_end(data, path is not None and not cancel.is_set())
                    except OSError:
                        pass
                _call(data, 2)
            if initialized:
                api.ole.OleUninitialize()
            # Un stream non consommé est libéré dans son appartement d'origine.
            self.post(self.on_finished, self, token, path, error, stream)

    def complete(self, token, stream=None):
        if stream:
            data = C.c_void_p()
            try:
                self.api.ole.CoGetInterfaceAndReleaseStream(stream, C.byref(IID_DATA), C.byref(data))
            finally:
                if data:
                    _call(data, 2)
        if self.closed or token != self.token:
            return False
        self.busy = False
        return not self.cancel.is_set()

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.enabled = False
        self.cancel.set()
        if self._registered:
            try:
                self.api.ole.RevokeDragDrop(self.hwnd)
            except OSError:
                # Le HWND peut avoir déjà disparu pendant la fermeture de Tk.
                pass
            finally:
                self._registered = False
        if self._initialized:
            self.api.ole.OleUninitialize()
            self._initialized = False
