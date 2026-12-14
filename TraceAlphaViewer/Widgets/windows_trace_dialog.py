"""Dialogues Windows natifs avec tri explicite par date de modification."""
import ctypes as C
from ctypes import wintypes as W
from contextlib import contextmanager
import os
from uuid import UUID


class GUID(C.Structure):
    _fields_ = [('data', C.c_ubyte * 16)]

    @classmethod
    def parse(cls, value):
        return cls.from_buffer_copy(UUID(value).bytes_le)


class PropertyKey(C.Structure):
    _fields_ = [('fmtid', GUID), ('pid', W.DWORD)]


class SortColumn(C.Structure):
    _fields_ = [('key', PropertyKey), ('direction', C.c_int)]


class FilterSpec(C.Structure):
    _fields_ = [('name', W.LPCWSTR), ('pattern', W.LPCWSTR)]


IID_UNKNOWN = GUID.parse('00000000-0000-0000-c000-000000000046')
IID_EVENTS = GUID.parse('973510db-7d7f-452b-8975-74a85828d354')
IID_PROVIDER = GUID.parse('6d5140c1-7436-11ce-8034-00aa006009fa')
SID_FOLDER_VIEW = GUID.parse('cde725b0-ccc9-4519-917e-325d72fab4ce')
IID_FOLDER_VIEW2 = GUID.parse('1af3a467-214f-4298-908e-06b03e0b39f9')
IID_SHELL_ITEM = GUID.parse('43826d1e-e718-42ee-bc55-a1e261c37bfe')
IID_OPEN_DIALOG = GUID.parse('d57c7288-d4ad-4768-be02-9d969532d960')
CLSID_OPEN_DIALOG = GUID.parse('dc1c5a9c-e88a-4dde-a5a1-60f82a20aef7')
CLIENT_GUID = GUID.parse('3cce966e-4235-4bad-9849-791f6ead17da')
DATE_MODIFIED = PropertyKey(GUID.parse('b725f130-47ef-101a-a5f1-02608c9eebac'), 14)
ITEM_NAME = PropertyKey(GUID.parse('b725f130-47ef-101a-a5f1-02608c9eebac'), 10)


def _check(result):
    if result < 0:
        raise OSError(f'Appel Windows impossible (0x{result & 0xffffffff:08X}).')
    return result


def _call(pointer, slot, argtypes=(), *args):
    """Slots des interfaces du SDK Windows ShObjIdl_core.h."""
    table = C.cast(pointer, C.POINTER(C.POINTER(C.c_void_p))).contents
    method = C.WINFUNCTYPE(C.c_long, C.c_void_p, *argtypes)(table[slot])
    return method(pointer, *args)


@contextmanager
def _interface(pointer, iid, service=None):
    result = C.c_void_p()
    if service is None:
        _check(_call(pointer, 0, (C.c_void_p, C.c_void_p), C.byref(iid), C.byref(result)))
    else:
        _check(_call(pointer, 3, (C.c_void_p, C.c_void_p, C.c_void_p),
                     C.byref(service), C.byref(iid), C.byref(result)))
    try:
        yield result
    finally:
        _call(result, 2)


def _sort_view(dialog):
    with _interface(dialog, IID_PROVIDER) as provider:
        with _interface(provider, IID_FOLDER_VIEW2, SID_FOLDER_VIEW) as view:
            # Vue Détails native, sans regroupement susceptible de masquer le tri.
            _check(_call(view, 4, (W.UINT,), 4))
            _check(_call(view, 17, (C.c_void_p, W.BOOL), C.byref(PropertyKey()), False))
            # Le second critère conserve les dossiers devant les fichiers.
            columns = (SortColumn * 2)(SortColumn(DATE_MODIFIED, -1), SortColumn(ITEM_NAME, 1))
            _check(_call(view, 27, (C.c_void_p, C.c_int), columns, 2))
            actual = (SortColumn * 2)()
            _check(_call(view, 28, (C.c_void_p, C.c_int), actual, 2))
            if bytes(actual) != bytes(columns):
                raise OSError('Windows n’a pas appliqué le tri par date décroissante.')


class _EventSink:
    """Garde les callbacks COM vivants jusqu'à Unadvise, sur le thread UI."""
    def __init__(self):
        self.references = 1
        self.sort_error = None
        self.sorted = False
        self._sorting = False
        signatures = [
            (C.c_long, (C.c_void_p, C.c_void_p), self._query),
            (W.ULONG, (), self._addref),
            (W.ULONG, (), self._release),
            (C.c_long, (C.c_void_p,), self._selection),
            (C.c_long, (C.c_void_p, C.c_void_p), self._changing),
            (C.c_long, (C.c_void_p,), self._folder_change),
            (C.c_long, (C.c_void_p,), self._selection),
            (C.c_long, (C.c_void_p, C.c_void_p, C.c_void_p), self._response),
            (C.c_long, (C.c_void_p,), self._folder_change),
            (C.c_long, (C.c_void_p, C.c_void_p, C.c_void_p), self._response),
        ]
        self.callbacks = [C.WINFUNCTYPE(restype, C.c_void_p, *args)(method)
                          for restype, args, method in signatures]
        self.table = (C.c_void_p * len(self.callbacks))(
            *(C.cast(callback, C.c_void_p).value for callback in self.callbacks))
        self.object = C.c_void_p(C.addressof(self.table))
        self.pointer = C.cast(C.byref(self.object), C.c_void_p)

    def _query(self, this, iid, output):
        target = C.cast(output, C.POINTER(C.c_void_p))
        if C.string_at(iid, 16) in (bytes(IID_UNKNOWN), bytes(IID_EVENTS)):
            target[0] = self.pointer.value
            self.references += 1
            return 0
        target[0] = None
        return -2147467262  # E_NOINTERFACE

    def _addref(self, this):
        self.references += 1
        return self.references

    def _release(self, this):
        self.references -= 1
        return self.references

    def _selection(self, this, dialog):
        if not self.sorted:
            self._folder_change(this, dialog)
        return 0

    def _changing(self, this, dialog, folder):
        self.sorted = False
        return 0

    def _response(self, this, dialog, item, output):
        C.cast(output, C.POINTER(C.c_int))[0] = 0
        return 0

    def _folder_change(self, this, dialog):
        if self._sorting:
            return 0
        self._sorting = True
        try:
            _sort_view(dialog)
            self.sorted = True
            self.sort_error = None
        except Exception as exc:
            # Aucune exception Python ne doit traverser un callback COM.
            self.sorted = False
            self.sort_error = str(exc)
        finally:
            self._sorting = False
        return 0


