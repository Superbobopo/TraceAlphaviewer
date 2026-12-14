"""
TraceView – vue principale de visualisation d'une trace .old.

Layout (fidèle au PNG Layout_app) :
  ┌──────────────────────────────────────────────────────────────┐
  │  Barre titre : nom fichier | nb frames | bouton Fermer       │
  ├──────────────────────────────────┬───────────────────────────┤
  │                                  │  État capteurs & tapis    │
  │   MachineCanvas (graphique)      │  (StateTable)             │
  │                                  │                           │
  ├──────────────────────────────────┴───────────────────────────┤
  │  [|◄][◄][▶/⏸][►][►|]  ×spd ────slider──── HH:MM:SS          │
  │  Trace complète (cliquable, ligne courante surlignée)        │
  └──────────────────────────────────────────────────────────────┘
"""
from __future__ import annotations

import bisect
from Models.occurrence_order import recent_proofs, latest_incident_line
import copy
import math
import os
import threading
import webbrowser
import time
from queue import Empty
from typing import Callable, List, Optional
from collections.abc import Sequence

import customtkinter as ctk
from Widgets.ui_theme import UI_COLORS, slider_colors
import tkinter as tk
from tkinter import messagebox

from Models.diagnostic import DiagnosticIncident, build_diagnostics
from Models.box_navigation import playback_discontinuity
from Models.reference_index import ReferenceRecord, build_reference_records
from Models.state import MachineEvent, MachineState
from Models.frame_store import FrameStore
from Models.measurement_navigation import measurement_display_target, measurement_box_in_frame
from Views.BaseView import BaseView
from Widgets.diagnostic_panel import DiagnosticPanel
from Widgets.event_panel import EventPanel
from Widgets.machine_canvas import MachineCanvas, CANVAS_W, CANVAS_H
from Widgets.reference_panel import ReferencePanel
from Widgets.state_table import StateTable
from Widgets.trace_panel import TracePanel
from Models.loading_progress import ProgressEmitter, VIEW_SEGMENT

PLAY_DELAY_DEFAULT = 300   # ms entre frames en lecture auto
PLAY_INTERP_INTERVAL = 0.025
PLAY_PANEL_INTERVAL = 0.125
T5_DISCRETE_MARKERS = (
    'MAJ (BUTEE-T5)',
    'MAJ (APRES-MESURE-LARG)',
    'place toutes les boites',
    'Creation de la boite',
    'Création de la boite',
    'AjoutBtT5',
    'ALPHA:T5-LIST-PACK',
    'T5-DEL-PACK',
    'Suppr. la boite IdA',
    'supp. boite T5',
    'la boite est rendu (physiquement) sur T5',
)
SPEED_MIN = 0.1
SPEED_MAX = 10.0
SPEED_SLIDER_MIN = math.log2(SPEED_MIN)
SPEED_SLIDER_MAX = math.log2(SPEED_MAX)
NAV_BAR_H = 42
PROOF_BAR_H = 34
RESIZE_HANDLE_H = 7


