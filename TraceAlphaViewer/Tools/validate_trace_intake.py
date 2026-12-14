"""Valide la réception locale et OLE sur fichiers fictifs, sans presse-papiers réel."""
import ctypes as C
from pathlib import Path
from datetime import date
from struct import pack
from queue import Queue, Empty
import sys
import stat
import threading
import time
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from zipfile import BadZipFile, ZipFile, ZipInfo
from zlib import crc32

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Models.trace_import import ImportCancelled, receive_trace, validate_trace_name
from Models.trace_archive import archive_root, discard_archive, extract_trace_archive
from Widgets import trace_file_receiver as native


_ALPHA = b'01|09:00:00.0 OUVERTURE DE LA TRACE le 01/12/2026\r\n'
_OMEGA = b'01|09:00:00.0 GRIPPER GET FICTIF\r\n'


def _recovery(root, pharmacy, number=1):
    return root / pharmacy / date.today().isoformat() / f'Recuperation_{number:03d}'


def _fixture_archive(path, entries):
    if path.suffix == '.zip':
        with ZipFile(path, 'w') as archive:
            for name, content in entries:
                archive.writestr(name, content)
        return

    def header(kind, flags, body=b''):
        data = pack('<BHH', kind, flags, len(body) + 7) + body
        return pack('<H', crc32(data) & 0xffff) + data

    # Archive RAR4 fictive en mode stocké, générée sans outil externe.
    with path.open('wb') as archive:
        archive.write(b'Rar!\x1a\x07\x00' + header(0x73, 0, bytes(6)))
        for name, content in entries:
            name = name.encode('ascii')
            body = pack('<IIBIIBBHI', len(content), len(content), 2, crc32(content),
                        0, 20, 0x30, len(name), 0x20)
            archive.write(header(0x74, 0x8000, body + name) + content)
        archive.write(header(0x7b, 0))


