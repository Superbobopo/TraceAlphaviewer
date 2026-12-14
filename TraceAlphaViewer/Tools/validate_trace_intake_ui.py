"""Contrôle l'accueil sur un Bureau Windows temporaire, jamais affiché à l'utilisateur."""
import ctypes as C
from ctypes import wintypes as W
from pathlib import Path
import os
import sys
import gc
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main():
    user = C.WinDLL('user32', use_last_error=True)
    user.CreateDesktopW.argtypes = [W.LPCWSTR, W.LPCWSTR, C.c_void_p, W.DWORD, W.DWORD, C.c_void_p]
    user.CreateDesktopW.restype = W.HANDLE
    user.SetThreadDesktop.argtypes = [W.HANDLE]
    user.CloseDesktop.argtypes = [W.HANDLE]
    user.GetThreadDesktop.argtypes = [W.DWORD]
    user.GetThreadDesktop.restype = W.HANDLE
    original = user.GetThreadDesktop(C.WinDLL('kernel32').GetCurrentThreadId())
    desktop = user.CreateDesktopW(f'TraceAlphaViewer-intake-ui-{os.getpid()}', None, None, 0, 0x000f01ff, None)
    if not desktop:
        raise C.WinError(C.get_last_error())
    errors = []

    def run():
        app = None
        try:
            if not user.SetThreadDesktop(desktop):
                raise C.WinError(C.get_last_error())
            import customtkinter as ctk
            from Views.accueilView import AccueilView
            app = ctk.CTk()
            app.withdraw()
            app.geometry('820x750')
            callbacks = []
            app.report_callback_exception = lambda *error: callbacks.append(error)
            home = AccueilView(app)
            home.show()
            # Le Bureau n'est jamais activé ; même cette fenêtre reste invisible au poste.
            app.deiconify()
            app.update()
            assert home._file_receiver is not None, home._receive_status.cget('text')
            assert home._paste_button.cget('state') == 'normal'
            assert len(home._open_buttons) == 2
            for scale in (1., 1.25, 1.5):
                ctk.set_window_scaling(scale)
                ctk.set_widget_scaling(scale)
                height = min(750, int((app.winfo_screenheight() - 100) / scale))
                app.geometry(f'820x{height}')
                app.update()
                for widget in (home._paste_button, home._receive_status, home._landing_hint):
                    assert widget.winfo_rooty() >= home.winfo_rooty()
                    assert widget.winfo_rooty() + widget.winfo_height() <= home.winfo_rooty() + home.winfo_height()
            receiver = home._file_receiver
            def choose(*args, **kwargs):
                assert not receiver.enabled
                return ''
            with patch('Views.accueilView.ask_trace_path', side_effect=choose):
                home._open_file()
                home._open_folder()
            assert receiver.enabled
            receiver.paste = Mock()
            home._paste_button.invoke()
            receiver.paste.assert_called_once()
            assert any(sequence == '<Control-v>' for sequence, _ in home._shortcut_bindings)
            home._load = Mock()
            receiver.busy, receiver.token = True, 1
            home._receive_started(receiver, 1)
            assert home._receive_status.cget('text').startswith('Réception ou extraction en cours…')
            assert all(button.cget('state') == 'disabled' for button in home._open_buttons)
            assert home._paste_button.cget('state') == 'disabled'
            with TemporaryDirectory() as directory:
                path = Path(directory)/'trace é.old'
                path.write_bytes(b'Alpha\r\n')
                home._receive_finished(receiver, 1, path, None)
                home._load.assert_called_once_with(str(path))
                assert home._paste_button.cget('state') == 'normal'
                home._load_folder = Mock()
                receiver.busy, receiver.token = True, 2
                home._receive_started(receiver, 2)
                home._receive_progress(receiver, 1, 'Réponse dépassée')
                home._receive_progress(receiver, 2, 'Extraction des traces…')
                assert home._receive_status.cget('text').startswith('Extraction des traces…')
                home._receive_finished(receiver, 2, Path(directory), None)
                home._load_folder.assert_called_once_with(directory)
                receiver.busy, receiver.token = True, 3
                home._receive_started(receiver, 3)
                home._cancel_receive()
                home._receive_finished(receiver, 3, None, None)
                assert home._receive_status.cget('text') == 'Réception annulée.'
                assert home._paste_button.cget('state') == 'normal'
                home._receive_error(receiver, 'Erreur fictive de réception')
                assert 'Erreur fictive' in home._receive_status.cget('text')
                home.hide()
                assert receiver.closed
                assert not home._shortcut_bindings
                home._load.reset_mock()
                home._receive_finished(receiver, 1, path, None)
                home._load.assert_not_called()
            home.destroy()
            # Une nouvelle vue doit pouvoir réinscrire le même HWND.
            home = AccueilView(app)
            home.show()
            app.update()
            assert home._file_receiver is not None
            home.destroy()
            assert not callbacks, callbacks
            print('Accueil compact à 100/125/150 %, bouton, raccourci, réception et réouverture : OK')
        except Exception as exc:
            errors.append(repr(exc))
        finally:
            if app is not None:
                for job in app.tk.call('after', 'info'):
                    app.after_cancel(job)
                app.destroy()

    try:
        # Tk et sa finalisation restent sur le thread principal de ce processus isolé.
        run()
        gc.collect()
        if errors:
            raise RuntimeError(errors[0])
    finally:
        if user.SetThreadDesktop(original):
            user.CloseDesktop(desktop)


if __name__ == '__main__':
    main()
