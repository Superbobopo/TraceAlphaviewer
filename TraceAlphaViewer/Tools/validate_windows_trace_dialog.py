"""Valide les dialogues COM et leur tri sans afficher de fenêtre."""
import ctypes as C
from contextlib import contextmanager
import os
from pathlib import Path
import sys
import threading
import time
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Widgets import windows_trace_dialog as dialog


@unittest.skipUnless(os.name == 'nt', 'Interfaces natives Windows')
class WindowsTraceDialogTests(unittest.TestCase):
    def test_real_sort_on_an_invisible_desktop(self):
        user = C.WinDLL('user32', use_last_error=True)
        user.CreateDesktopW.argtypes = [dialog.W.LPCWSTR, dialog.W.LPCWSTR, C.c_void_p,
                                        dialog.W.DWORD, dialog.W.DWORD, C.c_void_p]
        user.CreateDesktopW.restype = dialog.W.HANDLE
        user.SetThreadDesktop.argtypes = [dialog.W.HANDLE]
        user.CloseDesktop.argtypes = [dialog.W.HANDLE]
        timer_type = C.WINFUNCTYPE(None, dialog.W.HWND, dialog.W.UINT, C.c_size_t, dialog.W.DWORD)
        user.SetTimer.argtypes = [dialog.W.HWND, C.c_size_t, dialog.W.UINT, timer_type]
        user.SetTimer.restype = C.c_size_t
        user.KillTimer.argtypes = [dialog.W.HWND, C.c_size_t]
        user.PostMessageW.argtypes = [dialog.W.HWND, dialog.W.UINT, dialog.W.WPARAM, dialog.W.LPARAM]
        desktop = user.CreateDesktopW(f'TraceAlphaViewer-validation-{os.getpid()}',
                                       None, None, 0, 0x000f01ff, None)
        self.assertTrue(desktop, C.get_last_error())
        results, errors = [], []
        base_sink = dialog._EventSink

        class ClosingSink(base_sink):
            def __init__(self):
                super().__init__()
                self.timer = None
                self.names = []
                self.timer_error = None
                self.started = time.monotonic()
                self.timer_callback = timer_type(self._inspect)
                self.dialog_pointer = None
                self.hwnd = dialog.W.HWND()

            def _inspect(self, hwnd, message, timer, ticks):
                if time.monotonic() - self.started < 0.6:
                    return
                try:
                    with dialog._interface(self.dialog_pointer, dialog.IID_PROVIDER) as provider:
                        with dialog._interface(provider, dialog.IID_FOLDER_VIEW2, dialog.SID_FOLDER_VIEW) as view:
                            count = C.c_int()
                            dialog._check(dialog._call(view, 7, (dialog.W.UINT, C.c_void_p), 2, C.byref(count)))
                            names = []
                            for index in range(count.value):
                                item, name = C.c_void_p(), C.c_void_p()
                                dialog._check(dialog._call(view, 29, (C.c_int, C.c_void_p, C.c_void_p),
                                    index, C.byref(dialog.IID_SHELL_ITEM), C.byref(item)))
                                try:
                                    dialog._check(dialog._call(item, 5, (dialog.W.DWORD, C.c_void_p),
                                                               0, C.byref(name)))
                                    names.append(C.wstring_at(name))
                                finally:
                                    if name:
                                        C.OleDLL('ole32').CoTaskMemFree(name)
                                    dialog._call(item, 2)
                            self.names = names
                except Exception as exc:
                    self.timer_error = str(exc)
                finally:
                    user.KillTimer(self.hwnd, timer)
                    self.timer = None
                    user.PostMessageW(self.hwnd, 0x10, 0, 0)

            def _folder_change(self, this, pointer):
                result = super()._folder_change(this, pointer)
                if self.sorted and self.timer is None:
                    self.dialog_pointer = pointer
                    with dialog._interface(pointer, dialog.GUID.parse('00000114-0000-0000-c000-000000000046')) as window:
                        dialog._check(dialog._call(window, 3, (C.c_void_p,), C.byref(self.hwnd)))
                    self.timer = user.SetTimer(self.hwnd, 0, 100, self.timer_callback)
                return result

        def run(directory):
            try:
                if not user.SetThreadDesktop(desktop):
                    raise C.WinError(C.get_last_error())
                with patch.object(dialog, '_EventSink', ClosingSink):
                    for folders_only in (False, True):
                        native = dialog._NativeDialog(directory, 'Validation invisible', folders_only)
                        try:
                            path = native.show(None)
                            results.append((path, native.sink.names, native.sink.timer_error))
                        finally:
                            if native.sink.timer:
                                user.KillTimer(native.sink.hwnd, native.sink.timer)
                            native.close()
            except Exception as exc:
                errors.append(str(exc))

        # Aucun SwitchDesktop : les vrais dialogues restent invisibles et sans focus.
        thread = None
        try:
            with TemporaryDirectory() as directory:
                for name, modified in [('a_ancien', 1000000000), ('z_récent', 1700000000),
                                       ('m_intermédiaire', 1500000000)]:
                    path = Path(directory)/name
                    path.mkdir()
                    os.utime(path, (modified, modified))
                trace = Path(directory)/'trace.old'
                trace.touch()
                os.utime(trace, (1800000000, 1800000000))
                thread = threading.Thread(target=run, args=(directory,), daemon=True)
                thread.start()
                thread.join(8)
                if thread.is_alive():
                    callback_type = C.WINFUNCTYPE(dialog.W.BOOL, dialog.W.HWND, dialog.W.LPARAM)
                    def close_window(hwnd, parameter):
                        user.PostMessageW(hwnd, 0x10, 0, 0)
                        return True
                    callback = callback_type(close_window)
                    user.EnumDesktopWindows.argtypes = [dialog.W.HANDLE, callback_type, dialog.W.LPARAM]
                    user.EnumDesktopWindows(desktop, callback, 0)
                    thread.join(3)
                    self.fail('Le tri natif ne s’est pas confirmé dans le délai prévu.')
            self.assertFalse(errors, errors)
            expected = ('', ['z_récent', 'm_intermédiaire', 'a_ancien'], None)
            self.assertEqual(results, [('', expected[1] + ['trace.old'], None), expected])
        finally:
            if thread is None or not thread.is_alive():
                user.CloseDesktop(desktop)

    def test_real_native_configuration_and_cleanup_without_show(self):
        with TemporaryDirectory(prefix='traces-é-') as temporary:
            for folders_only in (False, True):
                native = dialog._NativeDialog(temporary, 'Validation sans affichage', folders_only)
                try:
                    flags = dialog.W.DWORD()
                    dialog._check(dialog._call(native.dialog, 10, (C.c_void_p,), C.byref(flags)))
                    self.assertEqual(bool(flags.value & 0x20), folders_only)
                    self.assertTrue(flags.value & 0x40)
                    item = C.c_void_p()
                    dialog._check(dialog._call(native.dialog, 13, (C.c_void_p,), C.byref(item)))
                    name = C.c_void_p()
                    try:
                        dialog._check(dialog._call(item, 5, (dialog.W.DWORD, C.c_void_p),
                                                   0x80058000, C.byref(name)))
                        self.assertEqual(Path(C.wstring_at(name)), Path(temporary))
                    finally:
                        if name:
                            native.ole.CoTaskMemFree(name)
                        dialog._call(item, 2)
                    self.assertTrue(native.advised)
                finally:
                    native.close()
                    native.close()
                self.assertFalse(native.initialized)
                self.assertFalse(native.dialog)

    def test_event_interface_lifetime_and_navigation(self):
        sink = dialog._EventSink()
        with dialog._interface(sink.pointer, dialog.IID_EVENTS) as pointer:
            self.assertEqual(pointer.value, sink.pointer.value)
            self.assertEqual(sink.references, 2)
        self.assertEqual(sink.references, 1)
        with patch.object(dialog, '_sort_view') as sort:
            dialog._call(sink.pointer, 5, (C.c_void_p,), 123)
            self.assertTrue(sink.sorted)
            dialog._call(sink.pointer, 4, (C.c_void_p, C.c_void_p), 123, None)
            self.assertFalse(sink.sorted)
            dialog._call(sink.pointer, 5, (C.c_void_p,), 123)
            self.assertTrue(sink.sorted)
            self.assertEqual(sort.call_count, 2)
        with patch.object(dialog, '_sort_view', side_effect=OSError('Tri indisponible')):
            dialog._call(sink.pointer, 5, (C.c_void_p,), 123)
            self.assertFalse(sink.sorted)
            self.assertEqual(sink.sort_error, 'Tri indisponible')

    def test_descending_date_is_set_and_read_back(self):
        @contextmanager
        def interface(*args):
            yield 123

        applied = []
        def call(pointer, slot, argtypes=(), *args):
            if slot == 27:
                columns = C.cast(args[0], C.POINTER(dialog.SortColumn * 2)).contents
                self.assertEqual(columns[0].direction, -1)
                self.assertEqual(bytes(columns[0].key), bytes(dialog.DATE_MODIFIED))
                self.assertEqual(columns[1].direction, 1)
                self.assertEqual(bytes(columns[1].key), bytes(dialog.ITEM_NAME))
                self.assertEqual(args[1], 2)
                applied.append(bytes(columns))
            elif slot == 28:
                C.memmove(args[0], applied[-1], C.sizeof(dialog.SortColumn * 2))
            return 0
        with patch.object(dialog, '_interface', interface), patch.object(dialog, '_call', side_effect=call):
            dialog._sort_view(456)
        self.assertEqual(len(applied), 1)
        with patch.object(dialog, '_interface', interface), patch.object(dialog, '_call', return_value=0):
            with self.assertRaisesRegex(OSError, 'pas appliqué'):
                dialog._sort_view(456)

    def test_cancel_does_not_read_a_selection(self):
        native = dialog._NativeDialog.__new__(dialog._NativeDialog)
        native.dialog = C.c_void_p(123)
        with patch.object(dialog, '_call', return_value=C.c_long(0x800704C7).value) as call:
            self.assertEqual(native.show(None), '')
            call.assert_called_once()

    def test_configuration_error_releases_com(self):
        real_call = dialog._call
        def fail_title(pointer, slot, argtypes=(), *args):
            if slot == 17:
                raise OSError('Titre indisponible')
            return real_call(pointer, slot, argtypes, *args)
        native = dialog._NativeDialog.__new__(dialog._NativeDialog)
        with patch.object(dialog, '_call', side_effect=fail_title):
            with self.assertRaisesRegex(OSError, 'Titre indisponible'):
                native.__init__(Path.cwd(), 'Validation sans affichage', False)
        self.assertFalse(native.initialized)
        self.assertFalse(native.dialog)


if __name__ == '__main__':
    unittest.main(verbosity=2)