class ArchiveTests(unittest.TestCase):
    def test_persistent_archive_unknown_and_conflicting_pharmacies(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / 'recovery.zip'
            destination = root / 'trace alpha'
            first = _ALPHA + b'01|09:00:00.1 ouverture de la base BASEALPHA1_FICTIVE.MDB\r\n'
            second = _ALPHA + b'01|09:00:00.1 ouverture de la base BASEALPHA1_AUTRE.MDB\r\n'
            _fixture_archive(path, [('alpha/first.old', first), ('alpha/second.old', second)])
            with self.assertRaisesRegex(ValueError, 'Plusieurs pharmacies'):
                extract_trace_archive(path, threading.Event(), destination=destination)
            self.assertEqual(list(destination.rglob('*.old')), [])
            self.assertEqual(list((destination/'.trace_work').iterdir()), [])
            _fixture_archive(path, [('alpha/trace.old', _ALPHA), ('robot/trace.old', _OMEGA)])
            recovered = extract_trace_archive(path, threading.Event(), destination=destination)
            self.assertEqual(recovered, _recovery(destination, 'Pharmacie non identifiée')/'alpha'/'trace.old')
            self.assertTrue(path.is_file())

    def test_bad_paths_links_collisions_and_invalid_archives(self):
        link = ZipInfo('alias.old')
        link.create_system, link.external_attr = 3, (stat.S_IFLNK | 0o777) << 16
        cases = [
            [('../escape.old', _ALPHA)], [('C:/escape.old', _ALPHA)],
            [('A/trace.old', _ALPHA), ('a/other.old', _ALPHA)],
            [('same.old', _ALPHA), ('SAME.OLD', _ALPHA)],
            [(link, b'other.old')], [('omega/trace.old', _OMEGA)],
        ]
        with TemporaryDirectory() as directory:
            for index, entries in enumerate(cases):
                path = Path(directory) / f'bad-{index}.zip'
                _fixture_archive(path, entries)
                with self.subTest(entries=entries), self.assertRaises((ValueError, OSError)):
                    extract_trace_archive(path, threading.Event())
            for extension, error in (('.zip', BadZipFile), ('.rar', OSError)):
                path = Path(directory) / ('broken' + extension)
                path.write_bytes(b'archive incomplete')
                with self.assertRaises(error):
                    extract_trace_archive(path, threading.Event())

    def test_cancel_during_zip_stream(self):
        with TemporaryDirectory() as directory:
            path = Path(directory)/'long.zip'
            _fixture_archive(path, [('trace.old', _ALPHA * 100000)])
            cancel = Mock()
            cancel.is_set.side_effect = [False, False, True]
            with self.assertRaises(ImportCancelled):
                extract_trace_archive(path, cancel)


class StorageTests(unittest.TestCase):
    def test_import_date_resets_recovery_number(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            content = b'BASEALPHA_005.MDB\nBASEFIC000_FICTIVE.MDB\n'

            def copy(stage):
                (stage/'trace.old').write_bytes(content)

            with patch('Models.trace_import.date') as clock:
                clock.today.return_value = date(2026, 12, 2)
                first = receive_trace('trace.old', root, copy, threading.Event())
                clock.today.return_value = date(2026, 12, 3)
                second = receive_trace('trace.old', root, copy, threading.Event())
            self.assertEqual(first.relative_to(root).parts, ('Fictive', '2026-12-02', 'Recuperation_001', 'trace.old'))
            self.assertEqual(second.relative_to(root).parts, ('Fictive', '2026-12-03', 'Recuperation_001', 'trace.old'))
            self.assertEqual(first.read_bytes(), second.read_bytes())

    def test_bytes_names_and_collisions(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)/'trace alpha'
            content = b'\xff\xe9\x00 trace Alpha\r\n'
            def copy(stage):
                (stage/'trace é.OLD').write_bytes(content)
            first = receive_trace('trace é.OLD', root, copy, threading.Event(), len(content))
            second = receive_trace('trace é.OLD', root, copy, threading.Event(), len(content))
            self.assertEqual(first.name, 'trace é.OLD')
            self.assertEqual(first.parent, _recovery(root, 'Pharmacie non identifiée'))
            self.assertEqual(second, _recovery(root, 'Pharmacie non identifiée', 2)/first.name)
            self.assertEqual(first.read_bytes(), content)
            self.assertEqual(second.read_bytes(), content)
            self.assertFalse(list((root/'.trace_work').iterdir()))

    def test_failure_cancellation_and_truncation_publish_nothing(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for failure in ('error', 'cancel', 'short'):
                cancel = threading.Event()
                def copy(stage):
                    (stage/'trace.old').write_bytes(b'partiel')
                    if failure == 'error':
                        raise OSError('Transfert interrompu')
                    if failure == 'cancel':
                        cancel.set()
                with self.assertRaises((OSError, ImportCancelled)):
                    receive_trace('trace.old', root, copy, cancel, 500)
                self.assertFalse(list(root.glob('*.old')))
                self.assertFalse(list((root/'.trace_work').iterdir()))
            blocked = root/'bloqué'
            blocked.touch()
            with self.assertRaises(OSError):
                receive_trace('trace.old', blocked, copy, threading.Event())

    def test_invalid_names(self):
        for name in ('../trace.old', 'C:\\trace.old', 'NUL.old', 'trace.old ', 'trace.pdf', 'a/b.txt'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                validate_trace_name(name)

    @unittest.skipUnless(sys.platform == 'win32', 'Attribut masqué Windows')
    def test_existing_work_directory_is_hidden_and_partial_files_are_cleaned(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            work = root/'.trace_work'
            work.mkdir()
            def copy(stage):
                self.assertTrue(work.stat().st_file_attributes & stat.FILE_ATTRIBUTE_HIDDEN)
                (stage/'trace.old').write_bytes(b'partiel')
                raise OSError('Interruption fictive')
            with self.assertRaises(OSError):
                receive_trace('trace.old', root, copy, threading.Event())
            self.assertTrue(work.stat().st_file_attributes & stat.FILE_ATTRIBUTE_HIDDEN)
            self.assertFalse(list(work.iterdir()))

    def test_pharmacy_from_complete_source_and_ambiguous_fallback(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            content = 'BASEALPHA_005.MDB\r\nBASEFIC000_ÉTÉ.MDB\r\n'.encode('latin-1')
            def copy(stage):
                (stage/'trace.old').write_bytes(content)
            first = receive_trace('trace.old', root, copy, threading.Event())
            self.assertEqual(first.parent, _recovery(root, 'Été'))
            self.assertEqual(first.read_bytes(), content)
            second = receive_trace('trace.old', root, copy, threading.Event())
            self.assertEqual(second, _recovery(root, 'Été', 2)/'trace.old')
            content += b'BASEFIC000_AUTRE.MDB\r\n'
            ambiguous = receive_trace('trace.old', root, copy, threading.Event())
            self.assertEqual(ambiguous.parent, _recovery(root, 'Pharmacie non identifiée'))


class FormatEnumerator(native.ComSink):
    def __init__(self, formats):
        self.formats = formats
        self.index = 0
        super().__init__(native.GUID.parse('00000103-0000-0000-c000-000000000046'), [
            ((native.W.ULONG, C.c_void_p, C.c_void_p), self.next),
            ((native.W.ULONG,), self.skip), ((), self.reset), ((C.c_void_p,), self.clone)])

    def next(self, this, count, output, fetched):
        items = self.formats[self.index:self.index+count]
        target = C.cast(output, C.POINTER(native.FormatEtc))
        for index, value in enumerate(items):
            target[index] = value
        self.index += len(items)
        if fetched:
            C.cast(fetched, C.POINTER(native.W.ULONG))[0] = len(items)
        return 0 if len(items) == count else 1

    def skip(self, this, count):
        self.index += count
        return 0 if self.index <= len(self.formats) else 1

    def reset(self, this):
        self.index = 0
        return 0

    def clone(self, this, output):
        return -2147467263


class AsyncCapability(native.ComSink):
    def __init__(self, source):
        self.source, self.active, self.calls = source, False, []
        super().__init__(native.IID_ASYNC, [
            ((native.W.BOOL,), self.set_mode), ((C.c_void_p,), self.get_mode),
            ((C.c_void_p,), self.start), ((C.c_void_p,), self.in_operation),
            ((C.c_long, C.c_void_p, native.W.DWORD), self.end)])

    def query(self, this, iid, output):
        if C.string_at(iid, 16) == bytes(native.IID_UNKNOWN):
            return self.source.query(this, iid, output)
        return super().query(this, iid, output)

    def set_mode(self, this, enabled):
        return 0

    def get_mode(self, this, output):
        C.cast(output, C.POINTER(native.W.BOOL))[0] = True
        return 0

    def start(self, this, context):
        self.active = True
        self.calls.append('start')
        return 0

    def in_operation(self, this, output):
        C.cast(output, C.POINTER(native.W.BOOL))[0] = self.active
        return 0

    def end(self, this, result, context, effect):
        self.active = False
        self.calls.append(('end', result, effect))
        return 0


class VirtualFile(native.ComSink):
    """Fichier distant fictif : aucun chemin local n'est fourni."""
    def __init__(self, api, name='trace é.old', content=b'Alpha\r\n\xff\xe9', count=1,
                 folder=False, stream=True, size=None, fail_content=False, asynchronous=False):
        self.api, self.name, self.content = api, name, content
        self.count, self.folder = count, folder
        self.stream, self.size, self.fail_content = stream, size, fail_content
        self.descriptor = api.user.RegisterClipboardFormatW('FileGroupDescriptorW')
        self.contents = api.user.RegisterClipboardFormatW('FileContents')
        self.enumerators = []
        api.kernel.GlobalAlloc.argtypes = [native.W.UINT, C.c_size_t]
        api.kernel.GlobalAlloc.restype = native.W.HGLOBAL
        api.kernel.GlobalFree.argtypes = [native.W.HGLOBAL]
        api.ole.CreateStreamOnHGlobal.argtypes = [native.W.HGLOBAL, native.W.BOOL, C.c_void_p]
        super().__init__(native.IID_DATA, [
            ((C.c_void_p, C.c_void_p), self.get), ((C.c_void_p, C.c_void_p), self.not_implemented),
            ((C.c_void_p,), self.query_format), ((C.c_void_p, C.c_void_p), self.not_implemented),
            ((C.c_void_p, C.c_void_p, native.W.BOOL), self.set_data),
            ((native.W.DWORD, C.c_void_p), self.enum),
            ((C.c_void_p, native.W.DWORD, C.c_void_p, C.c_void_p), self.not_implemented),
            ((native.W.DWORD,), self.not_implemented), ((C.c_void_p,), self.not_implemented)])
        self.capability = AsyncCapability(self) if asynchronous else None

    def query(self, this, iid, output):
        if getattr(self, 'capability', None) and C.string_at(iid, 16) == bytes(native.IID_ASYNC):
            C.cast(output, C.POINTER(C.c_void_p))[0] = self.capability.pointer.value
            self.capability.references += 1
            return 0
        return super().query(this, iid, output)

    def not_implemented(self, this, *args):
        return -2147467263

    def query_format(self, this, request):
        request = C.cast(request, C.POINTER(native.FormatEtc)).contents
        return 0 if ((request.format == self.descriptor and request.medium & 1)
                     or (request.format == self.contents and request.medium & 5)) else -2147221404

    def get(self, this, request, output):
        try:
            request = C.cast(request, C.POINTER(native.FormatEtc)).contents
            if request.format == self.descriptor:
                item = native.FileDescriptorW()
                item.flags = 0x44
                item.attributes = 0x10 if self.folder else 0x80
                item.low = len(self.content) if self.size is None else self.size
                item.name = self.name
                payload = self.count.to_bytes(4, 'little') + bytes(item)
            elif request.format == self.contents:
                if self.fail_content:
                    return -2147467259
                payload = self.content
            else:
                return -2147221404
            handle = self.api.kernel.GlobalAlloc(0x42, len(payload))
            address = self.api.kernel.GlobalLock(handle)
            C.memmove(address, payload, len(payload))
            self.api.kernel.GlobalUnlock(handle)
            medium = C.cast(output, C.POINTER(native.Medium)).contents
            medium.owner = None
            if request.format == self.contents and request.medium & 4 and self.stream:
                stream = C.c_void_p()
                self.api.ole.CreateStreamOnHGlobal(handle, True, C.byref(stream))
                medium.kind, medium.value = 4, stream.value
            else:
                medium.kind, medium.value = 1, handle
            return 0
        except Exception:
            return -2147467259

    def set_data(self, this, request, medium, release):
        if release:
            self.api.ole.ReleaseStgMedium(medium)
        return 0

    def enum(self, this, direction, output):
        enumerator = FormatEnumerator([
            native.FormatEtc(self.descriptor, None, 1, -1, 1),
            native.FormatEtc(self.contents, None, 1, 0, 5)])
        self.enumerators.append(enumerator)
        C.cast(output, C.POINTER(C.c_void_p))[0] = enumerator.pointer.value
        return 0


@unittest.skipUnless(sys.platform == 'win32', 'OLE Windows')
class NativeIntakeTests(unittest.TestCase):
    def setUp(self):
        self.api = native.WindowsApi()
        self.api.ole.OleInitialize(None)

    def tearDown(self):
        self.api.ole.OleUninitialize()

    def local_object(self, path):
        item, data = C.c_void_p(), C.c_void_p()
        self.api.shell.SHCreateItemFromParsingName(str(path), None,
            C.byref(native.IID_SHELL_ITEM), C.byref(item))
        try:
            handler = native.GUID.parse('b8c0bd9f-ed24-455c-83e6-d5390c4fe8c4')
            native._check(native._call(item, 3, (C.c_void_p, C.c_void_p, C.c_void_p, C.c_void_p),
                                      None, C.byref(handler), C.byref(native.IID_DATA), C.byref(data)))
            return data
        finally:
            native._call(item, 2)

    def test_local_copy_drop_and_already_imported(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root/'source é.old'
            source.write_bytes(b'\xe9 Alpha\r\n')
            data = self.local_object(source)
            destination = root/'trace alpha'
            try:
                dropped = native.import_data(self.api, data, True, threading.Event(), lambda: destination)
                self.assertEqual(dropped, source)
                self.assertFalse(destination.exists())
                pasted = native.import_data(self.api, data, False, threading.Event(), lambda: destination)
                self.assertEqual(pasted.parent, _recovery(destination, 'Pharmacie non identifiée'))
                self.assertEqual(source.read_bytes(), pasted.read_bytes())
            finally:
                native._call(data, 2)
            root_source = destination/'à classer.old'
            content = b'BASEALPHA_005.MDB\r\nBASEFIC000_MAIRIE.MDB\r\n'
            root_source.write_bytes(content)
            data = self.local_object(root_source)
            try:
                classified = native.import_data(self.api, data, False, threading.Event(), lambda: destination)
                self.assertEqual(classified, _recovery(destination, 'Mairie')/'à classer.old')
                self.assertEqual(classified.read_bytes(), content)
                self.assertEqual(root_source.read_bytes(), content)
            finally:
                native._call(data, 2)
            data = self.local_object(pasted)
            try:
                self.assertEqual(native.import_data(self.api, data, False, threading.Event(), lambda: destination), pasted)
                self.assertEqual(len(list(pasted.parent.glob('*.old'))), 1)
            finally:
                native._call(data, 2)

    def test_legacy_alpha_recopy_from_unknown_pharmacy(self):
        with TemporaryDirectory() as directory:
            destination = Path(directory) / 'trace alpha'
            source = destination / 'Pharmacie non identifiée' / 'source.old'
            source.parent.mkdir(parents=True)
            content = b'01|02:33:19.1 ouverture de la base C:\\APOTEKA\\BASEALPHA1_YAHYAOUI.MDB\r\n'
            source.write_bytes(content)
            data = self.local_object(source)
            try:
                copied = native.import_data(self.api, data, False, threading.Event(), lambda: destination)
                self.assertEqual(copied, _recovery(destination, 'Yahyaoui') / source.name)
                self.assertEqual(copied.read_bytes(), content)
                self.assertEqual(source.read_bytes(), content)
            finally:
                native._call(data, 2)

    def test_virtual_copy_has_no_local_source(self):
        source = VirtualFile(self.api)
        with TemporaryDirectory() as directory:
            destination = Path(directory)/'trace alpha'
            description = native.describe_source(self.api, source.pointer)
            self.assertIsNone(description.path)
            result = native.import_data(self.api, source.pointer, False, threading.Event(), lambda: destination)
            self.assertEqual(result.read_bytes(), source.content)
            self.assertFalse(list((destination/'.trace_work').iterdir()))
            source = VirtualFile(self.api, content='BASEALPHA_005.MDB\r\nBASEFIC000_ÉTÉ.MDB\r\n'.encode('latin-1'))
            result = native.import_data(self.api, source.pointer, False, threading.Event(), lambda: destination)
            self.assertEqual(result.parent, _recovery(destination, 'Été'))
            self.assertEqual(result.read_bytes(), source.content)

    def test_ole_archives_open_alpha_and_scope_omega(self):
        from Models.folder_catalog import catalog_folder
        from Models.omega_analysis import _companion_files

        with TemporaryDirectory() as directory:
            root = Path(directory)
            destination = root / 'trace alpha'
            known_alpha = _ALPHA + b'01|09:00:00.1 ouverture de la base BASEALPHA1_FICTIVE.MDB\r\n'
            for format_index, suffix in enumerate(('.zip', '.rar')):
                for case_index, many in enumerate((False, True)):
                    with self.subTest(suffix=suffix, many=many):
                        path = root / ('reception' + suffix)
                        entries = [('alpha/trace.old', known_alpha), ('robot/trace.old', _OMEGA),
                                   ('robot/second.txt', _OMEGA), ('notes.pdf', b'IGNORE')]
                        if many:
                            entries.append(('alpha-suite/trace.old', known_alpha + b'02|09:00:00.0 suite'))
                        _fixture_archive(path, entries)
                        original = path.read_bytes()
                        data = self.local_object(path)
                        try:
                            received = native.import_data(self.api, data, False, threading.Event(), lambda: destination)
                        finally:
                            native._call(data, 2)
                        extracted = archive_root(received)
                        self.assertEqual(extracted, _recovery(destination, 'Fictive', 1+2*format_index+case_index))
                        self.assertEqual(received.is_dir(), many)
                        self.assertFalse((extracted/'notes.pdf').exists())
                        alpha = extracted/'alpha'/'trace.old'
                        self.assertEqual(alpha.read_bytes(), known_alpha)
                        self.assertEqual(path.read_bytes(), original)
                        sources = [{'filepath': str(alpha)}]
                        companions = list(_companion_files(sources, ()))
                        self.assertEqual(companions, [(extracted/'robot'/'second.txt', False),
                                                      (extracted/'robot'/'trace.old', False)])
                        self.assertEqual(catalog_folder(extracted)['files'], 2 if many else 1)
                        discard_archive(received)
                        self.assertTrue(extracted.is_dir())
            self.assertEqual(catalog_folder(destination/'Fictive')['files'], 6)
            self.assertFalse(list((destination/'.trace_work').iterdir()))

    def test_virtual_global_memory_truncation_and_transfer_error(self):
        with TemporaryDirectory() as directory:
            destination = Path(directory)/'trace alpha'
            source = VirtualFile(self.api, stream=False, content=b'\xe9\x00' * 600000)
            result = native.import_data(self.api, source.pointer, False, threading.Event(), lambda: destination)
            self.assertEqual(result.read_bytes(), source.content)
            for options in ({'size': 500}, {'fail_content': True}):
                source = VirtualFile(self.api, **options)
                with self.subTest(options=options), self.assertRaises(OSError):
                    native.import_data(self.api, source.pointer, False, threading.Event(), lambda: destination)
                self.assertFalse(list((destination/'.trace_work').iterdir()))
            self.assertEqual(len(list(destination.rglob('*.old'))), 1)

    def test_virtual_zip_is_published_and_recopied_alpha_retains_omega(self):
        from Models.omega_analysis import _companion_files

        with TemporaryDirectory() as directory:
            root = Path(directory)
            destination = root / 'trace alpha'
            archive = root / 'recovery.zip'
            trace = _ALPHA + b'01|09:00:00.1 ouverture de la base BASEALPHA1_FICTIVE.MDB\r\n'
            _fixture_archive(archive, [('alpha/trace.old', trace), ('robot/trace.old', _OMEGA)])
            remote = VirtualFile(self.api, name=archive.name, content=archive.read_bytes())
            alpha = native.import_data(self.api, remote.pointer, False, threading.Event(), lambda: destination)
            recovery = _recovery(destination, 'Fictive')
            self.assertEqual(alpha, recovery/'alpha'/'trace.old')
            data = self.local_object(alpha)
            try:
                reopened = native.import_data(self.api, data, False, threading.Event(), lambda: destination)
                self.assertEqual(reopened, alpha)
            finally:
                native._call(data, 2)
            self.assertEqual(list(_companion_files([{'filepath': str(alpha)}], ())),
                             [(recovery/'robot'/'trace.old', False)])

    def test_reject_virtual_multiple_folder_and_bad_extension(self):
        for options in ({'count': 2}, {'folder': True}, {'name': 'trace.pdf'}):
            source = VirtualFile(self.api, **options)
            with self.subTest(options=options), self.assertRaises(ValueError):
                native.describe_source(self.api, source.pointer)

    def test_receiver_marshals_virtual_file_and_closes_without_late_import(self):
        user = self.api.user
        user.CreateWindowExW.argtypes = [native.W.DWORD, native.W.LPCWSTR, native.W.LPCWSTR,
            native.W.DWORD, C.c_int, C.c_int, C.c_int, C.c_int,
            native.W.HWND, native.W.HMENU, native.W.HINSTANCE, C.c_void_p]
        user.CreateWindowExW.restype = native.W.HWND
        user.DestroyWindow.argtypes = [native.W.HWND]
        user.PeekMessageW.argtypes = [C.POINTER(native.W.MSG), native.W.HWND,
                                     native.W.UINT, native.W.UINT, native.W.UINT]
        user.TranslateMessage.argtypes = [C.POINTER(native.W.MSG)]
        user.DispatchMessageW.argtypes = [C.POINTER(native.W.MSG)]
        hwnd = user.CreateWindowExW(0, 'STATIC', 'Validation invisible', 0,
                                    0, 0, 1, 1, None, None, None, None)
        self.assertTrue(hwnd)
        queue = Queue()
        completed = []
        def post(callback, *args):
            queue.put((callback, args))
        def finished(receiver, token, path, error, stream):
            active = receiver.complete(token, stream)
            completed.append((active, path, error))
        def pump():
            deadline = time.monotonic() + 8
            while not completed and time.monotonic() < deadline:
                message = native.W.MSG()
                while user.PeekMessageW(C.byref(message), None, 0, 0, 1):
                    user.TranslateMessage(C.byref(message))
                    user.DispatchMessageW(C.byref(message))
                try:
                    while True:
                        callback, args = queue.get_nowait()
                        callback(*args)
                except Empty:
                    pass
                time.sleep(.005)
            self.assertTrue(completed, 'Réception asynchrone sans résultat')
        try:
            with TemporaryDirectory() as directory:
                destination = Path(directory)/'trace alpha'
                for cancel in (False, True):
                    completed.clear()
                    source = VirtualFile(self.api, asynchronous=True)
                    receiver = native.WindowsTraceReceiver(hwnd, post, Mock(), finished, Mock(), lambda: destination)
                    try:
                        if not cancel:
                            effect = native.W.DWORD(1)
                            native._call(receiver.target.pointer, 3,
                                (C.c_void_p, native.W.DWORD, native.W.POINT, C.c_void_p),
                                source.pointer, 0, native.W.POINT(), C.byref(effect))
                            self.assertEqual(effect.value, 1)
                            native._call(receiver.target.pointer, 6,
                                (C.c_void_p, native.W.DWORD, native.W.POINT, C.c_void_p),
                                source.pointer, 0, native.W.POINT(), C.byref(effect))
                            self.assertEqual(effect.value, 1)
                        else:
                            self.assertTrue(receiver.start(source.pointer, dropped=True))
                        self.assertFalse(receiver.start(source.pointer, dropped=False))
                        if cancel:
                            receiver.close()
                        pump()
                        active, result, error = completed[0]
                        self.assertIsNone(error)
                        self.assertEqual(active, not cancel)
                        if not cancel:
                            self.assertEqual(result.read_bytes(), source.content)
                        else:
                            self.assertIsNone(result)
                        self.assertEqual(len(list(destination.rglob('*.old'))), 1)
                        self.assertEqual(source.capability.calls, [
                            'start', ('end', 0 if not cancel else native.CANCELLED, 1 if not cancel else 0)])
                    finally:
                        receiver.close()
        finally:
            user.DestroyWindow(hwnd)

    def test_busy_clipboard_is_reported_without_reading_real_clipboard(self):
        receiver = native.WindowsTraceReceiver.__new__(native.WindowsTraceReceiver)
        receiver.enabled, receiver.closed, receiver.busy = True, False, False
        receiver.api = SimpleNamespace(ole=SimpleNamespace(OleGetClipboard=Mock(side_effect=OSError('Occupé'))))
        receiver.report = Mock()
        receiver.paste()
        self.assertIn('Presse-papiers indisponible', receiver.report.call_args.args[0])

    def test_worker_start_failure_finishes_the_async_source_and_releases_busy_state(self):
        receiver = native.WindowsTraceReceiver.__new__(native.WindowsTraceReceiver)
        receiver.api = self.api
        receiver.enabled, receiver.closed, receiver.busy, receiver.token = True, False, False, 0
        receiver.on_started, receiver.on_finished = Mock(), Mock()
        pending = []
        receiver.post = lambda callback, *args: pending.append((callback, args))
        source = VirtualFile(self.api, asynchronous=True)
        with patch.object(threading.Thread, 'start', side_effect=RuntimeError('Worker indisponible')):
            self.assertFalse(receiver.start(source.pointer, dropped=True))
        self.assertEqual(len(pending), 2)
        callback, args = pending[-1]
        self.assertIs(callback, receiver.on_finished)
        self.assertIn('Worker indisponible', args[3])
        self.assertTrue(receiver.complete(args[1], args[4]))
        self.assertFalse(receiver.busy)
        self.assertEqual(source.capability.calls, ['start', ('end', native.CANCELLED, 0)])

    def test_drop_never_requests_a_move_and_refuses_when_busy(self):
        receiver = SimpleNamespace(available=True, formats=(15,), start=Mock(return_value=True), report=Mock())
        target = native.DropTarget(receiver)
        effect = native.W.DWORD(2)
        target.drop(None, None, 0, native.W.POINT(), C.byref(effect))
        self.assertEqual(effect.value, 0)
        receiver.start.assert_not_called()
        effect.value = 1
        with patch.object(native, 'supports', return_value=True):
            target.enter(None, None, 0, native.W.POINT(), C.byref(effect))
        self.assertEqual(effect.value, 1)
        receiver.available = False
        target.over(None, 0, native.W.POINT(), C.byref(effect))
        self.assertEqual(effect.value, 0)


if __name__ == '__main__':
    unittest.main(verbosity=2)
