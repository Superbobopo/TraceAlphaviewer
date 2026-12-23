"""
AccueilView - ecran de demarrage avec ouverture de fichier trace (.old/.txt).
"""
from __future__ import annotations

import os
import sys
import threading
import time
import tkinter as tk
from queue import Empty
from pathlib import Path

import customtkinter as ctk

from Models.folder_report import FolderReport, TraceReportEntry
from Models.loading_client import LoadingSession
from Models.loading_progress import PHASES, ProgressTracker, VIEW_SEGMENT
from Models.report_storage import desktop_reports_dir
from Models.state import MachineEvent, MachineState
from Views.BaseView import BaseView
from Widgets.ui_theme import UI_COLORS
from Widgets.windows_trace_dialog import ask_trace_path


PROJECT_ROOT = (Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False)
                else Path(__file__).resolve().parents[1])
TRACE_EXTENSIONS = ('.old', '.txt')
_LANDING_SIGNAL_PATH = (
    0, 31, 80, 31, 89, 31, 96, 19, 106, 43, 116, 13, 128, 48,
    140, 31, 212, 31, 222, 31, 232, 21, 241, 39, 251, 31,
    355, 31, 365, 31, 374, 10, 388, 51, 401, 24, 410, 31, 600, 31,
)
TRACE_DIRS = (
    PROJECT_ROOT,
    PROJECT_ROOT.parent / 'donneesSource',
    PROJECT_ROOT.parent / 'donn\u00e9esSource',
)


def _trace_dialog_directory() -> Path:
    """Retrouve le dossier de traces sur le Bureau Windows réel."""
    try:
        directory = desktop_reports_dir().parent / 'trace alpha'
        if directory.is_dir():
            return directory
    except OSError:
        pass
    return PROJECT_ROOT


def _find_trace_files() -> list[Path]:
    """Retourne les traces trouvees dans les dossiers connus."""
    traces: list[Path] = []
    seen: set[Path] = set()

    for directory in TRACE_DIRS:
        if not directory.exists():
            continue
        for path in directory.rglob('*'):
            if not path.is_file() or path.suffix.lower() not in TRACE_EXTENSIONS:
                continue
            resolved = path.resolve()
            if resolved in seen:
                continue
            traces.append(resolved)
            seen.add(resolved)

    return sorted(traces, key=lambda p: p.stat().st_mtime, reverse=True)


def _collect_events(frames: list[MachineState]) -> list[MachineEvent]:
    events: list[MachineEvent] = []
    seen: set[tuple[int, str, str]] = set()
    for frame in frames:
        for event in frame.events:
            key = (event.line_num, event.kind, event.title)
            if key in seen:
                continue
            seen.add(key)
            events.append(event)
    return sorted(events, key=lambda event: (event.line_num, event.kind, event.title))


