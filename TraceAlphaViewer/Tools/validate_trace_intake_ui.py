"""Contrôle l'accueil sur un Bureau Windows temporaire, jamais affiché à l'utilisateur."""
import ctypes as C
from ctypes import wintypes as W
from pathlib import Path
import os
import sys
import gc
import traceback
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def check_inbox(home, app):
    """Tableau des traces reçues, avec des envois fictifs et sans réseau."""
    from datetime import datetime, timedelta
    from types import SimpleNamespace
    from Models import trace_inbox
    panel, now = home._inbox, datetime.now()
    uploads = [trace_inbox.Upload(name, (now - timedelta(days=age)).strftime('%Y-%m-%d_%Hh%Mm%Ss_000000000'),
        'TracAlpha1_2026-12-12_au_2026-12-18.zip', 5_000_000)
        for age, name in enumerate(('Pharmacie Élysée', 'Pharmacie Test', 'Pharmacie ' + 'longue ' * 40))]
    history = {uploads[1].path}
    panel.on_fetch = Mock(return_value=True)
    panel.password = 'test'
    with patch.object(trace_inbox, 'load_password', return_value='test'), \
            patch.object(trace_inbox, 'load_history', return_value=history):
        panel._refreshed(uploads, history, '', False, 'test')
        app.update()
        assert panel._form is None and panel._badge.cget('text') == '2 nouvelles'
        assert [row[0] for row in panel._rows] == uploads[:1]  # jours passés repliés
        for upload in uploads[1:]:
            panel._toggle_day(upload.moment.date())
        assert [row[0] for row in panel._rows] == uploads
        panel._filter_changed('Nouvelles')
        assert [row[0] for row in panel._rows] == [uploads[0], uploads[2]]
        panel._filter_changed('Toutes')
        panel._search.insert(0, 'elysee')
        panel._search_changed()
        assert [row[0] for row in panel._rows] == uploads[:1]
        panel._clear_search()
        assert len(panel._rows) == 3
        panel._canvas.yview_moveto(0)
        _, top, bottom = panel._rows[0]
        outside = SimpleNamespace(x=panel._x['name'], y=(top + bottom) // 2)
        panel._click(outside)
        panel.on_fetch.assert_not_called()
        button = SimpleNamespace(x=panel._x['action'] + 5, y=(top + bottom) // 2)
        panel._click(button)
        panel.on_fetch.assert_called_once_with(uploads[0])
        panel.set_busy(True)
        panel._click(button)
        panel.on_fetch.assert_called_once()
        panel.set_busy(False)
        assert panel.active is None
        panel._highlight(None)
        panel._move(1)
        panel._move(1)
        assert panel._current == 1
        panel._refreshed(None, history, 'Serveur fictif injoignable', False, 'test')
        assert panel._status.cget('text') == 'Serveur fictif injoignable' and len(panel._rows) == 3
        panel._refreshed(None, history, 'Mot de passe FTPS refusé.', True, 'test')
        assert panel._form is not None and not panel._rows
    app.update()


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
            assert len(home._open_buttons) == 2
            for scale in (1., 1.25, 1.5):
                ctk.set_window_scaling(scale)
                ctk.set_widget_scaling(scale)
                height = min(750, int((app.winfo_screenheight() - 100) / scale))
                app.geometry(f'820x{height}')
                app.update()
                for widget in (home._receive_status, home._inbox.frame, home._inbox._status):
                    assert widget.winfo_rooty() >= home.winfo_rooty()
                    assert widget.winfo_rooty() + widget.winfo_height() <= home.winfo_rooty() + home.winfo_height()
                assert home._inbox._canvas.winfo_height() >= 78 * scale, 'Aucune ligne complète visible'
            check_inbox(home, app)
            receiver = home._file_receiver
            def choose(*args, **kwargs):
                assert not receiver.enabled
                return ''
            with patch('Views.accueilView.ask_trace_path', side_effect=choose):
                home._open_file()
                home._open_folder()
            assert receiver.enabled
            receiver.paste = Mock()
            home._paste_trace()
            receiver.paste.assert_called_once()
            assert any(sequence == '<Control-v>' for sequence, _ in home._shortcut_bindings)
            home._load = Mock()
            receiver.busy, receiver.token = True, 1
            home._receive_started(receiver, 1)
            assert home._receive_status.cget('text').startswith('Réception ou extraction en cours…')
            assert all(button.cget('state') == 'disabled' for button in home._open_buttons)
            assert home._inbox.busy
            with TemporaryDirectory() as directory:
                path = Path(directory)/'trace é.old'
                path.write_bytes(b'Alpha\r\n')
                home._receive_finished(receiver, 1, path, None)
                home._load.assert_called_once_with(str(path))
                assert not home._inbox.busy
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
                assert not home._inbox.busy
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
            traceback.print_exc()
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
