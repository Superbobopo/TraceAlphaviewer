from pathlib import Path
import sys

# Le worker doit demarrer avant tout import de l'interface.
if __name__ == '__main__' and len(sys.argv) == 3 and sys.argv[1] == '--loading-worker':
    from Models.loading_worker import main
    main(sys.argv[2])
    raise SystemExit(0)

# Mise à jour : le nouvel exécutable remplace l'ancien puis le relance, sans interface.
if __name__ == '__main__' and len(sys.argv) == 4 and sys.argv[1] == '--install-update':
    from Models.self_update import install
    install(sys.argv[2], int(sys.argv[3]))
    raise SystemExit(0)

import customtkinter as ctk
from Views.BaseView import BaseView
from Views.accueilView import AccueilView

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")


class TraceAlphaViewer(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("TraceAlpha Viewer")
        self.iconbitmap(str(Path(__file__).resolve().parent / 'assets' / 'trace-alpha.ico'))
        self._fit_screen_limits()
        self._apply_view_geometry()
        self.configure(fg_color='#12121f')

        # Seule l'application réelle relève le serveur SAV, jamais les validations.
        AccueilView.monitor_inbox = sys.argv[1:] != ['--validate-startup']
        self.update_offer = None
        self.main_view: BaseView = AccueilView(self)
        self.main_view.show()
        if AccueilView.monitor_inbox:
            self._check_update()

    def _check_update(self):
        """Relevé du SAV hors du thread UI ; la proposition s'affiche sur l'accueil."""
        import threading
        from Models import self_update

        found = []

        def run():
            self_update.cleanup()
            try:
                found.append(self_update.check())
            except Exception:
                found.append(None)

        def wait():
            if not found:
                self.after(500, wait)
            elif found[0] is not None:
                self._offer_update(found[0])
        threading.Thread(target=run, name='Mise à jour TraceAlphaViewer', daemon=True).start()
        self.after(500, wait)

    def _offer_update(self, offer):
        self.update_offer = offer
        show = getattr(self.main_view, 'show_update', None)
        if show:
            show(offer)

    def _fit_screen_limits(self):
        scale = self._get_window_scaling()
        home = isinstance(getattr(self, 'main_view', None), AccueilView) or not hasattr(self, 'main_view')
        minimum = (820, 750) if home else (1300, 750)
        self.minsize(min(minimum[0], int((self.winfo_screenwidth() - 40) / scale)),
                     min(minimum[1], int((self.winfo_screenheight() - 100) / scale)))

    def _apply_view_geometry(self):
        self._fit_screen_limits()
        scale = self._get_window_scaling()
        home = isinstance(getattr(self, 'main_view', None), AccueilView) or not hasattr(self, 'main_view')
        width, height = (900, 860) if home else (1500, 860)
        width = min(width, int((self.winfo_screenwidth() - 40) / scale))
        height = min(height, int((self.winfo_screenheight() - 100) / scale))
        self.state('normal')
        self.geometry(f'{width}x{height}')

    def _set_scaling(self, *args, **kwargs):
        super()._set_scaling(*args, **kwargs)
        self._fit_screen_limits()

    def switch_view(self, new_view: BaseView) -> None:
        previous = self.main_view
        previous.hide()
        self.main_view = new_view
        self._apply_view_geometry()
        if getattr(new_view, '_return_view', None) is previous:
            new_view._archive_root = getattr(previous, '_archive_root', None)
        else:
            previous.destroy()
            previous_archive = getattr(previous, '_archive_root', None)
            if previous_archive is not None and previous_archive != getattr(new_view, '_archive_root', None):
                from Models.trace_archive import discard_archive
                discard_archive(previous_archive)
        self.main_view.show()


if __name__ == '__main__':
    app = TraceAlphaViewer()
    if sys.argv[1:] == ['--validate-startup']:
        app.withdraw()
        app.after(300, app.destroy)
    app.mainloop()