class AccueilView(BaseView):
    monitor_inbox = False

    def show(self) -> None:
        super().show()
        self._build()
        self._install_file_receiver()
        if self._inbox is not None and self.monitor_inbox:
            self._inbox.start()

    def hide(self) -> None:
        self._stop_inbox()
        self._stop_file_receiver()
        super().hide()
        for w in self.winfo_children():
            w.destroy()

    def _build(self) -> None:
        from Models.system_usage import SystemUsage
        self.configure(fg_color=UI_COLORS['background'])
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        header = ctk.CTkFrame(self, fg_color='transparent')
        header.grid(row=0, column=0, sticky='ne', padx=32, pady=(24, 0))
        self._usage_probe = SystemUsage()
        corner = self._resource_corner = ctk.CTkFrame(header, fg_color='transparent')
        corner.pack(side='right')
        meters = ctk.CTkFrame(corner, fg_color='transparent')
        meters.pack(side='left')
        self._usage_widgets = []
        for title in ('CPU', 'RAM'):
            label = ctk.CTkLabel(meters, text=title + ' : Indisponible',
                                 font=('Consolas', 10), height=18,
                                 text_color='#92a6bb', anchor='w')
            label.pack(fill='x')
            bar = ctk.CTkProgressBar(meters, width=160, height=4,
                                    fg_color='#213043', progress_color=UI_COLORS['accent'])
            bar.set(0)
            bar.pack(pady=(0, 4))
            self._usage_widgets.append((label, bar))
        self._ram_quantity = ctk.CTkLabel(meters, text='', font=('Consolas', 10), height=16,
                                         text_color='#73899f', anchor='w')
        self._ram_quantity.pack(fill='x')
        self._update_usage()
        body = ctk.CTkFrame(self, fg_color='transparent')
        # Le titre partage la hauteur des jauges, placées dans l'angle.
        body.grid(row=0, column=0, rowspan=2, sticky='nsew', padx=32, pady=(20, 4))
        header.lift()
        center = self._landing_content = ctk.CTkFrame(body, fg_color='transparent')
        center.pack(expand=True)
        self._landing_tag = ctk.CTkLabel(center, text='LECTURE   /   ANALYSE   /   DIAGNOSTIC',
                     font=('Consolas', 10), text_color=UI_COLORS['accent'], height=18)
        self._landing_tag.pack()
        self._landing_title = ctk.CTkLabel(
            center,
            text='TraceAlpha Viewer',
            font=('Segoe UI', 38, 'bold'),
            text_color='#f1f6fc',
        )
        self._landing_title.pack(pady=(8, 0))
        self._landing_subtitle = ctk.CTkLabel(center, text='Comprendre chaque mouvement.',
                     font=('Segoe UI', 20), text_color='#a9bed1')
        self._landing_subtitle.pack(pady=(0, 6))
        self._landing_intro = ctk.CTkLabel(center,
            text='Rejouez vos traces, suivez les boîtes et retrouvez les événements clés.',
            font=('Segoe UI', 12), text_color=UI_COLORS['dim'], height=22)
        self._landing_intro.pack()
        self._signal_frame = ctk.CTkFrame(center, width=600, height=44, fg_color='transparent')
        self._signal_frame.pack(fill='x', pady=(8, 12))
        self._signal_frame.pack_propagate(False)
        signal = tk.Canvas(self._signal_frame, background=UI_COLORS['background'], highlightthickness=0, bd=0)
        signal.pack(fill='both', expand=True)
        signal.bind('<Configure>', self._draw_landing_signal)
        actions = self._landing_actions = ctk.CTkFrame(center, fg_color='transparent')
        actions.pack(fill='x')
        self._open_buttons = []
        for number, title, detail, button_text, command, primary in (
            ('01', 'Une trace', 'Un fichier, toute sa chronologie.',
             'Ouvrir une trace (.old/.txt)', self._open_file, True),
            ('02', 'Un dossier', 'Vos traces, regroupées par machine.',
             'Ouvrir un dossier de traces', self._open_folder, False),
        ):
            card = ctk.CTkFrame(actions, fg_color='#122533' if primary else UI_COLORS['panel'],
                               border_color='#294b54' if primary else '#283649',
                               border_width=1, corner_radius=14)
            card.pack(side='left', padx=(0, 12) if primary else 0)
            caption = ctk.CTkFrame(card, fg_color='transparent')
            caption.pack(fill='x', padx=14, pady=(14, 2))
            ctk.CTkLabel(caption, text=number, width=24, height=24, corner_radius=6,
                         fg_color=UI_COLORS['selected'] if primary else '#263347',
                         text_color='#76e4cb' if primary else '#a3bbd3',
                         font=('Consolas', 10)).pack(side='left', padx=(0, 9))
            ctk.CTkLabel(caption, text=title, font=('Segoe UI', 15, 'bold'),
                         text_color=UI_COLORS['text']).pack(side='left')
            ctk.CTkLabel(card, text=detail, font=('Segoe UI', 11), text_color=UI_COLORS['muted'],
                         anchor='w').pack(fill='x', padx=14, pady=(0, 8))
            button = ctk.CTkButton(card, text=button_text, width=270, height=30,
                font=('Segoe UI', 13, 'bold' if primary else 'normal'),
                fg_color=UI_COLORS['accent'] if primary else UI_COLORS['control'],
                hover_color=UI_COLORS['accent_hover'] if primary else UI_COLORS['hover'],
                text_color=UI_COLORS['accent_text'] if primary else '#e1ecf7',
                corner_radius=9, command=command)
            button.pack(padx=9, pady=(0, 12))
            self._open_buttons.append(button)
        self._landing_compact = False
        self._receiving = False
        self._file_receiver = None
        self._intake_controls = None
        self._inbox = self._inbox_cancel = None
        if os.name == 'nt':
            self._intake_controls = ctk.CTkFrame(center, fg_color='transparent')
            self._intake_controls.pack(fill='x', pady=(12, 0))
            ctk.CTkLabel(self._intake_controls,
                text='Déposez une trace ou une archive ici, ou collez-la avec Ctrl+V.',
                font=('Segoe UI', 11), text_color=UI_COLORS['muted']).pack()
            self._receive_status = ctk.CTkLabel(self._intake_controls, text='',
                height=1, wraplength=540, text_color=UI_COLORS['accent'])
            self._receive_status.pack()
            from Widgets.trace_inbox_panel import TraceInboxPanel
            self._inbox = TraceInboxPanel(self, body, self._fetch_upload)
            self._show_inbox(True)
            body.bind('<Configure>', lambda event: self._fit_landing(event.height))
        self._landing_hint = ctk.CTkLabel(center,
            text='ÉTATS MACHINE     ·     PARCOURS DES BOÎTES     ·     RAPPORTS',
            font=('Consolas', 10), text_color='#71879d', height=22)
        if self._inbox is None:
            self._landing_hint.pack(pady=(18, 0))

        self._progress_frame = ctk.CTkFrame(center, fg_color='#111f2f', corner_radius=12,
                                           border_width=1, border_color='#2a3c51')

        self._progress_bar = ctk.CTkProgressBar(
            self._progress_frame, width=558, height=6,
            fg_color='#23384b', progress_color=UI_COLORS['accent'],
        )
        self._progress_bar.set(0)

        self._progress_lbl = ctk.CTkLabel(
            self._progress_frame,
            height=18,
            text='',
            font=('Segoe UI', 11, 'bold'), wraplength=540,
            text_color='#b8ccdf',
        )
        self._progress_step_lbl = ctk.CTkLabel(
            self._progress_frame,
            height=18,
            text='',
            font=('Segoe UI', 11), wraplength=540,
            text_color='#96b4ca',
        )
        self._progress_estimate_lbl = ctk.CTkLabel(
            self._progress_frame, text='', height=18, font=('Consolas', 10), text_color=UI_COLORS['accent'])
        self._progress_steps = PHASES
        self._progress_step_rows: dict[str, ctk.CTkLabel] = {}
        self._progress_steps_frame = ctk.CTkFrame(
            self._progress_frame,
            fg_color='transparent',
            corner_radius=8,
            border_width=0,
        )
        for key, label in self._progress_steps:
            row = ctk.CTkLabel(
                self._progress_steps_frame,
                text=f'[ ] {label}',
                font=('Segoe UI', 11),
                text_color='#8ca5bc',
                anchor='w',
                width=0,
                height=18,
            )
            row.pack(anchor='w', padx=10, pady=1)
            self._progress_step_rows[key] = row

        footer = ctk.CTkFrame(self, fg_color='transparent')
        footer.grid(row=2, column=0, sticky='ew', padx=32, pady=(0, 22))
        ctk.CTkFrame(footer, height=1, fg_color='#233144').pack(fill='x', pady=(0, 12))
        footline = ctk.CTkFrame(footer, fg_color='transparent')
        footline.pack(fill='x')
        ctk.CTkLabel(footline, text='●  Analyse locale', font=('Segoe UI', 11),
                     text_color='#7f9caa', height=18).pack(side='left')

        from Models.self_update import current_version
        ctk.CTkLabel(
            footline, text=f'Nitr0r & Superbobopo   /   v{current_version() or "dev"}',
            font=('Segoe UI', 10), text_color='#7f93a9', height=18,
        ).pack(side='right')
        self._footline = footline
        self._update_button = None
        if getattr(self.master, 'update_offer', None) is not None:
            self.show_update(self.master.update_offer)

    # ----- Mise à jour -----

    def show_update(self, offer):
        """Proposition discrète dans le pied de page ; rien ne change sans clic."""
        if getattr(self, '_footline', None) is None or self._update_button is not None:
            return
        self._update_offer = offer
        self._update_button = ctk.CTkButton(
            self._footline, text=f'Mettre à jour · version {offer.version}', height=22, width=10,
            font=('Segoe UI', 11, 'bold'), fg_color=UI_COLORS['accent'], hover_color=UI_COLORS['accent_hover'],
            text_color=UI_COLORS['accent_text'], command=self._start_update)
        self._update_button.pack(side='right', padx=(0, 14))

    def _start_update(self):
        from tkinter import messagebox
        offer = self._update_offer
        detail = f'\n\n{offer.notes}' if offer.notes else ''
        if not messagebox.askyesno(
                'TraceAlphaViewer', f'Installer TraceAlphaViewer {offer.version} ?{detail}\n\n'
                'Le logiciel se ferme puis redémarre à jour. Une analyse en cours sera interrompue.',
                parent=self):
            return
        self._update_button.configure(state='disabled', text='Téléchargement…')
        import threading
        from Models import self_update

        def run():
            try:
                path = self_update.download(offer, lambda done, total: self.post_ui(self._update_progress, done, total))
            except Exception as exc:
                self.post_ui(self._update_failed, str(exc))
                return
            self.post_ui(self._update_ready, path)
        threading.Thread(target=run, name='Téléchargement TraceAlphaViewer', daemon=True).start()

    def _update_progress(self, done, total):
        if self._update_button is not None:
            self._update_button.configure(text=f'Téléchargement… {done * 100 // max(total, 1)} %')

    def _update_failed(self, error):
        from tkinter import messagebox
        if self._update_button is not None:
            self._update_button.configure(state='normal', text=f'Mettre à jour · version {self._update_offer.version}')
        messagebox.showerror('TraceAlphaViewer', f'Mise à jour impossible : {error}', parent=self)

    def _update_ready(self, path):
        from Models import self_update
        try:
            self_update.launch_install(path)
        except OSError as exc:
            self._update_failed(str(exc))
            return
        self.master.destroy()

    def _draw_landing_signal(self, event):
        """Frise decorative : aucun etat ni aucune mesure de la trace."""
        canvas = event.widget
        size = (event.width, event.height)
        if min(size) < 2 or getattr(canvas, '_signal_size', None) == size:
            return
        try:
            from PIL import Image, ImageDraw, ImageTk
        except ImportError:
            self._draw_landing_signal_native(canvas, *size)
            canvas._signal_size = size
            return
        # Suréchantillonner à la taille affichée pour lisser les diagonales, même en haute résolution.
        quality = 4
        picture = Image.new('RGB', (event.width * quality, event.height * quality), UI_COLORS['background'])
        draw = ImageDraw.Draw(picture)
        sx, sy = event.width / 600, event.height / 62
        def line(points, color, width=1):
            coordinates = [(x * sx * quality, y * sy * quality)
                           for x, y in zip(points[::2], points[1::2])]
            draw.line(coordinates, fill=color, width=max(1, round(width * sx * quality)), joint='curve')
        for y in (12, 31, 50):
            line((0, y, 600, y), '#192b3b')
        for x in range(0, 601, 30):
            line((x, 6, x, 56), '#142333')
        path = _LANDING_SIGNAL_PATH
        line(path, '#153c3d', 7)
        line(path, '#287567', 3)
        line(path, UI_COLORS['accent'], 1.5)
        for x in (80, 212, 355, 500):
            draw.ellipse(((x-3)*sx*quality, 28*sy*quality, (x+3)*sx*quality, 34*sy*quality),
                         fill=UI_COLORS['selected_text'], outline=UI_COLORS['background'],
                         width=max(1, round(sx * quality)))
        photo = ImageTk.PhotoImage(picture.resize(size, Image.Resampling.LANCZOS), master=canvas)
        if getattr(canvas, '_signal_item', None) is not None:
            canvas.itemconfigure(canvas._signal_item, image=photo)
        else:
            canvas.delete('all')
            canvas._signal_item = canvas.create_image(0, 0, anchor='nw', image=photo)
        canvas._signal_photo = photo
        canvas._signal_size = size

    def _draw_landing_signal_native(self, canvas, width, height):
        """Pillow est optionnel : garder un accueil utilisable sans ce module."""
        canvas.delete('all')
        canvas._signal_item = None
        canvas._signal_photo = None
        sx, sy = width / 600, height / 62
        def line(points, color, thickness=1):
            coordinates = [value * (sx if index % 2 == 0 else sy)
                           for index, value in enumerate(points)]
            canvas.create_line(*coordinates, fill=color, width=thickness * sx)
        for y in (12, 31, 50):
            line((0, y, 600, y), '#192b3b')
        for x in range(0, 601, 30):
            line((x, 6, x, 56), '#142333')
        for color, thickness in (('#153c3d', 7), ('#287567', 3), (UI_COLORS['accent'], 1.5)):
            line(_LANDING_SIGNAL_PATH, color, thickness)
        for x in (80, 212, 355, 500):
            canvas.create_oval((x-3)*sx, 28*sy, (x+3)*sx, 34*sy,
                fill=UI_COLORS['selected_text'], outline=UI_COLORS['background'], width=1)

    def _update_usage(self):
        cpu, memory = self._usage_probe.sample()
        label, bar = self._usage_widgets[0]
        label.configure(text='CPU : Indisponible' if cpu is None else f'CPU : {cpu:.0%}')
        bar.set(cpu or 0)
        label, bar = self._usage_widgets[1]
        if memory.reliable:
            used = memory.total - memory.available
            ratio = used / memory.total
            label.configure(text=f'RAM : {ratio:.0%}')
            self._ram_quantity.configure(text=f'{used / 1024**3:.1f}/{memory.total / 1024**3:.1f} Gio')
            bar.set(ratio)
        else:
            label.configure(text='RAM : Indisponible')
            self._ram_quantity.configure(text='')
            bar.set(0)
        self.after(1000, self._update_usage)

    def _install_file_receiver(self):
        if os.name != 'nt':
            return
        try:
            import ctypes as C
            from ctypes import wintypes as W
            from Widgets.trace_file_receiver import WindowsTraceReceiver
            user = C.WinDLL('user32')
            user.GetAncestor.argtypes = [W.HWND, W.UINT]
            user.GetAncestor.restype = W.HWND
            hwnd = user.GetAncestor(self.master.winfo_id(), 2)
            self._file_receiver = WindowsTraceReceiver(hwnd, self.post_ui,
                self._receive_started, self._receive_finished, self._receive_error,
                on_progress=self._receive_progress)
            self.bind_shortcut('<Control-v>', self._paste_trace)
            self.bind_shortcut('<Control-V>', self._paste_trace)
            self.bind_shortcut('<Escape>', self._cancel_receive)
        except Exception as exc:
            self._stop_file_receiver()
            self._receive_status.configure(text=f'Réception Windows indisponible : {exc}', text_color='#ff6666')

    def _stop_file_receiver(self):
        receiver = getattr(self, '_file_receiver', None)
        if receiver is not None:
            receiver.close()
            self._file_receiver = None
        self._receiving = False

    def _stop_inbox(self):
        if getattr(self, '_inbox', None) is not None:
            self._inbox.close()
            self._inbox = None
        if getattr(self, '_inbox_cancel', None) is not None:
            self._inbox_cancel.set()
            self._inbox_cancel = None

    def _fetch_upload(self, upload):
        if self._input_busy():
            return False
        self._receiving = True
        self._inbox_cancel = threading.Event()
        self._show_progress(False)
        self._receive_status.configure(text='Téléchargement depuis le SAV… (Échap pour annuler)',
                                       text_color=UI_COLORS['accent'])
        self._update_intake_controls()
        self._inbox.fetch(upload, self._inbox_cancel, self._fetch_progress, self._fetch_finished)
        return True

    def _fetch_progress(self, cancel, message):
        if cancel is self._inbox_cancel and self._visible:
            self._receive_status.configure(text=message + ' (Échap pour annuler)')

    def _fetch_finished(self, cancel, path, error):
        # Une récupération publiée pendant l'annulation reste rangée sur le Bureau, sans s'ouvrir.
        if cancel is not self._inbox_cancel or not self._visible:
            return
        self._inbox_cancel = None
        self._receiving = False
        cancelled = cancel.is_set()
        self._receive_status.configure(text='Réception annulée.' if cancelled else error or '',
                                       text_color='#ff6666' if error else UI_COLORS['accent'])
        self._update_intake_controls()
        if path is not None and not cancelled:
            if Path(path).is_dir():
                self._load_folder(str(path))
            else:
                self._load(str(path))

    def _input_busy(self):
        receiver = getattr(self, '_file_receiver', None)
        return (getattr(self, '_load_busy', False) or getattr(self, '_receiving', False)
                or bool(receiver and receiver.busy))

    def _update_intake_controls(self):
        busy = self._input_busy()
        for button in self._open_buttons:
            button.configure(state='disabled' if busy else 'normal')
        receiver = getattr(self, '_file_receiver', None)
        if receiver is not None:
            receiver.enabled = not busy
        if self._inbox is not None:
            self._inbox.set_busy(busy)

    def _paste_trace(self):
        if self._file_receiver is not None and not self._input_busy():
            self._file_receiver.paste()

    def _cancel_receive(self):
        if self._inbox_cancel is not None:
            self._inbox_cancel.set()
            return 'break'
        if self._receiving and self._file_receiver is not None:
            self._file_receiver.cancel.set()
            return 'break'

    def _receive_started(self, receiver, token):
        if receiver is not self._file_receiver or not self._visible:
            return
        self._receiving = True
        self._show_progress(False)
        self._receive_status.configure(text='Réception ou extraction en cours… (Échap pour annuler)', text_color=UI_COLORS['accent'])
        self._update_intake_controls()

    def _receive_error(self, receiver, error):
        if receiver is self._file_receiver and self._visible and not self._input_busy():
            self._show_progress(False)
            self._receive_status.configure(text=error, text_color='#ff6666')

    def _receive_progress(self, receiver, token, message):
        if receiver is self._file_receiver and self._visible and self._receiving and token == receiver.token:
            self._receive_status.configure(text=message + ' (Échap pour annuler)')

    def _receive_finished(self, receiver, token, path, error, stream=None):
        active = receiver.complete(token, stream)
        if not active or receiver is not self._file_receiver or not self._visible:
            if path is not None:
                from Models.trace_archive import discard_archive
                discard_archive(path)
            if receiver is self._file_receiver and self._visible and token == receiver.token and receiver.cancel.is_set():
                self._receiving = False
                self._receive_status.configure(text='Réception annulée.')
                self._update_intake_controls()
            return
        self._receiving = False
        self._receive_status.configure(text=error or '', text_color='#ff6666' if error else UI_COLORS['accent'])
        self._update_intake_controls()
        if path is not None and not error:
            if Path(path).is_dir():
                self._load_folder(str(path))
            else:
                self._load(str(path))

    def _open_file(self) -> None:
        if self._input_busy():
            return
        receiver = getattr(self, '_file_receiver', None)
        if receiver is not None:
            receiver.enabled = False
        try:
            path = ask_trace_path(self, initialdir=str(_trace_dialog_directory()))
        finally:
            if receiver is not None:
                receiver.enabled = not receiver.closed
        if path:
            self._load(path)

    def _open_folder(self) -> None:
        if self._input_busy():
            return
        receiver = getattr(self, '_file_receiver', None)
        if receiver is not None:
            receiver.enabled = False
        try:
            path = ask_trace_path(self, initialdir=str(_trace_dialog_directory()), folders_only=True)
        finally:
            if receiver is not None:
                receiver.enabled = not receiver.closed
        if path:
            self._load_folder(path)

    def _load(self, path: str) -> None:
        self._start_loading('file', path)

    def _load_folder(self, path: str) -> None:
        self._start_loading('folder_catalog', path)

    def _start_loading(self, mode: str, path: str) -> None:
        if self._input_busy():
            return
        path = str(Path(path).resolve())
        self._load_busy = True
        self._update_intake_controls()
        self._progress_tracker = ProgressTracker(mode)
        self._progress_rendered_at = -float('inf')
        self._progress_render_job = None
        self._show_progress(True)
        self._progress_bar.set(0)
        self._set_progress_text(
            f'Analyse de la trace : {os.path.basename(path)}',
            'Lecture du fichier trace...',
            current_step='read',
        )
        self._render_progress(force=True)

        self._load_mode = mode
        self._load_path = path
        self._loaded_entries = []
        self._load_data = None
        self._folder_catalog = None
        self._prepared_view = None
        self._preloaded_trace = None
        self._prepare_when_raw_ready = False
        try:
            self._load_session = LoadingSession()
            self._load_task = self._load_session.start(mode, path=path)
            if mode == 'file' and Path(path).is_file():
                self.after(1, self.preparation_step, self._prepare_file_structure, self._on_error)
                from Models.resource_policy import detect_resources, budget_for, worker_estimate
                resources = detect_resources()
                if resources.reliable and resources.cpus >= 4 and budget_for(resources) >= 4 * worker_estimate(Path(path).stat().st_size):
                    from Widgets.trace_panel import TracePanel
                    self._preloaded_trace = TracePanel(self)
                    self._raw_preload_started = time.perf_counter()
                    self._preloaded_trace.load_file(path, on_ready=self._raw_prepared,
                        on_error=self._on_error, on_progress=self._accept_progress)
            self.after(10, self._poll_loading)
        except Exception as exc:
            self._on_error(str(exc))

    def _prepare_file_structure(self):
        if not self._load_busy or self._prepared_view is not None:
            return
        from Views.traceView import TraceView
        view = self._prepared_view = TraceView(self.master, self._load_path, (), events=[],
            diagnostics=[], references=[], load_session=self._load_session)
        view.prepare_structure()

    def _poll_loading(self) -> None:
        if not self._load_busy:
            return
        deadline = time.perf_counter() + 0.008
        try:
            while time.perf_counter() < deadline:
                kind, payload = self._load_task.results.get_nowait()
                if kind == 'progress':
                    self._accept_progress(payload)
                elif kind == 'step':
                    self._set_progress_text(*payload)
                elif kind == 'entry':
                    self._load_data = dict(payload, events=[], diagnostics=[], references=[])
                    self._load_data['frames'] = (
                        self._load_session.open_store(payload['store']) if payload['store'] else []
                    )
                elif kind == 'catalog':
                    self._folder_catalog = payload
                elif kind == 'events' and not self._load_data['events']:
                    self._load_data['events'] = payload
                elif kind in ('events', 'diagnostics', 'references'):
                    self._load_data[kind].extend(payload)
                elif kind == 'entry_done':
                    data = self._load_data
                    for key, expected in payload.items():
                        if len(data[key]) != expected:
                            raise OSError('Resultats de chargement incomplets')
                    self._loaded_entries.append(data)
                elif kind == 'done':
                    self._load_timings = payload['timings']
                    self._prepare_loaded_view()
                    return
                elif kind == 'error':
                    self._on_error(payload)
                    return
        except Empty:
            pass
        except Exception as exc:
            self._on_error(str(exc))
            return
        self.after(10, self._poll_loading)

    def _prepare_loaded_view(self) -> None:
        if self._preloaded_trace is not None and self._preloaded_trace._loading:
            self._prepare_when_raw_ready = True
            return
        self._set_progress_text('Preparation du viewer', "Preparation de l'affichage...", 'display')
        self._accept_progress(dict(phase='display', segment=VIEW_SEGMENT, task='Preparation du viewer'))
        if self._load_mode == 'folder_catalog':
            from Views.alphaFolderView import AlphaFolderView
            view = AlphaFolderView(self.master, self._load_path, self._folder_catalog,
                                   load_session=self._load_session)
        elif self._load_mode == 'file':
            data = self._loaded_entries[0]
            view = self._prepared_view
            if view is None:
                from Views.traceView import TraceView
                view = TraceView(self.master, data['filepath'], data['frames'],
                                 events=data['events'], diagnostics=data['diagnostics'],
                                 references=data['references'], load_session=self._load_session,
                                 navigation=data.get('navigation'), preloaded_trace=self._preloaded_trace)
            else:
                view._set_analysis_data(data['frames'], data['events'], data['diagnostics'],
                                        data['references'], data.get('navigation'))
                view._preloaded_trace = self._preloaded_trace
            if self._preloaded_trace is not None:
                view.preparation_timings['prechargement_trace'] = self._raw_preload_seconds
                self._preloaded_trace = None
        else:
            from Views.folderTraceView import FolderTraceView
            entries = [TraceReportEntry(
                filepath=data['filepath'], name=data['name'], modified_ts=data['modified_ts'],
                frames=data['frames'], events=data['events'], diagnostics=data['diagnostics'],
                error_events=[event for event in data['events'] if event.severity == 'error'],
                parse_error=data['parse_error'],
            ) for data in self._loaded_entries]
            view = FolderTraceView(self.master, FolderReport(self._load_path, entries),
                                   load_session=self._load_session)
        self._prepared_view = view
        if self._load_mode in ('file', 'folder_catalog'):
            view.prepare(lambda: self._finish_loading(view), on_error=self._on_error,
                         on_progress=self._accept_progress)
        else:
            view.prepare(lambda: self._finish_loading(view), on_error=self._on_error)

    def _raw_prepared(self):
        self._raw_preload_seconds = time.perf_counter() - self._raw_preload_started
        if self._prepare_when_raw_ready and self._load_busy:
            self._prepare_when_raw_ready = False
            self.after(0, self.preparation_step, self._prepare_loaded_view, self._on_error)

    def _discard_preloaded_trace(self):
        source = getattr(self, '_preloaded_trace', None)
        if source is not None:
            source.destroy()
            self._preloaded_trace = None

    def _finish_loading(self, view) -> None:
        from Models.trace_archive import archive_root

        view._archive_root = archive_root(self._load_path)
        self._progress_tracker.ready()
        self._render_progress(force=True)
        self._load_busy = False
        self._load_session = None
        self._prepared_view = None
        self._loaded_entries = []
        self._load_data = None
        self._load_task = None
        self.master.switch_view(view)

    def destroy(self) -> None:
        self._stop_inbox()
        self._stop_file_receiver()
        self._discard_preloaded_trace()
        session = getattr(self, '_load_session', None)
        if session is not None:
            session.close()
        prepared = getattr(self, '_prepared_view', None)
        if prepared is not None:
            prepared.destroy()
        super().destroy()

    def _show_inbox(self, visible):
        """Le tableau occupe la hauteur restante ; sans lui, le contenu est centré."""
        if self._inbox is None:
            return
        self._landing_content.pack_configure(expand=not visible)
        if visible:
            self._inbox.frame.pack(fill='both', expand=True, pady=(10, 8))
        else:
            self._inbox.frame.pack_forget()

    def _fit_landing(self, height):
        """Sur un écran bas, les slogans laissent leur place au tableau."""
        compact = height / self._get_widget_scaling() < 640
        if compact == self._landing_compact:
            return
        self._landing_compact = compact
        if compact:
            for label in (self._landing_tag, self._landing_subtitle, self._landing_intro):
                label.pack_forget()
        else:
            self._landing_tag.pack(before=self._landing_title)
            self._landing_subtitle.pack(pady=(0, 6), after=self._landing_title)
            if self._signal_frame.winfo_manager():
                self._landing_intro.pack(before=self._signal_frame)

    def _show_progress(self, visible: bool) -> None:
        self._show_inbox(not visible)
        if visible:
            if self._intake_controls is not None:
                self._intake_controls.pack_forget()
            self._landing_intro.pack_forget()
            self._signal_frame.pack_forget()
            self._landing_hint.pack_forget()
            self._landing_actions.pack_configure(pady=(18, 0))
            self._progress_frame.pack(pady=(12, 0), fill='x')
            self._progress_bar.pack(padx=18, pady=(16, 8))
            self._progress_lbl.pack(padx=18)
            self._progress_step_lbl.pack(padx=18)
            self._progress_estimate_lbl.pack()
            self._progress_steps_frame.pack(padx=18, pady=(6, 12))
        else:
            self._progress_frame.pack_forget()
            self._progress_bar.pack_forget()
            self._progress_lbl.pack_forget()
            self._progress_step_lbl.pack_forget()
            self._progress_estimate_lbl.pack_forget()
            self._progress_steps_frame.pack_forget()
            self._landing_actions.pack_configure(pady=0)
            if not self._landing_compact:
                self._landing_intro.pack(before=self._landing_actions)
            self._signal_frame.pack(fill='x', pady=(8, 12), before=self._landing_actions)
            if self._intake_controls is not None:
                self._intake_controls.pack(fill='x', pady=(12, 0))
            else:
                self._landing_hint.pack(pady=(18, 0))

    def _set_progress_text(self, title: str, step: str, current_step: str | None = None) -> None:
        self._progress_lbl.configure(text=title, text_color='#b8ccdf')
        self._progress_step_lbl.configure(text=step, text_color='#96b4ca')
        self._update_progress_steps(current_step)

    def _update_progress_steps(self, current_step: str | None) -> None:
        tracker = getattr(self, '_progress_tracker', None)
        if tracker is None:
            return
        for key, label in self._progress_steps:
            row = self._progress_step_rows.get(key)
            if row is None:
                continue
            state = tracker.phase_state(key)
            if state == 'unused':
                row.pack_forget()
                continue
            if not row.winfo_manager():
                row.pack(anchor='w', padx=10, pady=1)
            if state == 'done':
                row.configure(text=f'[OK] {label}', text_color='#7ccda9')
            elif state == 'running':
                row.configure(text=f'[..] {label}', text_color=UI_COLORS['accent'])
            else:
                row.configure(text=f'[ ] {label}', text_color=UI_COLORS['dim'])

    def _accept_progress(self, payload):
        self._progress_tracker.update(payload)
        self._render_progress()

    def _render_progress(self, force=False):
        if self._progress_render_job is not None:
            if not force:
                return
            self.after_cancel(self._progress_render_job)
            self._progress_render_job = None
        remaining = .1 - (time.perf_counter() - self._progress_rendered_at)
        if remaining > 0 and not force:
            self._progress_render_job = self.after(max(1, int(remaining * 1000)), self._flush_progress)
            return
        self._progress_rendered_at = time.perf_counter()
        tracker = self._progress_tracker
        self._progress_bar.set(tracker.fraction)
        self._progress_estimate_lbl.configure(text=f'Progression estimee : {int(tracker.fraction * 100)} %')
        if tracker.task:
            self._progress_step_lbl.configure(text=tracker.task)
        self._update_progress_steps(tracker.phase)

    def _flush_progress(self):
        self._progress_render_job = None
        self._render_progress()

    def _on_loaded(self, path: str, frames, events, diagnostics, references) -> None:
        self._load_busy = False
        self._show_progress(False)
        from Views.traceView import TraceView
        view = TraceView(
            self.master,
            filepath=path,
            frames=frames,
            events=events,
            diagnostics=diagnostics,
            references=references,
        )
        self.master.switch_view(view)

    def _on_folder_loaded(self, report) -> None:
        self._load_busy = False
        self._show_progress(False)
        from Views.folderTraceView import FolderTraceView
        view = FolderTraceView(self.master, report=report)
        self.master.switch_view(view)

    def _on_error(self, msg: str) -> None:
        self._discard_preloaded_trace()
        job = getattr(self, '_progress_render_job', None)
        if job is not None:
            self.after_cancel(job)
            self._progress_render_job = None
        session = getattr(self, '_load_session', None)
        if session is not None:
            session.close()
            self._load_session = None
        prepared = getattr(self, '_prepared_view', None)
        if prepared is not None:
            prepared.destroy()
            self._prepared_view = None
        if getattr(self, '_load_busy', False):
            from Models.trace_archive import discard_archive
            discard_archive(self._load_path)
        self._load_task = None
        self._load_data = None
        self._loaded_entries = []
        self._load_busy = False
        self._update_intake_controls()
        self._show_progress(True)
        for widget in (self._progress_bar, self._progress_step_lbl,
                       self._progress_estimate_lbl, self._progress_steps_frame):
            widget.pack_forget()
        self._progress_lbl.configure(
            text=f'Erreur : {msg}', text_color='#ff6666'
        )
        self._progress_lbl.pack(padx=18, pady=14)
        self._progress_step_lbl.configure(text='')