class _NativeDialog:
    def __init__(self, initialdir, title, folders_only):
        self.ole = C.OleDLL('ole32')
        self.shell = C.OleDLL('shell32')
        self.dialog = C.c_void_p()
        self.cookie = W.DWORD()
        self.advised = False
        self.initialized = False
        self.sink = None
        self.ole.CoInitializeEx.argtypes = [C.c_void_p, W.DWORD]
        self.ole.CoCreateInstance.argtypes = [C.c_void_p, C.c_void_p, W.DWORD, C.c_void_p, C.c_void_p]
        self.ole.CoTaskMemFree.argtypes = [C.c_void_p]
        self.shell.SHCreateItemFromParsingName.argtypes = [W.LPCWSTR, C.c_void_p, C.c_void_p, C.c_void_p]
        try:
            _check(self.ole.CoInitializeEx(None, 2))
            self.initialized = True
            _check(self.ole.CoCreateInstance(C.byref(CLSID_OPEN_DIALOG), None, 1,
                                             C.byref(IID_OPEN_DIALOG), C.byref(self.dialog)))
            _check(_call(self.dialog, 24, (C.c_void_p,), C.byref(CLIENT_GUID)))
            options = W.DWORD()
            _check(_call(self.dialog, 10, (C.c_void_p,), C.byref(options)))
            flags = options.value | 0x8 | 0x40 | 0x800 | 0x1000
            if folders_only:
                flags |= 0x20
            _check(_call(self.dialog, 9, (W.DWORD,), flags))
            _check(_call(self.dialog, 17, (W.LPCWSTR,), title))
            if not folders_only:
                filters = (FilterSpec * 4)(
                    FilterSpec('Traces AlphaV2', '*.old;*.txt'),
                    FilterSpec('Trace .old', '*.old'), FilterSpec('Trace .txt', '*.txt'),
                    FilterSpec('Tous les fichiers', '*.*'))
                _check(_call(self.dialog, 4, (W.UINT, C.c_void_p), 4, filters))
            folder = C.c_void_p()
            _check(self.shell.SHCreateItemFromParsingName(str(initialdir), None,
                                                          C.byref(IID_SHELL_ITEM), C.byref(folder)))
            try:
                _check(_call(self.dialog, 12, (C.c_void_p,), folder))
            finally:
                _call(folder, 2)
            self.sink = _EventSink()
            _check(_call(self.dialog, 7, (C.c_void_p, C.c_void_p),
                         self.sink.pointer, C.byref(self.cookie)))
            self.advised = True
        except Exception:
            self.close()
            raise

    def show(self, owner):
        result = _call(self.dialog, 3, (W.HWND,), owner)
        if result & 0xffffffff == 0x800704C7:
            return ''
        _check(result)
        item = C.c_void_p()
        _check(_call(self.dialog, 20, (C.c_void_p,), C.byref(item)))
        name = C.c_void_p()
        try:
            _check(_call(item, 5, (W.DWORD, C.c_void_p), 0x80058000, C.byref(name)))
            return C.wstring_at(name)
        finally:
            if name:
                self.ole.CoTaskMemFree(name)
            _call(item, 2)

    def close(self):
        if self.dialog:
            if self.advised:
                _call(self.dialog, 8, (W.DWORD,), self.cookie)
                self.advised = False
            _call(self.dialog, 2)
            self.dialog = C.c_void_p()
        if self.initialized:
            self.ole.CoUninitialize()
            self.initialized = False


def ask_trace_path(parent, initialdir, folders_only=False):
    from tkinter import filedialog, messagebox
    title = 'Ouvrir un dossier de traces AlphaV2' if folders_only else 'Ouvrir une trace AlphaV2'
    if os.name != 'nt':
        if folders_only:
            return filedialog.askdirectory(parent=parent, title=title, initialdir=initialdir)
        return filedialog.askopenfilename(parent=parent, title=title, initialdir=initialdir,
            filetypes=[('Traces AlphaV2', '*.old *.txt'), ('Tous les fichiers', '*.*')])
    try:
        native = _NativeDialog(initialdir, title, folders_only)
        try:
            user = C.WinDLL('user32')
            user.GetAncestor.argtypes = [W.HWND, W.UINT]
            user.GetAncestor.restype = W.HWND
            owner = user.GetAncestor(parent.winfo_toplevel().winfo_id(), 2)
            path = native.show(owner)
            if path and not native.sink.sorted:
                messagebox.showwarning('Tri des traces', native.sink.sort_error or
                    'Windows n’a pas confirmé le tri par date décroissante.', parent=parent)
            return path
        finally:
            native.close()
    except OSError as exc:
        messagebox.showerror('Ouverture des traces', str(exc), parent=parent)
        return ''