class TraceView(BaseView):

    def __init__(
        self,
        master,
        filepath: str,
        frames: Sequence[MachineState],
        events: list[MachineEvent] | None = None,
        diagnostics: list[DiagnosticIncident] | None = None,
        references: list[ReferenceRecord] | None = None,
        return_view: BaseView | None = None,
        on_close: Callable[[], None] | None = None,
        load_session=None,
        owns_load_session: bool = True,
        source_name: str = '',
        navigation=None,
        preloaded_trace=None,
        **kwargs,
    ):
        self._ui_palette = UI_COLORS
        super().__init__(master, fg_color=UI_COLORS['background'], **kwargs)
        self._filepath    = filepath
        self._report_bridge = None
        self._bridge_job = None
        self._return_view = return_view
        self._on_close    = on_close
        self._load_session = load_session
        self._owns_load_session = owns_load_session
        self._source_name = source_name or os.path.basename(filepath)
        self._prepared = False
        self._structure_prepared = False
        self.preparation_timings = {}
        self._preloaded_trace = preloaded_trace
        self._set_analysis_data(frames, events, diagnostics, references, navigation)
        self._idx         = 0
        self._playing     = False
        self._play_job: Optional[str] = None
        self._play_delay  = PLAY_DELAY_DEFAULT
        self._play_transition = None
        self._shown_state = None
        self._panels_sync_at = 0.0
        self._panels_pending = False
        self._preview_target = None
        self._tracking_spans = ()
        self._tracking_starts = ()
        self._details_visible = True
        self._current_error_line: Optional[int] = None
        self._details_height = 280
        self._speed_value = 1.0
        self._resize_job: Optional[str] = None
        self._drag_start_y = 0
        self._drag_start_details_height = self._details_height
        tk.Misc.bind(self, '<Configure>', self._on_view_resize, add='+')

    def _set_analysis_data(self, frames, events, diagnostics, references, navigation):
        self._frames = frames
        self._navigation = navigation or {}
        self._events = events if events is not None else self._collect_events(frames)
        self._diagnostics = diagnostics if diagnostics is not None else build_diagnostics(frames, self._events)
        self._references = references if references is not None else build_reference_records(frames, self._events)
        self._error_events = self._navigation.get('error_events') if 'error_events' in self._navigation else (
            [event for event in self._events if event.severity == 'error']
            + self._diagnostic_error_events(self._diagnostics)
        )

        # Table de correspondance fichier-ligne → index frame (tri croissant)
        # Chaque entrée = (line_num_fichier, frame_idx)
        self._line_map: List[tuple] = [] if isinstance(frames, FrameStore) else sorted(
            [(f.line_num, i) for i, f in enumerate(frames)],
            key=lambda x: x[0]
        )

    def _on_view_resize(self, event):
        if event.widget is self and hasattr(self, '_bottom_pane') and self._bottom_pane.winfo_exists():
            self._queue_bottom_height(self._details_height)

    def _collect_events(self, frames: List[MachineState]) -> List[MachineEvent]:
        events: list[MachineEvent] = []
        seen: set[tuple] = set()
        for frame in frames:
            for event in frame.events:
                key = (event.line_num, event.kind, event.title)
                if key in seen:
                    continue
                events.append(event)
                seen.add(key)
        return sorted(events, key=lambda e: (e.line_num, e.kind, e.title))

    def _diagnostic_error_events(self, diagnostics: list[DiagnosticIncident]) -> list[MachineEvent]:
        events: list[MachineEvent] = []
        for incident in diagnostics:
            if incident.code != 'T5_STALE_UNMEASURED_BOX' or incident.severity != 'error':
                continue
            events.append(MachineEvent(
                line_num=latest_incident_line(incident),
                timestamp=incident.end_time,
                timestamp_str=incident.end_time_str,
                severity='error',
                kind='DIAG',
                title=f'{incident.title} ({incident.code})',
                detail=incident.summary,
            ))
        return events

    # ── Affichage / fermeture ─────────────────────────────────────────────────
    def show(self) -> None:
        super().show()
        if not self._prepared:
            self._build_title_bar()
            self._build_split_layout()
            self._prepared = True
        if self._trace_panel._loaded_filepath != self._filepath:
            self._trace_panel.load_file(self._filepath)
        if self._frames:
            self._go_to(0)
        self._diagnostic_panel.prepare_web_report()

    def prepare_structure(self) -> None:
        """Construit les commandes et le schéma qui ne dépendent pas des analyses."""
        self._build_split_layout(build_children=False, pack_main=False)
        self._build_middle(self._middle_pane, build_panels=False)
        self._build_bottom(self._bottom_pane, build_trace=False)
        self._structure_prepared = True

    def prepare(self, on_ready, on_error=None, on_progress=None) -> None:
        started = time.perf_counter()
        layout_delay = 0 if self._structure_prepared else 5
        progress = ProgressEmitter(lambda _kind, payload: on_progress(payload), segment=VIEW_SEGMENT)
        def report(task, completed, state='running'):
            if on_progress:
                # Le worker a termine le premier quart avant de transmettre la vue.
                progress.emit('display', task, 25 + 75 * completed / 8, 100, '%', state=state)

        report('Construction du viewer', 0)
        self._build_title_bar()
        report('En-tete du viewer', 1)
        raw_started = None
        display_ready = False
        raw_errors = []

        def raw_ready():
            self.preparation_timings['texte_brut'] = time.perf_counter() - raw_started

        def layout():
            if self._structure_prepared:
                self._main_pane.pack(fill='both', expand=True, side='top')
            else:
                self._build_split_layout(build_children=False)
            report('Disposition du viewer', 2)
            self.after(layout_delay, self.preparation_step, middle, on_error)

        def middle():
            tick = time.perf_counter()
            if self._structure_prepared:
                self._build_analysis_tabs(self._analysis_frame)
            else:
                self._build_middle(self._middle_pane)
            self.preparation_timings['panneaux'] = time.perf_counter() - tick
            report('Panneaux du viewer', 3)
            self.after(layout_delay, self.preparation_step, bottom, on_error)

        def bottom():
            tick = time.perf_counter()
            if self._structure_prepared:
                last = max(1, len(self._frames) - 1)
                self._slider.configure(to=last, number_of_steps=last)
                self._lbl_error_pos.configure(text=self._error_pos_text())
                self._build_trace_area(self._details_frame)
            else:
                self._build_bottom(self._bottom_pane)
            self.preparation_timings['player'] = time.perf_counter() - tick
            report('Commandes du viewer', 4)
            nonlocal raw_started
            raw_started = time.perf_counter()
            if self._trace_panel._loaded_filepath == self._filepath:
                raw_ready()
            else:
                self._trace_panel.load_file(self._filepath, on_ready=raw_ready,
                                           on_error=raw_errors.append, on_progress=on_progress)
            self.after(80, lambda: self._set_bottom_height(self._details_height))
            self.after(5, self.preparation_step, wait_panels, on_error)

        def wait_panels():
            nonlocal display_ready
            if raw_errors:
                raise OSError(raw_errors[0])
            panels = (self._event_panel, self._error_panel, self._reference_panel, self._diagnostic_panel)
            remaining = sum(bool(panel.loading) for panel in panels)
            if not remaining and not display_ready:
                display_ready = True
                report('Viewer prepare', 8, state='done')
                self.preparation_timings['affichage'] = time.perf_counter() - started
            elif not display_ready:
                report('Premieres pages des panneaux', 8 - remaining)
            if remaining or self._trace_panel._loading:
                self.after(5, self.preparation_step, wait_panels, on_error)
            else:
                if self._trace_panel._loaded_filepath != self._filepath:
                    return
                self._prepared = True
                self.preparation_timings['total'] = time.perf_counter() - started
                on_ready()

        self.after(layout_delay, self.preparation_step, layout, on_error)

    def destroy(self) -> None:
        self._stop_playback(refresh=False)
        if self._preloaded_trace is not None:
            self._preloaded_trace.destroy()
            self._preloaded_trace = None
        self._close_report_bridge()
        if self._load_session is not None and self._owns_load_session:
            self._load_session.close()
        super().destroy()

    def hide(self) -> None:
        self._close_report_bridge()
        super().hide()
        self._stop_playback(refresh=False)
        if self._resize_job:
            self.after_cancel(self._resize_job)
            self._resize_job = None
        # Une vue de retour conserve ses panneaux ; les autres sont detruites par switch_view.

    # ── Barre de titre ────────────────────────────────────────────────────────
    def _build_title_bar(self) -> None:
        bar = ctk.CTkFrame(self, fg_color=UI_COLORS['surface'], height=38, corner_radius=0)
        bar.pack(fill='x', side='top')
        bar.pack_propagate(False)

        ctk.CTkButton(bar, text='✕ Fermer', width=80, height=28,
                      fg_color=UI_COLORS['control'], hover_color='#aa2233',
                      text_color='#cc8888', font=('Consolas', 11),
                      command=self._close).pack(side='right', padx=8, pady=4)
        self._omega_toolbar_btn = None
        if isinstance(self._frames, FrameStore) and (
                self._frames.source_metadata.get('filepath') or self._frames.source_metadata.get('sources')):
            self._omega_toolbar_btn = ctk.CTkButton(
                bar, text='Joindre Oméga…', width=134, height=28, state='disabled',
                font=('Segoe UI', 12, 'bold'), fg_color=UI_COLORS['selected'],
                hover_color=UI_COLORS['selected_hover'], text_color=UI_COLORS['text'])
            self._omega_toolbar_btn.pack(side='right', padx=(8, 0), pady=4)

        fname = self._source_name
        ctk.CTkLabel(bar, text=f'  {fname}',
                     font=('Consolas', 12, 'bold'),
                     text_color=UI_COLORS['muted']).pack(side='left', padx=12)

        self._lbl_stats = ctk.CTkLabel(
            bar,
            text=f'{len(self._frames)} frames | {len(self._diagnostics)} incidents | {len(self._events)} evenements',
            font=('Consolas', 11),
            text_color=UI_COLORS['dim'],
        )
        self._lbl_stats.pack(side='left', padx=8)

        # Heure + numéro de ligne courant
        self._lbl_ts = ctk.CTkLabel(bar, text='00:00:00',
                                     font=('Consolas', 13, 'bold'),
                                     text_color=UI_COLORS['accent'])
        self._lbl_ts.pack(side='left', padx=16)

        self._lbl_frame = ctk.CTkLabel(bar, text='0 / 0',
                                        font=('Consolas', 10),
                                        text_color=UI_COLORS['dim'])
        self._lbl_frame.pack(side='left', padx=4)

        self._lbl_line = ctk.CTkLabel(bar, text='L. —',
                                       font=('Consolas', 10),
                                       text_color='#ffaa44')
        self._lbl_line.pack(side='left', padx=8)

    # ── Zone centrale : graphique (gauche) + état capteurs/tapis (droite) ─────
    def _build_split_layout(self, build_children=True, *, pack_main=True) -> None:
        self._main_pane = ctk.CTkFrame(self, fg_color=UI_COLORS['background'], corner_radius=0)
        if pack_main:
            self._main_pane.pack(fill='both', expand=True, side='top')

        self._bottom_pane = ctk.CTkFrame(
            self._main_pane,
            fg_color=UI_COLORS['panel'],
            corner_radius=0,
            height=self._bottom_total_height(),
        )
        self._bottom_pane.pack(fill='x', side='bottom')
        self._bottom_pane.pack_propagate(False)

        self._middle_pane = ctk.CTkFrame(self._main_pane, fg_color=UI_COLORS['background'], corner_radius=0)
        self._middle_pane.pack(fill='both', expand=True, side='top')

        if build_children:
            self._build_middle(self._middle_pane)
            self._build_bottom(self._bottom_pane)
            self.after(80, lambda: self._set_bottom_height(self._details_height))

    def _bottom_total_height(self) -> int:
        details_h = self._details_height if self._details_visible else 0
        handle_h = RESIZE_HANDLE_H if self._details_visible else 0
        proof_h = PROOF_BAR_H if self._preview_target else 0
        return NAV_BAR_H + proof_h + (handle_h + details_h) / self._get_widget_scaling()

    def _current_bottom_height(self) -> int:
        if not hasattr(self, '_details_frame') or not self._details_visible:
            return self._details_height
        height = self._details_frame.winfo_height()
        return max(160, height if height > 1 else self._details_height)

    def _set_bottom_height(self, bottom_height: int) -> None:
        if not hasattr(self, '_bottom_pane') or not hasattr(self, '_details_frame') or not self._details_frame.winfo_exists():
            return

        scale = self._get_widget_scaling()
        proof_h = PROOF_BAR_H if self._preview_target else 0
        available = self.winfo_height() - (38 + NAV_BAR_H + proof_h + 12) * scale - CANVAS_H - RESIZE_HANDLE_H - 8
        maximum = max(100, int(available)) if self.winfo_height() > 1 else bottom_height
        self._details_height = min(maximum, max(100, int(bottom_height)))
        if self._details_visible:
            self._details_frame.configure(height=self._details_height / scale)
        self._bottom_pane.configure(height=self._bottom_total_height())

    def _start_details_resize(self, event) -> None:
        self._drag_start_y = event.y_root
        self._drag_start_details_height = self._current_bottom_height()

    def _drag_details_resize(self, event) -> None:
        delta = event.y_root - self._drag_start_y
        self._queue_bottom_height(self._drag_start_details_height - delta)

    def _queue_bottom_height(self, bottom_height: int) -> None:
        self._pending_details_height = max(160, int(bottom_height))
        if self._resize_job is None:
            self._resize_job = self.after_idle(self._apply_pending_bottom_height)

    def _apply_pending_bottom_height(self) -> None:
        self._resize_job = None
        self._set_bottom_height(getattr(self, '_pending_details_height', self._details_height))

    def _set_scaling(self, *args, **kwargs):
        super()._set_scaling(*args, **kwargs)
        if hasattr(self, '_bottom_pane') and self._bottom_pane.winfo_exists():
            self.after_idle(lambda: self._set_bottom_height(self._details_height))

    def _build_middle(self, parent, *, build_panels=True) -> None:
        mid = ctk.CTkFrame(parent, fg_color=UI_COLORS['background'], corner_radius=0)
        mid.pack(fill='both', expand=True)

        # Graphique machine (gauche, largeur fixe = taille native du canvas)
        canvas_frame = tk.Frame(mid, bg=UI_COLORS['surface'], width=CANVAS_W + 8)
        canvas_frame.pack(side='left', fill='y', padx=(6, 3), pady=6)
        canvas_frame.pack_propagate(False)

        self._machine_canvas = MachineCanvas(canvas_frame, width=CANVAS_W, height=CANVAS_H)
        self._machine_canvas.pack(padx=2, pady=2)

        self._analysis_frame = ctk.CTkFrame(mid, fg_color=UI_COLORS['background'], corner_radius=0)
        self._analysis_frame.pack(side='right', fill='both', expand=True, padx=(3, 6), pady=6)
        self._build_analysis_tabs(self._analysis_frame, build_panels=build_panels)

    # ── Zone bas : navigation + trace complète ────────────────────────────────
    def _build_bottom(self, parent, *, build_trace=True) -> None:
        bottom = ctk.CTkFrame(parent, fg_color=UI_COLORS['panel'], corner_radius=0)
        bottom.pack(fill='both', expand=True)

        # -- Barre navigation --
        nav_bar = ctk.CTkFrame(bottom, fg_color=UI_COLORS['surface'],
                                height=42, corner_radius=0)
        nav_bar.pack(fill='x', side='top')
        nav_bar.pack_propagate(False)
        self._navigation_bar = nav_bar

        btn_cfg = dict(width=36, height=30, fg_color=UI_COLORS['control'],
                       hover_color=UI_COLORS['hover'], font=('Consolas', 13),
                       text_color=UI_COLORS['text'])

        ctk.CTkButton(nav_bar, text='|◄', **btn_cfg,
                      command=self._go_start).pack(side='left', padx=(8, 2), pady=4)
        ctk.CTkButton(nav_bar, text='◄',  **btn_cfg,
                      command=self._step_back).pack(side='left', padx=2)
        self._btn_play = ctk.CTkButton(nav_bar, text='▶', **btn_cfg,
                                        command=self._toggle_play)
        self._btn_play.pack(side='left', padx=2)
        ctk.CTkButton(nav_bar, text='►',  **btn_cfg,
                      command=self._step_fwd).pack(side='left', padx=2)
        ctk.CTkButton(nav_bar, text='►|', **btn_cfg,
                      command=self._go_end).pack(side='left', padx=2)

        ctk.CTkLabel(nav_bar, text='×', font=('Consolas', 10),
                     text_color=UI_COLORS['dim']).pack(side='left', padx=(10, 0))
        speed_btn_cfg = dict(width=32, height=26, fg_color=UI_COLORS['control'],
                             hover_color=UI_COLORS['hover'], font=('Consolas', 11, 'bold'),
                             text_color=UI_COLORS['text'])
        ctk.CTkButton(nav_bar, text='◄◄', **speed_btn_cfg,
                      command=self._speed_down).pack(side='left', padx=(4, 2), pady=6)
        self._speed_var = tk.DoubleVar(value=0.0)
        ctk.CTkSlider(nav_bar, from_=SPEED_SLIDER_MIN, to=SPEED_SLIDER_MAX, **slider_colors(self),
                      number_of_steps=200,
                      variable=self._speed_var, width=88, height=14,
                      command=self._on_speed_change).pack(
            side='left', padx=2, pady=14)
        ctk.CTkButton(nav_bar, text='►►', **speed_btn_cfg,
                      command=self._speed_up).pack(side='left', padx=(2, 4), pady=6)
        self._lbl_speed = ctk.CTkLabel(nav_bar, text='x1.00',
                                       font=('Consolas', 10),
                                       text_color=UI_COLORS['muted'], width=42)
        self._lbl_speed.pack(side='left', padx=(0, 6))

        n = max(1, len(self._frames) - 1)
        self._slider_var = tk.IntVar(value=0)
        self._slider = ctk.CTkSlider(nav_bar, from_=0, to=n, **slider_colors(self),
                                      number_of_steps=n,
                                      variable=self._slider_var,
                                      command=self._on_slider)
        self._slider.pack(side='left', fill='x', expand=True, padx=8, pady=14)

        self._lbl_time = ctk.CTkLabel(nav_bar, text='--:--:--',
                                       font=('Consolas', 13, 'bold'),
                                       text_color=UI_COLORS['accent'], width=80)
        self._lbl_time.pack(side='right', padx=10)

        self._btn_details = ctk.CTkButton(nav_bar, text='Masquer details',
                                          width=116, height=28,
                                          fg_color=UI_COLORS['control'],
                                          hover_color=UI_COLORS['hover'],
                                          font=('Consolas', 10),
                                          text_color=UI_COLORS['text'],
                                          command=self._toggle_details)
        self._btn_details.pack(side='right', padx=(0, 6), pady=5)
        self._btn_search = ctk.CTkButton(
            nav_bar, text='🔍', font=('Segoe UI Symbol', 16), width=30, height=30,
            fg_color=UI_COLORS['control'], hover_color=UI_COLORS['hover'], text_color=UI_COLORS['text'],
            command=self._toggle_trace_search)
        self._btn_search.pack(side='right', padx=(0, 6), pady=5)
        self._btn_next_error = ctk.CTkButton(nav_bar, text='Err►', width=48, height=30,
                      fg_color='#3a2028', hover_color='#5a2834',
                      font=('Consolas', 11, 'bold'), text_color='#ff9999',
                      command=self._next_error)
        self._btn_next_error.pack(side='right', padx=2, pady=4)
        self._btn_prev_error = ctk.CTkButton(nav_bar, text='Err◄', width=48, height=30,
                      fg_color='#3a2028', hover_color='#5a2834',
                      font=('Consolas', 11, 'bold'), text_color='#ff9999',
                      command=self._prev_error)
        self._btn_prev_error.pack(side='right', padx=(2, 2), pady=4)
        self._lbl_error_pos = ctk.CTkLabel(nav_bar, text=self._error_pos_text(),
                                           font=('Consolas', 10),
                                           text_color='#cc7777', width=62)
        self._lbl_error_pos.pack(side='right', padx=(4, 8))

        self._proof_bar = ctk.CTkFrame(bottom, fg_color=UI_COLORS['surface'], height=PROOF_BAR_H, corner_radius=0)
        self._proof_bar.pack_propagate(False)
        self._proof_label = ctk.CTkLabel(self._proof_bar, text='', text_color=UI_COLORS['text'])
        self._proof_label.pack(side='left', padx=8)
        ctk.CTkButton(self._proof_bar, text='Aller à la preuve', width=118, height=24,
                      command=self._go_to_proof).pack(side='right', padx=(0, 8), pady=4)
        ctk.CTkButton(self._proof_bar, text='Effacer le repère', width=112, height=24,
                      fg_color=UI_COLORS['control'], command=self._clear_preview).pack(side='right', padx=8)

        self._resize_handle = tk.Frame(bottom, bg=UI_COLORS['border'], height=RESIZE_HANDLE_H, cursor='sb_v_double_arrow')
        self._resize_handle.pack(fill='x', side='top')
        self._resize_handle.bind('<ButtonPress-1>', self._start_details_resize)
        self._resize_handle.bind('<B1-Motion>', self._drag_details_resize)

        self._details_frame = ctk.CTkFrame(bottom, fg_color=UI_COLORS['background'], corner_radius=0)
        self._details_frame.pack(fill='both', expand=True, side='top')
        self._details_frame.pack_propagate(False)
        if build_trace:
            self._build_trace_area(self._details_frame)

        # Raccourcis clavier
        self.bind_shortcut('<Left>', self._step_back)
        self.bind_shortcut('<Right>', self._step_fwd)
        self.bind_shortcut('<space>', self._toggle_play)
        self.bind_shortcut('<Home>', self._go_start)
        self.bind_shortcut('<End>', self._go_end)
        self.bind_shortcut('e', self._next_error)
        self.bind_shortcut('E', self._prev_error)
        self.bind_shortcut('<Control-f>', self._open_trace_search)

    def _prepare_analysis_tabs(self, parent):
        tabs = ctk.CTkTabview(parent, fg_color=UI_COLORS['background'],
                              segmented_button_fg_color=UI_COLORS['surface'],
                              segmented_button_selected_color=UI_COLORS['selected'],
                              segmented_button_selected_hover_color=UI_COLORS['selected'],
                              segmented_button_unselected_color=UI_COLORS['control'],
                              segmented_button_unselected_hover_color=UI_COLORS['hover'],
                              text_color=UI_COLORS['text'],
                              height=250)
        tabs.pack(fill='both', expand=True)
        for name in ('Capteurs & Tapis', 'Diagnostic', 'References', 'Erreur', 'Evenements'):
            tabs.add(name)
        self._state_table = StateTable(tabs.tab('Capteurs & Tapis'))
        self._state_table.pack(fill='both', expand=True, padx=0, pady=0)
        self._analysis_tabs = tabs

    def _build_analysis_tabs(self, parent, *, build_panels=True) -> None:
        if hasattr(ctk, 'CTkTabview'):
            if not hasattr(self, '_analysis_tabs'):
                self._prepare_analysis_tabs(parent)
            if not build_panels:
                return
            tabs = self._analysis_tabs
            self._diagnostic_panel = DiagnosticPanel(
                tabs.tab('Diagnostic'), self._diagnostics,
                frames=self._frames,
                on_incident_click=self._on_incident_click,
                load_session=self._load_session,
                on_report_open=self._open_linked_report,
                on_measurement_click=self._on_trace_click,
                on_measurement_sample=self._on_measurement_sample,
                source_name=self._source_name,
                omega_button=self._omega_toolbar_btn,
            )
            self._diagnostic_panel.pack(fill='both', expand=True, padx=0, pady=0)
            self._reference_panel = ReferencePanel(
                tabs.tab('References'), self._references,
                navigation=self._navigation.get('references'),
                on_reference_click=self._on_reference_click,
                line_label=self._source_line_label if self._is_group() else None,
            )
            self._reference_panel.pack(fill='both', expand=True, padx=0, pady=0)
            self._error_panel = EventPanel(
                tabs.tab('Erreur'), self._error_events,
                navigation=self._navigation.get('errors'),
                on_event_click=self._on_event_click,
                title='ERREURS',
                line_label=self._source_line_label if self._is_group() else None,
                empty_text='Aucune erreur detectee',
                show_error_descriptions=True,
            )
            self._error_panel.pack(fill='both', expand=True, padx=0, pady=0)
            self._event_panel = EventPanel(
                tabs.tab('Evenements'), self._events,
                navigation=self._navigation.get('events'),
                frames=self._frames,
                on_event_click=self._on_event_click,
                show_belt_filters=True,
                line_label=self._source_line_label if self._is_group() else None,
                load_session=self._load_session,
            )
            self._event_panel.pack(fill='both', expand=True, padx=0, pady=0)
            tabs.set('Diagnostic')
        elif build_panels:
            self._build_analysis_fallback_tabs(parent)

    def _build_analysis_fallback_tabs(self, parent) -> None:
        header = ctk.CTkFrame(parent, fg_color=UI_COLORS['surface'], height=32, corner_radius=0)
        header.pack(fill='x')
        header.pack_propagate(False)
        content = ctk.CTkFrame(parent, fg_color=UI_COLORS['background'], corner_radius=0)
        content.pack(fill='both', expand=True)

        self._analysis_fallback_tab_frames = {}
        for name in ('Capteurs & Tapis', 'Diagnostic', 'References', 'Erreur', 'Evenements'):
            frame = ctk.CTkFrame(content, fg_color=UI_COLORS['background'], corner_radius=0)
            self._analysis_fallback_tab_frames[name] = frame
            ctk.CTkButton(
                header, text=name, width=110, height=26,
                fg_color=UI_COLORS['control'], hover_color=UI_COLORS['hover'],
                text_color=UI_COLORS['text'], font=('Consolas', 10),
                command=lambda n=name: self._show_analysis_fallback_tab(n),
            ).pack(side='left', padx=4, pady=3)

        self._state_table = StateTable(self._analysis_fallback_tab_frames['Capteurs & Tapis'])
        self._state_table.pack(fill='both', expand=True)
        self._diagnostic_panel = DiagnosticPanel(
            self._analysis_fallback_tab_frames['Diagnostic'], self._diagnostics,
            frames=self._frames,
            on_incident_click=self._on_incident_click,
            load_session=self._load_session,
            on_report_open=self._open_linked_report,
            on_measurement_click=self._on_trace_click,
            on_measurement_sample=self._on_measurement_sample,
            source_name=self._source_name,
            omega_button=self._omega_toolbar_btn,
        )
        self._diagnostic_panel.pack(fill='both', expand=True)
        self._reference_panel = ReferencePanel(
            self._analysis_fallback_tab_frames['References'], self._references,
                navigation=self._navigation.get('references'),
            on_reference_click=self._on_reference_click,
            line_label=self._source_line_label if self._is_group() else None,
        )
        self._reference_panel.pack(fill='both', expand=True)
        self._error_panel = EventPanel(
            self._analysis_fallback_tab_frames['Erreur'], self._error_events,
                navigation=self._navigation.get('errors'),
            on_event_click=self._on_event_click,
            title='ERREURS',
            line_label=self._source_line_label if self._is_group() else None,
            empty_text='Aucune erreur detectee',
            show_error_descriptions=True,
        )
        self._error_panel.pack(fill='both', expand=True)
        self._event_panel = EventPanel(
            self._analysis_fallback_tab_frames['Evenements'], self._events,
                navigation=self._navigation.get('events'),
            line_label=self._source_line_label if self._is_group() else None,
            frames=self._frames,
            on_event_click=self._on_event_click,
            show_belt_filters=True,
            load_session=self._load_session,
        )
        self._event_panel.pack(fill='both', expand=True)
        self._show_analysis_fallback_tab('Diagnostic')

    def _show_analysis_fallback_tab(self, name: str) -> None:
        for tab_name, frame in self._analysis_fallback_tab_frames.items():
            if tab_name == name:
                frame.pack(fill='both', expand=True)
            else:
                frame.pack_forget()

    def _build_trace_area(self, parent) -> None:
        self._trace_panel = TracePanel(
            parent,
            on_line_click=self._on_trace_click,
            line_label=self._source_line_label if self._is_group() else None,
            height=240,
        )
        if self._preloaded_trace is not None:
            self._trace_panel.adopt_loaded(self._preloaded_trace)
            self._preloaded_trace.destroy()
            self._preloaded_trace = None
        self._trace_panel.pack(fill='both', expand=True)

    def _open_trace_search(self) -> None:
        if not self._details_visible:
            self._toggle_details()
        self._trace_panel.set_search_visible(True)

    def _toggle_trace_search(self) -> None:
        if self._trace_panel._search_visible and self._details_visible:
            self._trace_panel.set_search_visible(False)
        else:
            self._open_trace_search()

    def _toggle_details(self) -> None:
        if self._details_visible:
            self._details_height = max(160, self._current_bottom_height())
            self._details_frame.pack_forget()
            self._resize_handle.pack_forget()
            self._btn_details.configure(text='Afficher details')
            self._details_visible = False
            self._bottom_pane.configure(height=self._bottom_total_height())
        else:
            self._resize_handle.pack(fill='x', side='top')
            self._details_frame.pack(fill='both', expand=True, side='top')
            self._btn_details.configure(text='Masquer details')
            self._details_visible = True
            self.after(20, lambda: self._set_bottom_height(self._details_height))

    def _error_pos_text(self) -> str:
        if not self._error_events:
            return 'Err 0/0'
        if self._current_error_line is None:
            return f'Err -/{len(self._error_events)}'
        for idx, event in enumerate(self._error_events, 1):
            if event.line_num == self._current_error_line:
                return f'Err {idx}/{len(self._error_events)}'
        return f'Err -/{len(self._error_events)}'

    def _set_error_reference(self, line_num: Optional[int]) -> None:
        if self._current_error_line == line_num:
            return
        self._current_error_line = line_num
        if hasattr(self, '_lbl_error_pos'):
            self._lbl_error_pos.configure(text=self._error_pos_text())

    def _reset_error_reference(self) -> None:
        self._set_error_reference(None)

    # ── Navigation ────────────────────────────────────────────────────────────
    def _go_to(self, idx: int, state=None) -> None:
        if not self._frames:
            return
        idx = max(0, min(idx, len(self._frames) - 1))
        self._idx = idx
        try:
            st = self._frames[idx] if state is None else state
        except OSError as exc:
            self._stop_playback()
            messagebox.showerror('Lecture trace', str(exc))
            return

        self._shown_state = st
        self._draw_playback_state(st)

        # Tableau capteurs + tapis
        self._state_table.update_state(st)

        # Titre
        self._lbl_ts.configure(text=st.timestamp_str)
        self._lbl_frame.configure(text=f'{idx + 1} / {len(self._frames)}')
        self._lbl_line.configure(text=self._source_line_label(st.line_num))
        t = int(st.timestamp)
        h, r = divmod(t, 3600); m, s = divmod(r, 60)
        self._lbl_time.configure(text=f'{h:02d}:{m:02d}:{s:02d}')

        # Slider
        self._slider_var.set(idx)

        now = time.monotonic()
        if not self._playing or now - self._panels_sync_at >= PLAY_PANEL_INTERVAL:
            self._sync_panels(st, now)
        else:
            self._panels_pending = True

    def _sync_panels(self, st, now):
        self._panels_sync_at = now
        self._panels_pending = False
        start_line = st.line_num
        # Fin = dernière ligne raw du frame, ou start si vide
        if st.raw_lines:
            end_line = st.raw_lines[-1][0]
        else:
            end_line = start_line
        self._trace_panel.highlight_lines(start_line, end_line)
        self._event_panel.highlight_for_line(start_line)
        self._reference_panel.highlight_for_line(start_line)
        if hasattr(self, '_error_panel'):
            self._error_panel.highlight_for_line(start_line)
        self._diagnostic_panel.highlight_for_line(start_line)

    def _draw_playback_state(self, state):
        span_index = bisect.bisect_right(self._tracking_starts, self._idx) - 1
        if span_index >= 0:
            _, last, signature = self._tracking_spans[span_index]
            if self._idx <= last:
                self._machine_canvas.update_state(state, signature)
                return
        self._machine_canvas.update_state(state)

    def _set_preview(self, target, refresh=True):
        self._preview_target = target
        self._tracking_spans = tuple((start, end, tuple(signature))
                                     for start, end, signature in target['spans']) if target else ()
        self._tracking_starts = tuple(span[0] for span in self._tracking_spans)
        if hasattr(self, '_proof_bar'):
            if target:
                self._proof_label.configure(text=f"Preuve · {self._source_line_label(target['line'])}")
                self._proof_bar.pack(fill='x', side='top', after=self._navigation_bar)
            else:
                self._proof_bar.pack_forget()
            self._set_bottom_height(self._details_height)
        if refresh and self._shown_state is not None:
            self._draw_playback_state(self._shown_state)

    def _clear_preview(self):
        self._set_preview(None)

    def _go_to_proof(self):
        if self._preview_target:
            self._stop_playback(refresh=False)
            self._go_to(self._preview_target['anchor'])
            line = self._preview_target['line']
            self._trace_panel.highlight_lines(line, line)

    def _rewind_for_report(self, line, seconds):
        anchor = self._frame_for_file_line(line)
        store = self._frames
        segments = getattr(store, 'source_metadata', {}).get('segments', ())
        if segments and isinstance(store, FrameStore):
            lower = segments[store.segment_index_for_frame(anchor)]['first_frame']
        else:
            lower = 0
        start = store[anchor].timestamp - seconds
        destination = bisect.bisect_right(store, start, lower, anchor + 1,
                                           key=lambda frame: frame.timestamp) - 1
        self._stop_playback(refresh=False)
        self._reset_error_reference()
        self._set_preview(None, refresh=False)
        self._go_to(max(lower, destination))

    def _frame_for_file_line(self, file_line: int) -> int:
        """Retourne l'index du frame qui contient la ligne fichier donnée."""
        if isinstance(self._frames, FrameStore):
            return self._frames.frame_index_for_line(file_line)
        keys = [x[0] for x in self._line_map]
        pos = bisect.bisect_right(keys, file_line) - 1
        if pos < 0:
            return 0
        return self._line_map[pos][1]

    def _source_line_label(self, line: int) -> str:
        if self._is_group():
            location = self._frames.source_location(line)
            return f"{location['name']} · L.{location['source_line']}"
        return f'L. {line:,}'

    def _is_group(self) -> bool:
        return isinstance(self._frames, FrameStore) and bool(self._frames.source_metadata.get('sources'))

    def _on_trace_click(self, file_line: int) -> None:
        """Callback clic sur la trace → navigation vers le frame correspondant."""
        idx = self._frame_for_file_line(file_line)
        self._stop_playback()
        self._reset_error_reference()
        self._go_to(idx)

    def _on_measurement_sample(self, sample, axis='length'):
        index, _ = measurement_display_target(sample)
        if not 0 <= index < len(self._frames):
            raise ValueError('L\'etat complet de cette mesure est indisponible.')
        measurement_box_in_frame(self._frames[index], sample)
        self._stop_playback()
        self._reset_error_reference()
        self._go_to(index)

    def _on_event_click(self, event: MachineEvent) -> None:
        """Callback clic sur un événement → navigation vers le frame correspondant."""
        idx = self._frame_for_file_line(event.line_num)
        self._stop_playback()
        self._set_error_reference(event.line_num if event.severity == 'error' else None)
        self._go_to(idx)

    def _on_incident_click(self, incident: DiagnosticIncident) -> None:
        """Rejoint la dernière occurrence, avec son état complet pour une mesure."""
        measurements = recent_proofs([sample for sample in incident.examples
                                     if sample.get('display_frame_index') is not None])
        if measurements:
            axis = {'T4_LENGTH': 'length', 'T5_WIDTH': 'width', 'T5_HEIGHT': 'height'}.get(incident.code, 'length')
            self._on_measurement_sample(measurements[0], axis)
            return
        idx = self._frame_for_file_line(latest_incident_line(incident))
        self._stop_playback()
        self._reset_error_reference()
        self._go_to(idx)

    def _open_linked_report(self, path):
        from Models.report_bridge import ReportBridge
        if self._report_bridge is None:
            self._report_bridge = ReportBridge()
            self._bridge_job = self.after(30, self._poll_report_bridge)
        bridge = self._report_bridge

        def register():
            try:
                url = bridge.register(path)
                self.post_ui(open_url, url)
            except Exception as exc:
                self.post_ui(messagebox.showerror, 'Rapport web', str(exc))

        def open_url(url):
            if self._report_bridge is bridge and self._visible:
                webbrowser.open(url, new=2)
        threading.Thread(target=register, daemon=True).start()

    def _poll_report_bridge(self):
        self._bridge_job = None
        bridge = self._report_bridge
        if bridge is None or bridge.closed.is_set():
            return
        try:
            target, complete, result = bridge.commands.get_nowait()
        except Empty:
            pass
        else:
            if not complete.is_set():
                try:
                    if not self._visible or self._disposed.is_set():
                        raise RuntimeError('La trace source doit etre ouverte dans le viewer.')
                    line = target['line']
                    last_line = (max([self._frames[-1].line_num] +
                                     [row[0] for row in self._frames[-1].raw_lines]) if self._frames else 0)
                    if not 1 <= line <= last_line:
                        raise RuntimeError('La ligne de cet exemple est indisponible.')
                    preview = target.get('box_navigation')
                    if preview is not None:
                        anchor, destination = preview['anchor'], preview['preview']
                        if (not preview.get('store') or preview['store'] != getattr(self._frames, 'box_navigation_id', None)
                                or not 0 <= destination <= anchor < len(self._frames)):
                            raise RuntimeError('Ce repère ne correspond plus à la session. Régénérez le rapport.')
                        if target.get('sample'):
                            measurement_box_in_frame(self._frames[anchor], target['sample'])
                        elif preview['line'] != line or self._frame_for_file_line(line) != anchor:
                            raise RuntimeError('Cette preuve ne correspond plus à la trace. Régénérez le rapport.')
                        self._stop_playback(refresh=False)
                        self._reset_error_reference()
                        self._set_preview(preview, refresh=False)
                        self._go_to(destination)
                    elif target.get('rewind_seconds'):
                        self._rewind_for_report(line, target['rewind_seconds'])
                    elif target.get('sample'):
                        self._set_preview(None, refresh=False)
                        self._on_measurement_sample(target['sample'], target.get('axis', 'length'))
                    else:
                        self._set_preview(None, refresh=False)
                        self._on_trace_click(line)
                    if preview is None:
                        self._trace_panel.highlight_lines(line, line)
                    if target.get('source_line') and not self._details_visible:
                        self._toggle_details()
                    if hasattr(self, '_analysis_tabs'):
                        self._analysis_tabs.set('Diagnostic')
                    elif hasattr(self, '_show_analysis_fallback_tab'):
                        self._show_analysis_fallback_tab('Diagnostic')
                    incident = next((i for i in self._diagnostics if i.code == target['code'] and
                                     i.first_line == target['first_line']), None)
                    if incident:
                        self._diagnostic_panel._show_details(incident)
                    if target.get('sample'):
                        self._diagnostic_panel._show_measurement_sample(target['sample'], target.get('axis', 'length'))
                    self.winfo_toplevel().deiconify()
                    self.winfo_toplevel().lift()
                    result.update(ok=True, line=line)
                except Exception as exc:
                    result.update(error=str(exc))
                complete.set()
        self._bridge_job = self.after(30, self._poll_report_bridge)

    def _close_report_bridge(self):
        if self._bridge_job is not None:
            self.after_cancel(self._bridge_job)
            self._bridge_job = None
        if self._report_bridge is not None:
            self._report_bridge.close()
            self._report_bridge = None

    def _on_reference_click(self, record: ReferenceRecord) -> None:
        """Callback clic sur une reference -> navigation vers sa premiere apparition."""
        line = record.first_line or record.robot_line or record.last_line
        idx = self._frame_for_file_line(line)
        self._stop_playback()
        self._reset_error_reference()
        self._go_to(idx)

    def _go_to_event(self, event: MachineEvent) -> None:
        self._stop_playback()
        self._set_error_reference(event.line_num if event.severity == 'error' else None)
        self._go_to(self._frame_for_file_line(event.line_num))

    def _next_error(self) -> None:
        if not self._error_events:
            return
        current_line = (
            self._current_error_line
            if self._current_error_line is not None
            else (self._frames[self._idx].line_num if self._frames else 0)
        )
        for event in self._error_events:
            if event.line_num > current_line:
                self._go_to_event(event)
                return
        self._go_to_event(self._error_events[0])

    def _prev_error(self) -> None:
        if not self._error_events:
            return
        current_line = (
            self._current_error_line
            if self._current_error_line is not None
            else (self._frames[self._idx].line_num if self._frames else 0)
        )
        for event in reversed(self._error_events):
            if event.line_num < current_line:
                self._go_to_event(event)
                return
        self._go_to_event(self._error_events[-1])

    def _go_start(self) -> None:
        self._stop_playback(); self._reset_error_reference(); self._go_to(0)

    def _go_end(self) -> None:
        self._stop_playback(); self._reset_error_reference(); self._go_to(len(self._frames) - 1)

    def _step_fwd(self) -> None:
        self._stop_playback(refresh=False)
        self._reset_error_reference()
        self._go_to(self._idx + 1)

    def _step_back(self) -> None:
        self._stop_playback(refresh=False)
        self._reset_error_reference()
        self._go_to(self._idx - 1)

    def _on_slider(self, val) -> None:
        self._stop_playback(); self._reset_error_reference(); self._go_to(int(float(val)))

    def _on_speed_change(self, val) -> None:
        speed = max(SPEED_MIN, min(SPEED_MAX, 2 ** float(val)))
        self._speed_value = speed
        previous_delay = self._play_delay
        self._play_delay = max(10, int(PLAY_DELAY_DEFAULT / speed))
        if self._playing and self._play_transition:
            now = time.monotonic()
            elapsed = min(1.0, max(0.0, (now - self._play_started) * 1000 / previous_delay))
            self._play_started = now - elapsed * self._play_delay / 1000
            if self._play_job:
                self.after_cancel(self._play_job)
            self._play_job = None
            self._schedule_play_tick()
        if hasattr(self, '_lbl_speed'):
            self._lbl_speed.configure(text=f'x{speed:.2f}')

    def _set_speed(self, speed: float) -> None:
        speed = max(SPEED_MIN, min(SPEED_MAX, speed))
        self._speed_var.set(math.log2(speed))
        self._on_speed_change(math.log2(speed))

    def _speed_down(self) -> None:
        self._set_speed(self._speed_value / 2)

    def _speed_up(self) -> None:
        self._set_speed(self._speed_value * 2)

    # ── Lecture automatique ───────────────────────────────────────────────────
    def _box_key(self, box) -> Optional[tuple[str, object]]:
        if box is None:
            return None
        if box.id_alpha:
            return ('id_alpha', box.id_alpha)
        if box.id_b:
            return ('id_b', box.id_b)
        if box.barcode:
            return ('barcode', box.barcode)
        if box.source_ref:
            return ('source_ref', box.source_ref)
        return None

    def _same_box(self, left, right) -> bool:
        key = self._box_key(left)
        return key is not None and key == self._box_key(right)

    def _lerp_number(self, start, end, ratio: float):
        value = float(start) + (float(end) - float(start)) * ratio
        return int(round(value)) if isinstance(start, int) and isinstance(end, int) else value

    def _raw_texts(self, st: MachineState):
        for raw in st.raw_lines:
            if isinstance(raw, tuple) and len(raw) >= 2:
                yield str(raw[1])
            else:
                yield str(raw)

    def _has_t5_discrete_line(self, st: MachineState) -> bool:
        return any(
            marker in text
            for text in self._raw_texts(st)
            for marker in T5_DISCRETE_MARKERS
        )

    def _t5_transition_is_continuous(self, start: MachineState, end: MachineState) -> bool:
        if self._has_t5_discrete_line(end):
            return False
        if [b.t5_deleted_line for b in start.t5_ghost_boxes] != [b.t5_deleted_line for b in end.t5_ghost_boxes]:
            return False
        start_boxes = {
            self._box_key(box): box
            for box in start.boxes_on_T5
            if self._box_key(box) is not None
        }
        end_boxes = {
            self._box_key(box): box
            for box in end.boxes_on_T5
            if self._box_key(box) is not None
        }
        if len(start_boxes) != len(start.boxes_on_T5) or len(end_boxes) != len(end.boxes_on_T5):
            return False
        if set(start_boxes) != set(end_boxes):
            return False
        return all(
            start_boxes[key].t5_entry_aligned == end_boxes[key].t5_entry_aligned
            and (not start_boxes[key].id_b or not end_boxes[key].id_b
                 or start_boxes[key].id_b == end_boxes[key].id_b)
            for key in start_boxes
        )

    def _interpolated_state(
        self,
        start: MachineState,
        end: MachineState,
        ratio: float,
        prepared=None,
    ) -> MachineState:
        st = copy.copy(start)
        t5_continuous, t4_continuous, pairs = prepared if prepared is not None else self._prepare_interpolation(start, end)
        st.pT3 = self._lerp_number(start.pT3, end.pT3, ratio)
        if t5_continuous:
            st.pT5 = self._lerp_number(start.pT5, end.pT5, ratio)
            st.t5_visual_offset_mm = self._lerp_number(
                start.t5_visual_offset_mm,
                end.t5_visual_offset_mm,
                ratio,
            )
        if t4_continuous:
            st.pT4 = self._lerp_number(start.pT4, end.pT4, ratio)
            st.LgBtT4 = self._lerp_number(start.LgBtT4, end.LgBtT4, ratio)
        if t5_continuous:
            st.t5_ghost_boxes = [previous if previous.t5_ghost_x_mm == following.t5_ghost_x_mm else
                                 self._interpolate_ghost(previous, following, ratio)
                                 for previous, following in zip(start.t5_ghost_boxes, end.t5_ghost_boxes)]
            st.boxes_on_T5 = []
            for before, after in pairs:
                x_pos = self._lerp_number(before.x_pos, after.x_pos, ratio)
                visual_x = self._lerp_number(before.t5_visual_x_pos, after.t5_visual_x_pos, ratio)
                box = before
                if (x_pos, visual_x) != (before.x_pos, before.t5_visual_x_pos):
                    box = copy.copy(before)
                    box.x_pos, box.t5_visual_x_pos = x_pos, visual_x
                st.boxes_on_T5.append(box)
        return st

    def _interpolate_ghost(self, before, after, ratio):
        ghost = copy.copy(before)
        ghost.t5_ghost_x_mm = self._lerp_number(before.t5_ghost_x_mm, after.t5_ghost_x_mm, ratio)
        return ghost

    def _prepare_interpolation(self, start, end):
        continuous = self._t5_transition_is_continuous(start, end)
        pairs = ()
        if continuous:
            following = {self._box_key(box): box for box in end.boxes_on_T5}
            pairs = tuple((box, following[self._box_key(box)]) for box in start.boxes_on_T5)
        return continuous, self._same_box(start.box_on_T4, end.box_on_T4), pairs

    def _toggle_play(self) -> None:
        if self._playing:
            self._stop_playback()
        else:
            self._start_playback()

    def _start_playback(self) -> None:
        if not self._frames or self._idx >= len(self._frames) - 1:
            return
        self._playing = True
        self._btn_play.configure(text='⏸')
        self._play_started = time.monotonic()
        self._prepare_next_transition()
        self._schedule_play_tick()

    def _stop_playback(self, refresh=True) -> None:
        was_playing = self._playing
        self._playing = False
        if self._play_job:
            self.after_cancel(self._play_job)
            self._play_job = None
        self._play_transition = None
        if was_playing:
            self._btn_play.configure(text='▶')
            if refresh and self._shown_state is not None:
                self._draw_playback_state(self._shown_state)
                if self._panels_pending:
                    self._sync_panels(self._shown_state, time.monotonic())

    def _prepare_next_transition(self):
        if self._idx >= len(self._frames) - 1:
            self._stop_playback()
            return
        try:
            start = self._shown_state if self._shown_state is not None else self._frames[self._idx]
            end = self._frames[self._idx + 1]
        except OSError as exc:
            self._stop_playback()
            messagebox.showerror('Lecture trace', str(exc))
            return
        changes_source = isinstance(self._frames, FrameStore) and (
            self._frames.segment_index_for_frame(self._idx) != self._frames.segment_index_for_frame(self._idx + 1))
        prepared = None if changes_source or playback_discontinuity(start, end) else self._prepare_interpolation(start, end)
        self._play_transition = (start, end, prepared)

    def _schedule_play_tick(self):
        if self._playing and self._play_transition:
            remaining = self._play_started + self._play_delay / 1000 - time.monotonic()
            interval = min(remaining, PLAY_INTERP_INTERVAL) if self._play_transition[2] is not None else remaining
            self._play_job = self.after(max(1, math.ceil(interval * 1000)), self._play_tick)

    def _play_tick(self):
        self._play_job = None
        if not self._playing or not self._play_transition:
            return
        start, end, prepared = self._play_transition
        now = time.monotonic()
        duration = self._play_delay / 1000
        deadline = self._play_started + duration
        if now >= deadline:
            self._reset_error_reference()
            self._go_to(self._idx + 1, state=end)
            self._play_started = deadline if now - deadline < duration else now
            self._prepare_next_transition()
        elif prepared is not None:
            self._draw_playback_state(self._interpolated_state(start, end, (now - self._play_started) / duration,
                                                              prepared))
        self._schedule_play_tick()

    # ── Fermeture ─────────────────────────────────────────────────────────────
    def _close(self) -> None:
        self._stop_playback()
        if self._on_close is not None:
            self._on_close()
            return
        if self._return_view is not None:
            self.master.switch_view(self._return_view)
            return
        from Views.accueilView import AccueilView
        self.master.switch_view(AccueilView(self.master))
