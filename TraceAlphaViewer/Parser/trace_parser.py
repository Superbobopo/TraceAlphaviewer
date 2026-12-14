"""
Parser pour les fichiers de trace AlphaV2 (.old).

Format d'une ligne :
    [* |L |  ] DD|HH:MM:SS.t  texte…

Le parser produit des snapshots MachineState : un état complet de la machine
par timestamp unique (granularité 0,1 s). Chaque état est obtenu en appliquant
les mises à jour successives sur le précédent (état incrémental).
"""
from __future__ import annotations

import os
import re
from collections import namedtuple
from contextlib import closing
from functools import lru_cache
from typing import Callable, Iterator, List, Optional

from Models.dimension_check import dimension_finding_code, measurement_status_from_code
from Models.measurement_identity import is_unknown_reference, record_identification, measurement_exclusion
from Models.t5_ghosts import remember_deleted, advance_ghosts, reconcile_ghosts
from Models.state import BoxInfo, MachineEvent, MachineState, _MachineStateForLoading, box_color
from Parser.trace_source import canonical_lines

# ── Regex d'en-tête de ligne ─────────────────────────────────────────────────
_HDR = re.compile(
    r'[*L ]?\s*(\d{1,2})\|(\d{2}):(\d{2}):(\d{2})\.(\d+)\s+(.*)'
)

# ── Regex d'état des convoyeurs ───────────────────────────────────────────────
_T0 = re.compile(r'\bT0:\s+(\S+)\s+eT0:(-?\d+)\s+C0:(\d+)')
_T1 = re.compile(r'\bT1:\s+(\S+)\s+eT1:(-?\d+)')
_T2 = re.compile(
    r'\bT2:\s+(\S+)\s+eT2:(-?\d+)(?:\s+eT3:(-?\d+))?\s+C2:(\d+)\s+C3:(\d+)\s+C4:(\d+)'
)
_TEA = re.compile(
    r'tEA-T3:\s+(\S+)\s+C4:(\d+)\s+C5:(\d+)\s+fgBfinT3:(\d+)'
    r'\s+eT3:(-?\d+)\s+pT3:(-?\d+)mm(?:\s+IdCB1:(\S+))?'
)
_TT3T4 = re.compile(
    r'tT3/T4:\s+(\S+)\s+eT4:(-?\d+)(?:\s+C5:(\d+))?\s+C6:(\d+)'
    r'\s+pT3:(-?\d+)mm\s+pT4:(-?\d+)mm\s+LgBtT4:(-?[\d,]+)mm'
)
_TT4T5 = re.compile(
    r'tT4\*T5:\s+(\S+)\s+C6:(\d+)\s+fgBfinT4:(\d+)\s+pT4:(-?\d+)mm'
)
_T5 = re.compile(
    r'\bT5:\s+(\S+)\s+eT5=(-?\d+).*?larg:(-?\d+).*?C9:(\d+)'
    r'.*?pT5:(-?\d+).*?eT5useO:(\d+).*?eT5useA:(\d+)'
)
_CUBESTOP_INFO = re.compile(r'\bCubeStop:([YN])\b', re.IGNORECASE)
_CUBESTOP_MOVE = re.compile(
    r'mvt\s+CubeStop\s+vers\s+le\s+(HAUT|BAS)(?:\s*\((.*?)\))?',
    re.IGNORECASE,
)
T4_DIRECTION_MIN_DELTA_MM = 2

# ── Regex d'événements boîtes ─────────────────────────────────────────────────
_BOX_INIT_T5 = re.compile(
    r'sur T5:\s+(\S+)\s+(\S+)\s+lot:(\S+)\s+\S+\s+x=(\d+)'
)
_BOX_CREATE = re.compile(
    r"Cr[eé]ation de la boite '([^']*)'\s+(.+?)\s+x=(\d+)"
    r'\s+\((\d+)x(\d+)x(\d+)\)\s+IdA:(\d+)'
)
_BOX_REMOVE = re.compile(
    r'supp\. de T5 la boite Id:(\d+)\s+ref:(\S+)'
)
_BOX_REMOVE2 = re.compile(
    r'-suppression de la boite ID:(\d+)'
)
_BOX_REMOVE3 = re.compile(
    r"Suppr\. la boite IdA:(\d+)"
)
_CB_HIST = re.compile(
    r"\bCB([12]):\s+ajout Hist_LectCB .*?(\d+)code\(s\) lu\(s\)",
    re.IGNORECASE,
)
_CB_IDENTIF = re.compile(
    r"idCB([12]):\s*-->\s*R\S*f:(\S+)\s+lot:\s*(\S*)", re.IGNORECASE
)
_CB2_NBOITE = re.compile(
    r"idCB2:\s*\(Nboite=\s*(\d+)\)", re.IGNORECASE
)
_CB2_DIRECT_IDENTIF = re.compile(
    r"idCB2:.*?Ok '([^']+)'.*?\(Nboite=\s*(\d+)\)", re.IGNORECASE
)
_T3_T4_FIN_IDB = re.compile(
    r"transfert T3->T4 termin.*?longueur=([\d,]+) mm.*?idB=(\d+)",
    re.IGNORECASE,
)
_T3_T4_REQUEST = re.compile(r"tT3/T4:\s+demande le transfert de T3->T4[^'\r\n]*'([^']*)'", re.I)
_T3_T4_ABORT = re.compile(
    r"tT3/T4:\s+(?:ERREUR-TRSF-T3-T4\b|(?:ERREUR|annulation)\s+(?:du\s+)?transfert\s+T3->T4\b)",
    re.I,
)
_AJOUT_T5_ID = re.compile(
    r"AjoutBtT5\.idA(\d+)\.idB(-?\d+)", re.IGNORECASE
)
_T4_T5_REQUEST = re.compile(r"Demande le transfert \(physique\).*?T4 vers T5 '([^']*)'", re.I)
_DB_INFO = re.compile(
    r'-->\s+(.+?)\s+(\d+)x(\d+)x(\d+)\s+[\d,]+g'
)
_RECH_INFOS = re.compile(
    r'Rech\. infos.*?pour (\S+)'
)
_MAJ_T5_POS = re.compile(
    r'MAJ \(BUTEE-T5\) boite Id:(\d+) ref:(\S*).*?nvlle dim:\d+x(\d+)\s+X:(\d+)'
)
_MAJ_T5_MESURE = re.compile(
    r"MAJ \(APRES-MESURE-LARG\) bt IdA:(\d+) '([^']*)'.*?"
    r"nvlle lxH:(\d+)x(\d+) \[x(\d+)\] X:(\d+)"
    r"(?:.*?\(BdD:(\d+)x(\d+)x(\d+)\))?"
)
_ERROR_WORD = re.compile(r'\b(err|erreur|timeout|alarme|defaut|défaut)\b', re.IGNORECASE)
_ERROR_REPEAT_DELAY = 300.0
# Position approximative d'arrivée depuis T4 (mm, coord machine) — lue dans les traces
_T5_ENTRY_X = 1060
_T5_X_BUTEE_CANONICAL = 942
_T5_X_MAX = 1750
_T5_LIST_SEP = chr(182)
_DEPL_T5 = re.compile(
    r'D[eé]place toutes les boites.*?sur (-?\d+) mm'
)
_DEPL_T5_ACTIVE = re.compile(
    r'DeplBtSurT5\.(-?\d+)mm\.Ref\S+\.idA(\d+)', re.IGNORECASE
)
_C1_SENSOR = re.compile(r'capteurC1=(\d+)')
_POUBELLE  = re.compile(r'FlagPoubellePleine\s*=\s*(\w+)', re.IGNORECASE)
_LZB       = re.compile(r'\bLzB[:\s=]+(-?\d+)')
_T4_LENGTH_SUMMARY = re.compile(
    r'longueur boite .*?\(BdD\)=(-?\d+).*?\(T2T\)=(-?\d+)'
    r'.*?\(T4C\)=(-?\d+).*?\(T4T\)=(-?\d+).*?diffT4=(-?\d+)mm',
    re.IGNORECASE,
)
_T5_WIDTH_C9_INVALID = re.compile(
    r'largeur lue sur T5\s*<\s*2mm\s+et\s+C9=1',
    re.IGNORECASE,
)

# Chaque ancre est necessaire au motif associe, sans selection exclusive de ligne.
_LINE_RULES = (
    (_CUBESTOP_INFO, 'cubestop'), (_CUBESTOP_MOVE, 'cubestop'),
    (_CB_HIST, 'hist_lectcb'),
    (_T0, 'T0:'), (_T1, 'T1:'), (_T2, 'T2:'), (_TEA, 'tEA-T3:'),
    (_TT3T4, 'tT3/T4:'), (_TT4T5, 'tT4*T5:'), (_T5, 'T5:'),
    (_T5_WIDTH_C9_INVALID, 'largeur lue sur t5'),
    (_BOX_INIT_T5, 'sur T5:'), (_BOX_CREATE, 'ation de la boite'),
    (_BOX_REMOVE, 'supp. de T5'), (_BOX_REMOVE2, '-suppression de la boite'),
    (_BOX_REMOVE3, 'Suppr. la boite'), (_MAJ_T5_POS, 'MAJ (BUTEE-T5)'),
    (_MAJ_T5_MESURE, 'MAJ (APRES-MESURE-LARG)'),
    (_DEPL_T5, 'place toutes les boites'), (_DEPL_T5_ACTIVE, 'deplbtsurt5.'),
    (_RECH_INFOS, 'Rech. infos'), (_DB_INFO, '-->'),
    (_CB_IDENTIF, 'idcb'), (_CB2_NBOITE, 'idcb2:'),
    (_CB2_DIRECT_IDENTIF, 'idcb2:'), (_T3_T4_FIN_IDB, 'transfert t3->t4 termin'),
    (_T3_T4_REQUEST, 'demande le transfert de t3->t4'), (_T3_T4_ABORT, 'tt3/t4:'),
    (_T4_T5_REQUEST, 'demande le transfert'), (_AJOUT_T5_ID, 'ajoutbtt5.'),
    (_T4_LENGTH_SUMMARY, 'longueur boite'), (_C1_SENSOR, 'capteurC1='),
    (_POUBELLE, 'flagpoubellepleine'), (_LZB, 'LzB'),
    (_ERROR_WORD, ''),
)
_LineMatches = namedtuple('_LineMatches', (
    'CUBESTOP_INFO CUBESTOP_MOVE CB_HIST T0 T1 T2 TEA TT3T4 TT4T5 T5 '
    'T5_WIDTH_C9_INVALID BOX_INIT_T5 BOX_CREATE BOX_REMOVE BOX_REMOVE2 BOX_REMOVE3 '
    'MAJ_T5_POS MAJ_T5_MESURE DEPL_T5 DEPL_T5_ACTIVE RECH_INFOS DB_INFO CB_IDENTIF '
    'CB2_NBOITE CB2_DIRECT_IDENTIF T3_T4_FIN_IDB T3_T4_REQUEST T3_T4_ABORT T4_T5_REQUEST AJOUT_T5_ID '
    'T4_LENGTH_SUMMARY C1_SENSOR POUBELLE LZB ERROR_WORD'))
_EXACT_RULES = tuple((index, pattern, anchor) for index, (pattern, anchor) in enumerate(_LINE_RULES)
                     if not pattern.flags & re.IGNORECASE)
_FOLDED_RULES = tuple((index, pattern, anchor) for index, (pattern, anchor) in enumerate(_LINE_RULES)
                      if pattern.flags & re.IGNORECASE and pattern is not _ERROR_WORD)
_EMPTY_MATCHES = _LineMatches._make((None,) * len(_LINE_RULES))


def _trace_error_match(text, folded, unicode_case):
    if (unicode_case or 'err' in folded or 'timeout' in folded or 'alarme' in folded
            or 'defaut' in folded or 'défaut' in folded):
        return _ERROR_WORD.search(text)
    return None


def _line_matches(text):
    """Decode les faits textuels seuls ; leurs effets restent sequentiels."""
    matches = None
    for index, pattern, anchor in _EXACT_RULES:
        if anchor in text and (match := pattern.search(text)):
            if matches is None:
                matches = list(_EMPTY_MATCHES)
            matches[index] = match
    folded = text.lower()
    # re.I reconnait aussi certaines lettres Unicode au-dela du latin-1 des traces.
    unicode_case = not text.isascii() and any(char in text for char in '\u0130\u0131\u017f\u212a')
    for index, pattern, anchor in _FOLDED_RULES:
        if (anchor in folded or unicode_case) and (match := pattern.search(text)):
            if matches is None:
                matches = list(_EMPTY_MATCHES)
            matches[index] = match
    if match := _trace_error_match(text, folded, unicode_case):
        if matches is None:
            matches = list(_EMPTY_MATCHES)
        matches[-1] = match
    return _EMPTY_MATCHES if matches is None else _LineMatches._make(matches)


def _ts(day: str, h: str, m: str, s: str, ds: str) -> float:
    return int(day) * 86400 + int(h) * 3600 + int(m) * 60 + int(s) + int(ds) * 0.1


def _add_event(
    state: MachineState,
    line_num: int,
    severity: str,
    kind: str,
    title: str,
    detail: str = "",
) -> None:
    state.events.append(MachineEvent(line_num, state.timestamp, state.timestamp_str,
                                     severity, kind, title, detail))


def _is_unknown_ref(ref: str) -> bool:
    return is_unknown_reference(ref) if ref else False


def _apply_identity(
    box: BoxInfo,
    barcode: str,
    lot: str = "",
    name: str = "",
    dims: Optional[tuple[int, int, int]] = None,
    line_num: int = 0,
    identity_source: str = '',
    camera_confirmed: bool = False,
) -> None:
    record_identification(box, barcode, name, line_num, identity_source, camera_confirmed)
    if box.barcode and _is_unknown_ref(box.barcode) and barcode != box.barcode:
        box.source_ref = box.barcode
    elif barcode and _is_unknown_ref(barcode) and not box.source_ref:
        box.source_ref = barcode
    if barcode:
        box.barcode = barcode
        box.color = box_color(barcode)
    if lot:
        box.lot = lot
    if name:
        box.name = name
    if dims:
        _set_bdd_dimensions(box, dims, barcode, line_num)
        box.width_mm, box.height_mm, box.length_mm = dims


def _set_bdd_dimensions(box: BoxInfo, dims: tuple[int, int, int], reference='', line_num=0) -> None:
    width, height, length = dims
    if any(v <= 0 for v in dims) or is_unknown_reference(reference or box.identified_barcode):
        return
    box.bdd_width_mm = width
    box.bdd_height_mm = height
    box.bdd_length_mm = length
    box.bdd_reference = reference or box.identified_barcode
    box.bdd_source_line = line_num


def _classify_alpha_measurement(box: BoxInfo) -> None:
    if box.measurement_status == 'c9_error':
        return
    if measurement_exclusion(box) or not box.measured_t4_line:
        box.measurement_status = ''
        return
    expected = (box.bdd_width_mm, box.bdd_height_mm, box.bdd_length_mm)
    if any(value <= 0 for value in expected):
        return
    measured_length = box.measured_t4_length_mm
    measured = (box.measured_t5_width_mm, box.measured_t5_height_mm, measured_length)
    if any(value <= 0 for value in measured):
        box.measurement_status = ''
        return
    code = dimension_finding_code(measured, expected)
    box.measurement_status = measurement_status_from_code(code)


def _copy_dimension_tracking(dst: BoxInfo, src: BoxInfo) -> None:
    dst.t5_transfer_id = src.t5_transfer_id
    dst.source_ref = src.source_ref
    dst.identified_barcode = src.identified_barcode
    dst.identified_name = src.identified_name
    dst.identity_line = src.identity_line
    dst.identity_source = src.identity_source
    dst.camera_identity_line = src.camera_identity_line
    dst.camera_identity_source = src.camera_identity_source
    dst.identity_conflict = src.identity_conflict
    dst.bdd_reference = src.bdd_reference
    dst.bdd_source_line = src.bdd_source_line
    dst.measured_t4t_length_mm = src.measured_t4t_length_mm
    dst.measured_t4_diff_mm = src.measured_t4_diff_mm
    dst.measured_t4_line = src.measured_t4_line
    dst.measured_t5_line = src.measured_t5_line
    dst.measured_height_line = src.measured_height_line
    dst.bdd_width_mm = src.bdd_width_mm
    dst.bdd_height_mm = src.bdd_height_mm
    dst.bdd_length_mm = src.bdd_length_mm
    dst.measured_t4_length_mm = src.measured_t4_length_mm
    dst.measured_t5_width_mm = src.measured_t5_width_mm
    dst.measured_t5_height_mm = src.measured_t5_height_mm
    dst.measured_t5_length_mm = src.measured_t5_length_mm
    dst.measurement_status = src.measurement_status


def _find_unique_barcode(boxes: list[BoxInfo], barcode: str) -> Optional[BoxInfo]:
    if not barcode:
        return None
    matches = [b for b in boxes if b.barcode == barcode]
    return matches[0] if len(matches) == 1 else None


def _find_t5_box(
    state: MachineState,
    id_alpha: int = 0,
    id_b: int = 0,
    barcode: str = "",
) -> Optional[BoxInfo]:
    if id_alpha:
        for box in state.boxes_on_T5:
            if box.id_alpha == id_alpha:
                return box
    if id_b:
        for box in state.boxes_on_T5:
            if box.id_b == id_b:
                return box
    return _find_unique_barcode(state.boxes_on_T5, barcode)


def _find_t4_measure_box(state: MachineState, ctx: dict) -> Optional[BoxInfo]:
    transfer = ctx.get('pending_t4_length_transfer')
    if transfer:
        matches = [b for b in state.boxes_on_T5 if b.t5_transfer_id == transfer]
        return matches[0] if len(matches) == 1 else None
    id_b = int(ctx.get('pending_t4_length_idb') or 0)
    if not id_b:
        return None
    id_a = int(ctx.get('pending_t4_length_ida') or 0)
    matches = [b for b in state.boxes_on_T5 if (b.id_alpha == id_a if id_a else b.id_b == id_b)]
    return matches[0] if len(matches) == 1 else None


def _clear_missing_active_t5(state: MachineState) -> None:
    active_id = state.t5_active_id_alpha
    if not active_id:
        return
    for box in state.boxes_on_T5:
        if box.id_alpha == active_id:
            return
    state.t5_active_id_alpha = 0
    _commit_t5_visual_motion(state)


def _set_t5_after_c9(state: MachineState, id_alpha: int) -> None:
    box = _find_t5_box(state, id_alpha=id_alpha)
    if box and box.t5_after_c9 is not True:
        box.t5_after_c9 = True


def _box_label(box: Optional[BoxInfo]) -> str:
    if not box:
        return "boite"
    if box.id_b:
        return f'idB={box.id_b}'
    return box.barcode or box.source_ref or "boite"


def _ensure_reader_box(state: MachineState, reader: str, barcode: str = "") -> Optional[BoxInfo]:
    if reader == 'CB1':
        if state.box_in_EA is None:
            state.box_in_EA = state.box_type(color=box_color(barcode or '0'))
        return state.box_in_EA
    if reader == 'CB2':
        if state.box_on_T3 is None and state.C5 == 1:
            state.box_on_T3 = state.box_type(color=box_color(barcode or '0'))
        return state.box_on_T3
    return None


def _track_motor_error(
    state: MachineState,
    line_num: int,
    ctx: dict,
    belt: str,
    et: int,
    detail: str,
) -> None:
    if et < 0 and et != -1:
        active_errors = ctx.setdefault('active_errors', {})
        previous = active_errors.get(belt)
        if previous != et:
            active_errors[belt] = et
            last_error_ts = ctx.setdefault('last_error_ts', {})
            error_key = (belt, et)
            previous_ts = last_error_ts.get(error_key)
            if previous_ts is not None and state.timestamp - previous_ts < _ERROR_REPEAT_DELAY:
                return
            last_error_ts[error_key] = state.timestamp
            _add_event(
                state, line_num, 'error', 'ERREUR',
                f'{belt} en erreur eT:{et}', detail.strip()
            )
    else:
        active_errors = ctx.get('active_errors')
        if active_errors:
            active_errors.pop(belt, None)


def _track_signal_edges(state: MachineState, line_num: int, ctx: dict) -> None:
    sensors = (state.C0, state.C2, state.C3, state.C4, state.C5, state.C6,
               state.C9, state.flag_poubelle_pleine)
    last = ctx.get('last_sensors')
    if sensors == last:
        return
    ctx['last_sensors'] = sensors
    if last is None:
        return
    labels = ('Presence T1 entree detectee', 'Presence T2 sortie detectee',
              'Presence T2 chargee detectee', 'Presence EA detectee',
              'Presence T3 detectee', 'Presence T4 detectee',
              'Laser T5 actif', 'Poubelle pleine')
    for index, (previous, value) in enumerate(zip(last, sensors)):
        if previous == 0 and value == 1:
            severity = 'warning' if index == 7 else 'info'
            _add_event(state, line_num, severity, 'CAPTEUR', labels[index])


def _track_belt_task_edge(
    state: MachineState,
    line_num: int,
    ctx: dict,
    belt: str,
    et: int,
    state_name: str,
) -> None:
    key = f'last_{belt}_et'
    previous = ctx.get(key)
    ctx[key] = et
    if previous is None or previous == et:
        return
    if abs(et) <= 2:
        return
    severity = 'error' if et < 0 else 'info'
    _add_event(
        state, line_num, severity, belt,
        f'{belt} eT:{et} {state_name}'
    )


def _track_t4_cycle(state: MachineState, line_num: int, ctx: dict) -> None:
    last_et = ctx.get('last_t4_et')
    current_box = 'boite T4'

    if last_et != state.eT4:
        ctx['last_t4_et'] = state.eT4
        if state.eT4 == 41:
            ctx['t4_cycle_id'] = ctx.get('t4_cycle_id', 0) + 1
            _add_event(
                state, line_num, 'info', 'T4',
                'T3 vers T4 demarre', f'{current_box} pT4:{state.pT4}mm'
            )
        elif state.eT4 == 42:
            _add_event(
                state, line_num, 'info', 'T4',
                'Mesure longueur T4 en cours', f'{current_box} pT4:{state.pT4}mm'
            )
        elif state.eT4 == 43 and state.LgBtT4 > 0:
            _add_event(
                state, line_num, 'info', 'T4',
                f'Longueur T4 mesuree {state.LgBtT4:.0f}mm',
                f'{current_box} C6:{state.C6} pT4:{state.pT4}mm'
            )
        elif state.eT4 == 46:
            detail = f'{current_box} C6:{state.C6} pT4:{state.pT4}mm'
            if state.LgBtT4 > 0:
                detail += f' Lg:{state.LgBtT4:.0f}mm'
            _add_event(
                state, line_num, 'info', 'T4',
                'T3 vers T4 termine', detail
            )
        elif state.eT4 == 81:
            _add_event(
                state, line_num, 'info', 'T4',
                'Transfert T4 vers T5 demarre', f'{current_box} pT4:{state.pT4}mm'
            )
        elif state.eT4 == 83:
            _add_event(
                state, line_num, 'info', 'T4',
                'Retour index T4 apres depot', f'{current_box} pT4:{state.pT4}mm'
            )
        elif state.eT4 == 85:
            _add_event(
                state, line_num, 'info', 'T4',
                'Cycle T4 termine', f'{current_box} pT4:{state.pT4}mm'
            )

    cycle_id = ctx.get('t4_cycle_id', 0)
    if (
        state.C6 == 1
        and state.LgBtT4 > 0
        and ctx.get('last_t4_c6_measure_cycle') != cycle_id
    ):
        ctx['last_t4_c6_measure_cycle'] = cycle_id
        _add_event(
            state, line_num, 'info', 'T4',
            f'C6 declenche longueur {state.LgBtT4:.0f}mm',
            f'{current_box} pT4:{state.pT4}mm'
        )


def _place_transfer_on_t4(state, box):
    state.box_on_T4 = box
    if state.box_on_T3 is box:
        state.box_on_T3 = None


def _move_t3_box_to_t4_when_loaded(state: MachineState, line_num: int, ctx: dict, c6_rising: bool) -> None:
    pending = ctx.get('pending_t3_t4_box')
    box = pending if pending is not None else state.box_on_T3
    if state.box_on_T4 is not None or box is None or state.eT4 not in (41, 42, 43):
        return
    if not (pending is not None and c6_rising) and (state.C5 != 0 or state.pT4 <= 0):
        return
    _place_transfer_on_t4(state, box)
    _add_event(
        state, line_num, 'info', 'TRANSFERT',
        f'T3->T4 en cours {_box_label(state.box_on_T4)}',
        f'eT4:{state.eT4} pT4:{state.pT4}mm'
    )


def _update_t4_direction(state: MachineState, new_pT4: int, ctx: dict) -> None:
    previous_pT4 = ctx.get('last_pT4')
    if abs(state.eT4) <= 2 or state.eT4 in (5, 51, 85):
        state.t4_direction = 0
    elif previous_pT4 is not None and new_pT4 != previous_pT4:
        delta = new_pT4 - previous_pT4
        if abs(delta) >= T4_DIRECTION_MIN_DELTA_MM:
            state.t4_direction = 1 if delta < 0 else -1
            ctx['last_t4_direction'] = state.t4_direction
        else:
            state.t4_direction = int(ctx.get('last_t4_direction') or 0)
    else:
        state.t4_direction = int(ctx.get('last_t4_direction') or 0)
    ctx['last_pT4'] = new_pT4


def _t5_visual_base(box: BoxInfo) -> int:
    # Base de rendu continue : on privilegie la position visuelle deja suivie,
    # puis la position stable Alpha si la boite vient d'etre creee.
    return int(box.t5_visual_x_pos or box.x_pos or 0)


def _t5_visual_axis_x(state: MachineState, x_pos: int) -> int:
    # Meme repere que le canvas : les grands X Alpha sont exprimes par distance
    # a la butee observee, sinon l'offset serait applique dans le mauvais sens.
    x_pos = int(x_pos)
    butee_x = int(state.t5_x_butee or 0)
    if butee_x > _T5_X_MAX and x_pos > _T5_X_MAX:
        return _T5_X_BUTEE_CANONICAL + abs(x_pos - butee_x)
    return x_pos


def _t5_alpha_x_from_visual_axis(
    state: MachineState,
    base_x_pos: int,
    visual_axis_x: int,
) -> int:
    base_x_pos = int(base_x_pos)
    visual_axis_x = int(visual_axis_x)
    butee_x = int(state.t5_x_butee or 0)
    if butee_x > _T5_X_MAX and base_x_pos > _T5_X_MAX:
        distance = visual_axis_x - _T5_X_BUTEE_CANONICAL
        if base_x_pos >= butee_x:
            return butee_x + distance
        return butee_x - distance
    return visual_axis_x


def _t5_visual_x_with_offset(state: MachineState, box: BoxInfo) -> int:
    base = _t5_visual_base(box)
    visual_axis = _t5_visual_axis_x(state, base) + int(state.t5_visual_offset_mm or 0)
    return _t5_alpha_x_from_visual_axis(state, base, visual_axis)


def _commit_t5_visual_motion(state: MachineState) -> None:
    # Avant de reinitialiser l'offset deduit de pT5, on l'integre dans chaque
    # boite sur T5. Cela evite un saut visuel au prochain MAJ.
    offset = int(state.t5_visual_offset_mm or 0)
    if offset:
        for box in state.boxes_on_T5:
            box.t5_visual_x_pos = _t5_visual_x_with_offset(state, box)
    state.t5_visual_offset_mm = 0


def _reset_t5_visual_offset(
    state: MachineState,
    ctx: Optional[dict],
    commit: bool = True,
) -> None:
    # commit=True conserve le mouvement anime avant de repartir d'une nouvelle
    # ancre pT5. commit=False est reserve aux appelants qui ont deja gere la
    # continuite visuelle ou remplacent toute la liste T5.
    if commit:
        _commit_t5_visual_motion(state)
    else:
        state.t5_visual_offset_mm = 0
    if ctx is None:
        return
    ctx['t5_visual_anchor_pT5'] = state.pT5
    ctx['t5_visual_anchor_pending'] = True


def _update_t5_visual_offset(state: MachineState, new_pT5: int, ctx: dict) -> None:
    # pT5 est un encodeur moteur : on ne l'utilise jamais comme coordonnee de
    # boite, uniquement comme delta temporaire entre deux positions Alpha stables.
    if ctx.pop('t5_visual_anchor_pending', False):
        ctx['t5_visual_anchor_pT5'] = new_pT5
        state.t5_visual_offset_mm = 0
        return

    has_positioned_box = bool(state.boxes_on_T5)
    anchor = ctx.get('t5_visual_anchor_pT5')
    if anchor is None or not has_positioned_box:
        ctx['t5_visual_anchor_pT5'] = new_pT5
        state.t5_visual_offset_mm = 0
        return

    state.t5_visual_offset_mm = new_pT5 - int(anchor)


def _t5_list_values(chunk: str) -> list[str]:
    if chunk.startswith('<Dc2>'):
        return chunk.split('<Dc2>')[1:]
    if chunk.startswith(_T5_LIST_SEP):
        return chunk.split(_T5_LIST_SEP)[1:]
    return []


def _apply_t5_list_pack(state: MachineState, text: str, ctx: Optional[dict] = None) -> bool:
    """Met a jour T5 avec la liste robot, qui contient les positions X exactes."""
    if 'ALPHA:T5-LIST-PACK' not in text:
        return False

    parsed: list[BoxInfo] = []
    previous_boxes = list(state.boxes_on_T5)
    for chunk in text.split('@'):
        values = _t5_list_values(chunk)
        if not values:
            continue
        if len(values) < 14:
            continue
        try:
            id_a = int(values[0])
            bc = values[2]
            width = int(values[4])
            height = int(values[5])
            length = int(values[6])
            x_pos = int(values[13])
        except (ValueError, IndexError):
            continue
        id_b = 0
        if ctx:
            id_b = ctx.get('ida_to_idb', {}).get(id_a, 0)
        t5_footprint = 0
        for idx, value in enumerate(values):
            if value.startswith('X990') and idx + 2 < len(values):
                try:
                    t5_footprint = int(values[idx + 1])
                except ValueError:
                    t5_footprint = 0
                break
        box = state.box_type(
            barcode=bc,
            name=values[3],
            lot=values[8] if len(values) > 8 else '',
            width_mm=width,
            height_mm=height,
            length_mm=length,
            t5_footprint_mm=t5_footprint,
            id_b=id_b,
            id_alpha=id_a,
            x_pos=x_pos,
            t5_visual_x_pos=x_pos,
            t5_entry_aligned=False,
            t5_after_c9=True,
            color=box_color(bc),
        )
        previous = (
            _find_t5_box(state, id_alpha=id_a, id_b=id_b)
            or _find_unique_barcode(previous_boxes, bc)
        )
        if previous:
            _copy_dimension_tracking(box, previous)
            record_identification(box, bc, name=values[3])
            _classify_alpha_measurement(box)
        parsed.append(box)

    if parsed or text.rstrip().endswith('@FP'):
        state.boxes_on_T5 = parsed
        if (
            state.t5_active_id_alpha
            and not any(b.id_alpha == state.t5_active_id_alpha for b in state.boxes_on_T5)
        ):
            state.t5_active_id_alpha = 0
        _reset_t5_visual_offset(state, ctx, commit=False)
        return True
    return False


def _apply_t0(state, values, text, ctx, line_num, check_signals=False):
    changed = check_signals and state.C0 != values[2]
    state.state_T0, state.eT0, state.C0 = values
    _track_motor_error(state, line_num, ctx, 'T0', state.eT0, text)
    _track_belt_task_edge(state, line_num, ctx, 'T0', state.eT0, state.state_T0)
    return changed


def _apply_t1(state, values, text, ctx, line_num, _check_signals=False):
    state.state_T1, state.eT1 = values
    _track_motor_error(state, line_num, ctx, 'T1', state.eT1, text)
    _track_belt_task_edge(state, line_num, ctx, 'T1', state.eT1, state.state_T1)
    return False


def _apply_t2(state, values, text, ctx, line_num, check_signals=False):
    changed = check_signals and (state.C2 != values[3] or state.C3 != values[4] or state.C4 != values[5])
    state.state_T2, state.eT2, et3, state.C2, state.C3, state.C4 = values
    if et3 is not None:
        state.eT3 = et3
    _track_motor_error(state, line_num, ctx, 'T2', state.eT2, text)
    if et3 is not None:
        _track_motor_error(state, line_num, ctx, 'T3', state.eT3, text)
    _track_belt_task_edge(state, line_num, ctx, 'T2', state.eT2, state.state_T2)
    return changed


def _apply_tea(state, values, text, ctx, line_num, check_signals=False):
    changed = check_signals and (state.C4 != values[1] or state.C5 != values[2])
    state.state_tEA_T3, state.C4, state.C5, state.fgBfinT3, state.eT3, state.pT3 = values
    _track_motor_error(state, line_num, ctx, 'T3', state.eT3, text)
    return changed


def _apply_tt3t4(state, values, text, ctx, line_num, check_signals=False):
    c6_rising = state.C6 == 0 and values[3] == 1
    changed = check_signals and (
        state.C6 != values[3] or (values[2] is not None and state.C5 != values[2]))
    state.state_tT3_T4, state.eT4, c5, state.C6, state.pT3, new_pT4, length = values
    if c5 is not None:
        state.C5 = c5
    _update_t4_direction(state, new_pT4, ctx)
    state.pT4 = new_pT4
    state.LgBtT4 = length
    _track_motor_error(state, line_num, ctx, 'T4', state.eT4, text)
    if state.state_tT3_T4 == 'ERREUR-TRSF-T3-T4':
        ctx.pop('pending_t3_t4_box', None)
    else:
        _move_t3_box_to_t4_when_loaded(state, line_num, ctx, c6_rising)
    _track_t4_cycle(state, line_num, ctx)
    return changed


def _apply_tt4t5(state, values, text, ctx, line_num, check_signals=False):
    changed = check_signals and state.C6 != values[1]
    state.state_tT4_T5, state.C6, state.fgBfinT4, new_pT4 = values
    _update_t4_direction(state, new_pT4, ctx)
    state.pT4 = new_pT4
    return changed


def _apply_t5(state, values, text, ctx, line_num, check_signals=False):
    changed = check_signals and state.C9 != values[3]
    state.state_T5, state.eT5, state.larg_T5, state.C9, new_pT5, use_o, use_a = values
    if state.C9 and state.t5_active_id_alpha:
        _set_t5_after_c9(state, state.t5_active_id_alpha)
    previous_pT5 = ctx.get('last_pT5')
    if abs(state.eT5) <= 2 or state.eT5 in (5, 51):
        state.t5_direction = 0
    elif previous_pT5 is not None and new_pT5 != previous_pT5:
        delta = new_pT5 - previous_pT5
        state.t5_direction = -1 if delta > 0 else 1
        ctx['last_t5_direction'] = state.t5_direction
    else:
        state.t5_direction = int(ctx.get('last_t5_direction') or 0)
    state.pT5 = new_pT5
    if previous_pT5 is not None and state.t5_ghost_boxes:
        advance_ghosts(state, new_pT5 - previous_pT5)
    _update_t5_visual_offset(state, new_pT5, ctx)
    ctx['last_pT5'] = new_pT5
    state.eT5useO = use_o
    state.eT5useA = use_a
    _track_motor_error(state, line_num, ctx, 'T5', state.eT5, text)
    return changed


# Les lignes d'état ordinaires suivent un format complet et sans événements annexes.
# Toute variante continue dans le dispatch général, y compris les messages composites.
_STATE_TOKEN = r'([A-Za-z0-9_/-]+(?:\(\d+\))?)'
_FAST_T5 = re.compile(
    r'T5:\s+' + _STATE_TOKEN +
    r'\s+eT5=(-?\d+)\s+larg:(-?\d+)\s+C9:(\d+)\s+LzB:-?\d+\s+pT5:(-?\d+)'
    r'(?:\s+pDB:-?\d+\s+larg:-?\d+)?\s+eT5useO:(\d+)\s+eT5useA:(\d+)\s*')
_T0_T1_LABEL = (r'(?:\s+(?:rech\. boite sur T\d|fin rech\. sur T\d|attend plus de boite sur C\d|'
                r'avance la boite sur T\d \(\d+s\)) \.\.\.)?')
_TEA_FIELDS = (r'(?:\s+IdCB1:[A-Za-z0-9_./-]+)?'
               r'(?:\s+Pt:-?\d+(?:[.,]\d+)?\s+Pb:-?\d+(?:[.,]\d+)?)?')


def _ordinary_pattern(pattern, suffix=''):
    return re.compile(pattern.pattern.replace(r'(\S+)', _STATE_TOKEN, 1)
                      .replace(r'(?:\s+IdCB1:(\S+))?', '') + suffix + r'\s*')


_FAST_STATUS = {
    'T0:': (_ordinary_pattern(_T0, _T0_T1_LABEL), _apply_t0),
    'T1:': (_ordinary_pattern(_T1, _T0_T1_LABEL), _apply_t1),
    'T2:': (_ordinary_pattern(_T2), _apply_t2),
    'tEA-T3:': (_ordinary_pattern(_TEA, _TEA_FIELDS), _apply_tea),
    'tT3/T4:': (_ordinary_pattern(_TT3T4), _apply_tt3t4),
    'tT4*T5:': (_ordinary_pattern(_TT4T5), _apply_tt4t5),
    'T5:': (_FAST_T5, _apply_t5),
}


def _status_values(groups, handler):
    if handler is _apply_tea:
        groups = groups[:6]
    if handler is _apply_tt3t4:
        return (groups[0], *(int(value) if value is not None else None for value in groups[1:-1]),
                float(groups[-1].replace(',', '.')))
    if handler is _apply_t2:
        return (groups[0], *(int(value) if value is not None else None for value in groups[1:]))
    return (groups[0], *map(int, groups[1:]))


def _ordinary_status(text):
    rule = _FAST_STATUS.get(text[:text.find(':') + 1])
    if rule is None:
        return None
    pattern, handler = rule
    match = pattern.fullmatch(text)
    if match is None:
        return None
    height = int(_LZB.search(text)[1]) if handler is _apply_t5 else None
    error = _trace_error_match(text, text.lower(), not text.isascii()) is not None
    return (handler, _status_values(match.groups(), handler), height, text.rstrip(),
            'BOITE-LOAD' in text, error, 'IdCB1:' in text)


def _finish_update(state, line_num, ctx):
    if state.t5_active_id_alpha:
        _clear_missing_active_t5(state)
    if state.t5_ghost_boxes:
        reconcile_ghosts(state)
    _track_signal_edges(state, line_num, ctx)


def _record_trace_error(state, text, ctx, line_num):
    seen_error_lines = ctx.setdefault('seen_error_lines', set())
    if line_num not in seen_error_lines:
        seen_error_lines.add(line_num)
        _add_event(state, line_num, 'warning', 'TRACE', 'Message erreur trace', text.strip())


def _apply_ordinary_status(state, text, ctx, line_num, status, stream_ordered=False):
    handler, values, height, _, loaded, error, reader_cb1 = status
    if reader_cb1:
        ctx['last_reader'] = 'CB1'
    changed = handler(state, values, text, ctx, line_num, stream_ordered)
    if loaded and state.box_in_EA is None:
        state.box_in_EA = state.box_type(color=box_color('0'))
    if height is not None:
        state.lzb = height
    if error:
        _record_trace_error(state, text, ctx, line_num)
    if stream_ordered:
        if changed or 'last_sensors' not in ctx:
            _track_signal_edges(state, line_num, ctx)
    else:
        _finish_update(state, line_num, ctx)


_RESTART, _T5_LIST, _LOAD_BOX, _EA_TRANSFER_DONE, _T5_ARRIVAL = (1, 2, 4, 8, 16)


def _line_effects(text):
    # Ces messages ont des effets même sans résultat dans les regex de _LINE_RULES.
    flags = 0
    if 'version logiciel VBalpha:' in text:
        flags |= _RESTART
    if 'ALPHA:T5-LIST-PACK' in text:
        flags |= _T5_LIST
    if 'T2: une boite est charg' in text or 'BOITE-LOAD' in text:
        flags |= _LOAD_BOX
    if 'le transfert (EA->T3) est termin' in text:
        flags |= _EA_TRANSFER_DONE
    if 'la boite est rendu (physiquement) sur T5' in text:
        flags |= _T5_ARRIVAL
    reader = 'CB2' if 'idCB2:' in text or 'CB2:' in text else (
        'CB1' if 'idCB1:' in text or 'CB1:' in text else '')
    return flags, reader


_TRACE_KEYWORDS = ('T0:', 'T1:', 'T2:', 'tEA-T3', 'tT3/T4', 'tT4*T5',
                   'T5:', 'BdD:', 'sur T5', 'Rech.', '-->', 'idCB1', 'idCB2', 'CB1:', 'CB2:',
                   'boite est charg', 'BOITE-LOAD', 'EA->T3', 'rendu',
                   'supp.', 'suppression', 'Suppr.', 'D\xe9place', 'MAJ (BUTEE', 'MAJ (APRES',
                   'ALPHA:T5-LIST-PACK', 'Cr\xe9ation', 'AjoutBtT5', 'DeplBtSurT5', 'capteurC1',
                   'FlagPoubelle', 'LzB', 'longueur boite', 'mesure de longueur', 'tassement',
                   'diffT4', 'CubeStop', 'version logiciel VBalpha:')
_STATUS_PREFIXES = tuple(_FAST_STATUS)
_UNKNOWN_LINE, _KNOWN_LINE, _STATUS_LINE, _GENERAL_LINE = (0, 1, 2, 3)


def _decode_line(text):
    if text.startswith(_STATUS_PREFIXES):
        status = _ordinary_status(text)
        if status is not None:
            return status[3], _STATUS_LINE, status

    raw = text.rstrip()
    for keyword in _TRACE_KEYWORDS:
        if keyword in text:
            effects = _line_effects(text)
            matches = _line_matches(text)
            if effects[0] or effects[1] or matches is not _EMPTY_MATCHES:
                return raw, _GENERAL_LINE, (matches, effects)
            return raw, _KNOWN_LINE, None
    return raw, _UNKNOWN_LINE, None


def _update(state: MachineState, text: str, ctx: dict, line_num: int, matches=None, effects=None) -> None:
    """Applique une ligne de texte sur l'etat courant."""
    if matches is None:
        matches = _line_matches(text)
    flags, reader = effects if effects is not None else _line_effects(text)
    if flags & _RESTART:
        for key in ('pending_t5_creation_box', 'pending_t4_length_transfer',
                    'pending_t4_length_idb', 'pending_t4_length_ida', 't4_t5_requested_ref',
                    'pending_t3_t4_box'):
            ctx.pop(key, None)

    if reader:
        ctx['last_reader'] = reader

    mo = matches.CUBESTOP_INFO
    if mo:
        state.cubestop_present = 1 if mo.group(1).upper() == 'Y' else 0
        if not state.cubestop_present:
            state.cubestop_position = ""
            state.cubestop_reason = ""

    mo = matches.CUBESTOP_MOVE
    if mo:
        position = mo.group(1).upper()
        reason = (mo.group(2) or "").strip()
        state.cubestop_present = 1
        state.cubestop_position = position
        state.cubestop_reason = reason
        title = "CubeStop monte" if position == "HAUT" else "CubeStop descend"
        _add_event(state, line_num, 'info', 'CUBESTOP', title, reason)

    mo = matches.CB_HIST
    if mo:
        reader = f'CB{mo.group(1)}'
        code_count = int(mo.group(2))
        ctx['last_reader'] = reader
        ctx['last_hist_reader'] = reader
        ctx['pending_reader'] = reader
        ctx['last_hist_code_count'] = code_count
        if reader == 'CB1':
            _ensure_reader_box(state, 'CB1')
            _add_event(state, line_num, 'info', 'IDENTIF', f'Lecture CB1 sur EA ({code_count} code)')
        else:
            target = _ensure_reader_box(state, 'CB2')
            if target:
                _add_event(state, line_num, 'info', 'IDENTIF', f'Lecture CB2 sur T3 ({code_count} code)')
            else:
                _add_event(
                    state, line_num, 'warning', 'IDENTIF',
                    f'Lecture CB2 sans boite T3 ({code_count} code)', f'C5:{state.C5}'
                )

    if flags & _T5_LIST:
        _apply_t5_list_pack(state, text, ctx)

    if mo := matches.T0:
        _apply_t0(state, _status_values(mo.groups(), _apply_t0), text, ctx, line_num)
    if mo := matches.T1:
        _apply_t1(state, _status_values(mo.groups(), _apply_t1), text, ctx, line_num)
    if mo := matches.T2:
        _apply_t2(state, _status_values(mo.groups(), _apply_t2), text, ctx, line_num)
    if mo := matches.TEA:
        _apply_tea(state, _status_values(mo.groups(), _apply_tea), text, ctx, line_num)
    if mo := matches.TT3T4:
        _apply_tt3t4(state, _status_values(mo.groups(), _apply_tt3t4), text, ctx, line_num)
    if mo := matches.TT4T5:
        _apply_tt4t5(state, _status_values(mo.groups(), _apply_tt4t5), text, ctx, line_num)
    if mo := matches.T5:
        _apply_t5(state, _status_values(mo.groups(), _apply_t5), text, ctx, line_num)

    if matches.T5_WIDTH_C9_INVALID:
        box = (
            _find_t5_box(state, id_alpha=state.t5_active_id_alpha)
            or (state.boxes_on_T5[-1] if len(state.boxes_on_T5) == 1 else None)
        )
        if box:
            box.measurement_status = 'c9_error'
        _add_event(
            state, line_num, 'warning', 'T5',
            'Largeur C9 invalide',
            'largeur lue sur T5 < 2mm et C9=1'
        )

    # ── Boîte initiale sur T5 ────────────────────────────────────────────────
    mo = matches.BOX_INIT_T5
    if mo:
        bc, name, lot, x = mo.group(1), mo.group(2), mo.group(3), int(mo.group(4))
        if not any(b.barcode == bc for b in state.boxes_on_T5):
            state.boxes_on_T5.append(
                state.box_type(
                    barcode=bc, name=name, lot=lot, x_pos=x,
                    t5_visual_x_pos=x, color=box_color(bc)
                )
            )
        _add_event(state, line_num, 'info', 'BOITE', f'Boite deja sur T5 {bc}', text.strip())

    # ── Création boîte sur T5 ────────────────────────────────────────────────
    mo = matches.BOX_CREATE
    if mo:
        bc   = mo.group(1)
        name = mo.group(2).strip()
        x    = int(mo.group(3))
        w, hh, lg = int(mo.group(4)), int(mo.group(5)), int(mo.group(6))
        id_a = int(mo.group(7))
        pending = ctx.pop('pending_t5_creation_box', None)
        id_b = pending.id_b if pending is not None else 0
        box = _find_t5_box(state, id_alpha=id_a, id_b=id_b)
        if box is not None and box.id_alpha not in (0, id_a):
            box = None
        if box is None and pending is not None and not pending.id_alpha:
            if any(item is pending for item in state.boxes_on_T5):
                box = pending
        if box is None:
            box = state.box_type()
            state.boxes_on_T5.append(box)
        _apply_identity(box, bc, name=name, dims=(w, hh, lg), line_num=line_num, identity_source='BdD creation')
        if not box.t5_entry_aligned:
            box.x_pos = x
            box.t5_visual_x_pos = x
            box.t5_after_c9 = False
        box.id_alpha = id_a
        if id_b:
            box.id_b = id_b
            ctx.setdefault('idb_to_ida', {})[id_b] = id_a
            ctx.setdefault('ida_to_idb', {})[id_a] = id_b
        if ctx.get('pending_t4_length_transfer') == box.t5_transfer_id or (
                id_b and ctx.get('pending_t4_length_idb') == id_b):
            ctx['pending_t4_length_ida'] = id_a
        _add_event(
            state, line_num, 'info', 'BOITE',
            f'T4->T5 {_box_label(box)} -> IdA={id_a}', f'{bc} {name} x={x}'
        )
        # La boîte n'est plus en EA ni sur T4 dès qu'elle est créée sur T5
        if state.box_on_T4 and (
            (id_b and state.box_on_T4.id_b == id_b)
            or (not id_b and state.box_on_T4.barcode == bc)
        ):
            state.box_on_T4 = None
        ctx['last_t5_transfer_idb'] = 0

    # ── Suppression boîte de T5 ──────────────────────────────────────────────
    mo = matches.BOX_REMOVE
    if mo:
        id_a = int(mo.group(1))   # Id: (id_alpha)
        bc   = mo.group(2)        # ref: (barcode)
        if id_a:
            for box in state.boxes_on_T5:
                if box.id_alpha == id_a:
                    remember_deleted(state, box, line_num)
            state.boxes_on_T5 = [b for b in state.boxes_on_T5 if b.id_alpha != id_a]
            if state.t5_active_id_alpha == id_a:
                state.t5_active_id_alpha = 0
                _reset_t5_visual_offset(state, ctx)
        else:
            victim = _find_unique_barcode(state.boxes_on_T5, bc)
            if victim:
                remember_deleted(state, victim, line_num)
                state.boxes_on_T5 = [b for b in state.boxes_on_T5 if b is not victim]
        _add_event(state, line_num, 'info', 'BOITE', f'Robot prend IdA={id_a}', bc)

    # ── Suppression boîte de T5 (format long) ──────────────────────────────
    mo = matches.BOX_REMOVE2
    if mo:
        id_a = int(mo.group(1))
        for box in state.boxes_on_T5:
            if box.id_alpha == id_a:
                remember_deleted(state, box, line_num)
        state.boxes_on_T5 = [
            b for b in state.boxes_on_T5
            if b.id_alpha != id_a
        ]
        if state.t5_active_id_alpha == id_a:
            state.t5_active_id_alpha = 0
            _reset_t5_visual_offset(state, ctx)
        _add_event(state, line_num, 'info', 'BOITE', f'Robot prend IdA={id_a}')

    # ── Suppression boîte (format "Suppr. la boite IdA:X") ─────────────────
    mo = matches.BOX_REMOVE3
    if mo:
        id_a = int(mo.group(1))
        for box in state.boxes_on_T5:
            if box.id_alpha == id_a:
                remember_deleted(state, box, line_num)
        state.boxes_on_T5 = [
            b for b in state.boxes_on_T5
            if b.id_alpha != id_a
        ]
        if state.t5_active_id_alpha == id_a:
            state.t5_active_id_alpha = 0
            _reset_t5_visual_offset(state, ctx)
        _add_event(state, line_num, 'info', 'BOITE', f'Boite retiree de T5 IdA:{id_a}')

    # ── Mise à jour position X sur T5 (après tassement) ────────────────────
    mo = matches.MAJ_T5_POS
    if mo:
        id_a = int(mo.group(1))
        bc   = mo.group(2)
        h    = int(mo.group(3))   # nvlle dim: WxH -> H = hauteur mesuree (mm)
        x    = int(mo.group(4))
        state.t5_active_id_alpha = id_a
        state.t5_x_butee = x
        _reset_t5_visual_offset(state, ctx)
        b = _find_t5_box(state, id_alpha=id_a, barcode=bc)
        id_b = ctx.get('ida_to_idb', {}).get(id_a, 0)
        if b:
            b.x_pos = x
            b.t5_visual_x_pos = x
            b.t5_entry_aligned = False
            b.t5_after_c9 = False
            b.id_alpha = id_a
            if id_b:
                b.id_b = id_b
            if h > 0:
                b.measured_t5_height_mm = h
                b.measured_height_line = line_num
                b.height_mm = h
        else:
            # Boîte pas encore suivie (ex: arrivée non capturée) — on la crée
            state.boxes_on_T5.append(state.box_type(
                barcode=bc, id_alpha=id_a, x_pos=x,
                t5_visual_x_pos=x,
                id_b=id_b, height_mm=h, measured_t5_height_mm=h, measured_height_line=line_num,
                t5_entry_aligned=False,
                t5_after_c9=False, color=box_color(bc)
            ))
        _add_event(state, line_num, 'info', 'BOITE', f'MAJ butee T5 {bc}', f'IdA:{id_a} X:{x} haut:{h}')

    # ── Déplacement global des boîtes sur T5 (tassement) ────────────────────
    mo = matches.MAJ_T5_MESURE
    if mo:
        id_a = int(mo.group(1))
        bc = mo.group(2)
        width = int(mo.group(3))
        height = int(mo.group(4))
        length = int(mo.group(5))
        x = int(mo.group(6))
        bdd_dims = None
        if mo.group(7) is not None:
            bdd_dims = (int(mo.group(7)), int(mo.group(8)), int(mo.group(9)))
        state.t5_active_id_alpha = id_a
        _reset_t5_visual_offset(state, ctx)
        b = _find_t5_box(state, id_alpha=id_a, barcode=bc)
        id_b = ctx.get('ida_to_idb', {}).get(id_a, 0)
        if b:
            # La mesure largeur fournit un vrai X Alpha apres passage C9 :
            # on recale aussi la base visuelle pour ne pas conserver une
            # ancienne position de butee.
            b.x_pos = x
            b.t5_visual_x_pos = x
            b.t5_entry_aligned = False
            b.t5_after_c9 = True
            b.id_alpha = id_a
            if id_b:
                b.id_b = id_b
            if bdd_dims:
                record_identification(b, bc, line=line_num, source='BdD MAJ')
                _set_bdd_dimensions(b, bdd_dims, bc, line_num)
            b.measured_t5_width_mm = width
            b.measured_t5_height_mm = height
            b.measured_t5_line = line_num
            b.measured_height_line = line_num
            b.measured_t5_length_mm = length
            b.width_mm = width
            b.height_mm = height
            b.length_mm = length
            _classify_alpha_measurement(b)
        else:
            bdd_w, bdd_h, bdd_l = bdd_dims or (0, 0, 0)
            b = state.box_type(
                barcode=bc, id_alpha=id_a, x_pos=x,
                id_b=id_b,
                width_mm=width, height_mm=height, length_mm=length,
                bdd_width_mm=bdd_w, bdd_height_mm=bdd_h, bdd_length_mm=bdd_l,
                measured_t5_width_mm=width,
                measured_t5_height_mm=height,
                measured_t5_length_mm=length,
                measured_t5_line=line_num, measured_height_line=line_num,
                t5_footprint_mm=width,
                t5_visual_x_pos=x,
                t5_entry_aligned=False,
                t5_after_c9=True,
                color=box_color(bc),
            )
            record_identification(b, bc, line=line_num, source='BdD MAJ')
            if bdd_dims:
                _set_bdd_dimensions(b, bdd_dims, bc, line_num)
            _classify_alpha_measurement(b)
            state.boxes_on_T5.append(b)
        _add_event(state, line_num, 'info', 'BOITE', f'MAJ mesure T5 {bc}', f'IdA:{id_a} X:{x} {width}x{height}x{length}')

    mo = matches.DEPL_T5
    if mo:
        delta = int(mo.group(1))
        # Ligne BdD confirmee : les boites deja etablies sur T5 sont deplacees
        # par la BdD, mais on garde la position deja animee par pT5.
        for b in state.boxes_on_T5:
            current_visual_x = _t5_visual_x_with_offset(state, b)
            if b.t5_entry_aligned:
                if state.t5_visual_offset_mm:
                    b.t5_visual_x_pos = current_visual_x
                continue
            b.x_pos += delta
            if state.t5_visual_offset_mm:
                b.t5_visual_x_pos = current_visual_x
            else:
                b.t5_visual_x_pos = b.x_pos
        _reset_t5_visual_offset(state, ctx, commit=False)

    # ── Mémorisation du code-barres cherché en BdD ──────────────────────────
    mo = matches.DEPL_T5_ACTIVE
    if mo:
        delta = int(mo.group(1))
        id_a = int(mo.group(2))
        state.t5_active_id_alpha = id_a

    mo = matches.RECH_INFOS
    if mo:
        ctx['pending_bc'] = mo.group(1)
        ctx['pending_name'] = ''
        ctx['pending_dims'] = None
        ctx['pending_reader'] = ctx.pop('last_hist_reader', ctx.get('last_reader', ''))

    # ── Infos BdD (nom + dimensions) ────────────────────────────────────────
    mo = matches.DB_INFO
    if mo and 'pending_bc' in ctx:
        ctx['pending_name'] = mo.group(1).strip()
        ctx['pending_dims'] = (int(mo.group(2)), int(mo.group(3)), int(mo.group(4)))
        bc = ctx['pending_bc']
        target = None
        if ctx.get('pending_reader') == 'CB2':
            target = _ensure_reader_box(state, 'CB2', bc)
        elif ctx.get('pending_reader') == 'CB1':
            target = _ensure_reader_box(state, 'CB1', bc)
        elif state.box_in_EA and (state.box_in_EA.barcode == bc or _is_unknown_ref(bc)):
            target = state.box_in_EA
        if target:
            _apply_identity(target, bc, name=ctx['pending_name'], dims=ctx['pending_dims'],
                            line_num=line_num, identity_source=ctx.get('pending_reader') or 'BdD')

    # ── Identification CB1 terminée ──────────────────────────────────────────
    mo = matches.CB_IDENTIF
    if mo:
        reader = int(mo.group(1))
        bc = mo.group(2)
        lot = mo.group(3)
        name = ctx.get('pending_name', '') if ctx.get('pending_bc') == bc else ''
        dims = ctx.get('pending_dims') if ctx.get('pending_bc') == bc else None
        if reader == 1:
            state.idCB1_barcode = bc
            state.idCB1_state = 'IDENTIFIED'
            target = _ensure_reader_box(state, 'CB1', bc)
            _apply_identity(target, bc, lot=lot, name=name, dims=dims, line_num=line_num,
                            identity_source='CB1', camera_confirmed=True)
            title = f'CB1 inconnu {bc}' if _is_unknown_ref(bc) else f'Identification CB1 {bc}'
            _add_event(state, line_num, 'info', 'IDENTIF', title, f'lot:{lot}')
        else:
            target = _ensure_reader_box(state, 'CB2', bc)
            if target:
                previous = target.source_ref or target.barcode
                _apply_identity(target, bc, lot=lot, name=name, dims=dims, line_num=line_num,
                                identity_source='CB2', camera_confirmed=True)
                ctx['last_cb2_box'] = target
                detail = f'{previous} -> {bc}' if previous and previous != bc else bc
                _add_event(state, line_num, 'info', 'IDENTIF', f'CB2 identifie {detail}', f'lot:{lot}')
            else:
                _add_event(
                    state, line_num, 'warning', 'IDENTIF',
                    f'CB2 identifie {bc} sans boite T3', f'C5:{state.C5}'
                )

    mo = matches.CB2_NBOITE
    if mo:
        id_b = int(mo.group(1))
        target = state.box_on_T3
        if target is None and state.C5 == 1:
            target = _ensure_reader_box(state, 'CB2')
        if target:
            target.id_b = id_b
            ctx.setdefault('idb_to_box', {})[id_b] = target
            _add_event(
                state, line_num, 'info', 'IDENTIF',
                f'CB2 identifie idB={id_b} -> {target.barcode or target.source_ref}'
            )
        else:
            _add_event(
                state, line_num, 'warning', 'IDENTIF',
                f'Nboite={id_b} sans boite T3', f'C5:{state.C5}'
            )

    mo = matches.CB2_DIRECT_IDENTIF
    if mo:
        bc = mo.group(1)
        id_b = int(mo.group(2))
        target = state.box_on_T3
        if target is None and state.C5 == 1:
            target = _ensure_reader_box(state, 'CB2', bc)
        if target:
            _apply_identity(target, bc, line_num=line_num, identity_source='CB2', camera_confirmed=True)
            target.id_b = id_b
            ctx.setdefault('idb_to_box', {})[id_b] = target
            _add_event(state, line_num, 'info', 'IDENTIF', f'CB2 identifie idB={id_b} -> {bc}')
        else:
            _add_event(
                state, line_num, 'warning', 'IDENTIF',
                f'Identification CB2 directe sans boite T3 {bc}', f'Nboite:{id_b} C5:{state.C5}'
            )

    # ── Boîte chargée sur T2 ─────────────────────────────────────────────────
    if flags & _LOAD_BOX:
        if state.box_in_EA is None:
            state.box_in_EA = state.box_type(color=box_color('0'))

    # ── Transfert EA → T3 terminé : boîte passe de EA vers T3/T4 ───────────
    if flags & _EA_TRANSFER_DONE:
        if state.box_in_EA:
            state.box_on_T3 = state.box_in_EA
            _add_event(
                state, line_num, 'info', 'TRANSFERT',
                f'EA vers T3 {state.box_on_T3.barcode or "boite"}'
            )
        state.box_in_EA = None

    request = matches.T3_T4_REQUEST
    if request:
        ctx.pop('pending_t3_t4_box', None)
        current = state.box_on_T3
        reference = request[1]
        if current is not None and reference and reference in (current.barcode, current.source_ref):
            ctx['pending_t3_t4_box'] = current
    if matches.T3_T4_ABORT:
        ctx.pop('pending_t3_t4_box', None)

    mo = matches.T3_T4_FIN_IDB
    if mo:
        length = float(mo.group(1).replace(',', '.'))
        id_b = int(mo.group(2))
        pending = ctx.pop('pending_t3_t4_box', None)
        if state.box_on_T4 is None:
            box = pending or state.box_on_T3 or ctx.get('idb_to_box', {}).get(id_b)
            if box is not None:
                _place_transfer_on_t4(state, box)
        if state.box_on_T4 and (pending is None or state.box_on_T4 is pending):
            state.box_on_T4.id_b = id_b
            if length > 0:
                state.box_on_T4.length_mm = int(round(length))
                state.box_on_T4.measured_t4_length_mm = int(round(length))
            ctx.setdefault('idb_to_box', {})[id_b] = state.box_on_T4
            _add_event(
                state, line_num, 'info', 'TRANSFERT',
                f'T3->T4 idB={id_b}', state.box_on_T4.barcode or state.box_on_T4.source_ref
            )

    # ── Fin de transfert T4 → T5 : box_on_T4 est ajoutée à boxes_on_T5 ──────
    request = matches.T4_T5_REQUEST
    if request:
        ctx['t4_t5_requested_ref'] = request[1]

    if flags & _T5_ARRIVAL:
        ctx.pop('pending_t5_creation_box', None)
        ctx.pop('pending_t4_length_transfer', None)
        reference = ctx.pop('t4_t5_requested_ref', None)
        if reference == '' and state.box_on_T4 is not None and state.box_on_T4.barcode:
            # Un transfert explicitement anonyme n'herite pas d'un ancien produit.
            state.box_on_T4 = state.box_type()
        bc = state.box_on_T4.barcode if state.box_on_T4 else ''
        id_b = state.box_on_T4.id_b if state.box_on_T4 else 0
        ctx['last_t5_transfer_idb'] = id_b
        ctx['pending_t4_length_idb'] = id_b
        ctx.pop('pending_t4_length_ida', None)
        if state.box_on_T4 is not None:
            b = state.box_on_T4
            # Évite le doublon si la boîte est déjà dans la liste
            box = _find_t5_box(state, id_b=b.id_b)
            if box is None:
                box = state.box_type(
                    barcode=b.barcode, source_ref=b.source_ref, name=b.name, lot=b.lot,
                    length_mm=b.length_mm, width_mm=b.width_mm, height_mm=b.height_mm,
                    bdd_width_mm=b.bdd_width_mm,
                    bdd_height_mm=b.bdd_height_mm,
                    bdd_length_mm=b.bdd_length_mm,
                    measured_t4_length_mm=b.measured_t4_length_mm,
                    measured_t5_width_mm=b.measured_t5_width_mm,
                    measured_t5_height_mm=b.measured_t5_height_mm,
                    measured_t5_length_mm=b.measured_t5_length_mm,
                    measurement_status=b.measurement_status,
                    t5_footprint_mm=b.t5_footprint_mm,
                    id_b=b.id_b, id_alpha=b.id_alpha,
                    x_pos=_T5_ENTRY_X,
                    t5_visual_x_pos=0,
                    t5_entry_aligned=True,
                    t5_after_c9=False,
                    color=b.color,
                )
                _copy_dimension_tracking(box, b)
                state.boxes_on_T5.append(box)
            else:
                box.x_pos = _T5_ENTRY_X
                box.t5_visual_x_pos = 0
                box.t5_entry_aligned = True
                box.t5_after_c9 = False
                _copy_dimension_tracking(box, b)
            box.t5_transfer_id = line_num
            ctx['pending_t5_creation_box'] = box
            ctx['pending_t4_length_transfer'] = box.t5_transfer_id
        _add_event(state, line_num, 'info', 'TRANSFERT', f'T4 vers T5 {_box_label(state.box_on_T4)}')
        state.box_on_T4 = None

    mo = matches.AJOUT_T5_ID
    if mo:
        id_a = int(mo.group(1))
        id_b = int(mo.group(2))
        ctx.setdefault('idb_to_ida', {})[id_b] = id_a
        ctx.setdefault('ida_to_idb', {})[id_a] = id_b
        box = _find_t5_box(state, id_alpha=id_a, id_b=id_b)
        if box:
            box.id_alpha = id_a
            box.id_b = id_b
            _add_event(
                state, line_num, 'info', 'TRANSFERT',
                f'T4->T5 idB={id_b} -> IdA={id_a}', box.barcode or box.source_ref
            )

    mo = matches.T4_LENGTH_SUMMARY
    if mo:
        bdd, t2t, t4c, t4t, diff = (int(v) for v in mo.groups())
        measure_box = _find_t4_measure_box(state, ctx)
        if measure_box:
            if bdd > 0 and not measure_box.bdd_length_mm:
                measure_box.bdd_length_mm = bdd
                measure_box.bdd_reference = measure_box.identified_barcode
                measure_box.bdd_source_line = line_num
            measure_box.measured_t4_length_mm = t4c
            measure_box.measured_t4t_length_mm = t4t
            measure_box.measured_t4_diff_mm = diff
            measure_box.measured_t4_line = line_num
            _classify_alpha_measurement(measure_box)
        ctx.pop('pending_t4_length_idb', None)
        ctx.pop('pending_t4_length_ida', None)
        ctx.pop('pending_t4_length_transfer', None)
        severity = 'warning' if abs(diff) > 10 else 'info'
        _add_event(
            state, line_num, severity, 'T4',
            f'Controle longueur T4 diff {diff}mm',
            f'BdD:{bdd} T2T:{t2t} T4C:{t4c} T4T:{t4t}'
        )

    # ── Boîte sur C4 / pas de boite sur C4 ──────────────────────────────────
    if state.C4 == 0 and state.box_in_EA is not None:
        pass

    # ── C1 (fin T1) ──────────────────────────────────────────────────────────
    mo = matches.C1_SENSOR
    if mo:
        state.C1 = int(mo.group(1))

    # ── FlagPoubellePleine ────────────────────────────────────────────────────
    mo = matches.POUBELLE
    if mo:
        val = mo.group(1).lower()
        state.flag_poubelle_pleine = 0 if val in ('faux', '0', 'false', 'non') else 1

    # ── LzB (mesure hauteur T5, tentative) ────────────────────────────────────
    mo = matches.LZB
    if mo:
        state.lzb = int(mo.group(1))

    if matches.ERROR_WORD:
        _record_trace_error(state, text, ctx, line_num)

    _finish_update(state, line_num, ctx)


# ── Détection de changements significatifs ────────────────────────────────────
def _is_significant(prev: MachineState, curr: MachineState) -> bool:
    """Retourne True si l'état a changé de façon notable (événement clé)."""
    if prev.t5_ghost_boxes != curr.t5_ghost_boxes:
        return True
    if curr.events:
        return True
    # Changement de capteur (transition d'état front montant/descendant)
    if (prev.C0 != curr.C0 or prev.C1 != curr.C1 or
            prev.C2 != curr.C2 or prev.C3 != curr.C3 or
            prev.C4 != curr.C4 or prev.C5 != curr.C5 or
            prev.C6 != curr.C6 or prev.C9 != curr.C9 or
            prev.flag_poubelle_pleine != curr.flag_poubelle_pleine):
        return True
    # Changement de nombre de boîtes T5 (création / suppression)
    if len(prev.boxes_on_T5) != len(curr.boxes_on_T5):
        return True
    if [
        (
            b.id_alpha, b.id_b, b.x_pos, b.t5_visual_x_pos, b.t5_after_c9,
            b.bdd_width_mm, b.bdd_height_mm, b.bdd_length_mm,
            b.measured_t4_length_mm, b.measured_t5_width_mm,
            b.measured_t5_height_mm, b.measured_t5_length_mm,
            b.measurement_status,
            b.identified_barcode, b.identity_conflict, b.identity_line,
            b.bdd_reference, b.bdd_source_line, b.measured_t4t_length_mm, b.measured_t4_diff_mm,
            b.measured_t4_line, b.measured_t5_line, b.measured_height_line,
        )
        for b in prev.boxes_on_T5
    ] != [
        (
            b.id_alpha, b.id_b, b.x_pos, b.t5_visual_x_pos, b.t5_after_c9,
            b.bdd_width_mm, b.bdd_height_mm, b.bdd_length_mm,
            b.measured_t4_length_mm, b.measured_t5_width_mm,
            b.measured_t5_height_mm, b.measured_t5_length_mm,
            b.measurement_status,
            b.identified_barcode, b.identity_conflict, b.identity_line,
            b.bdd_reference, b.bdd_source_line, b.measured_t4t_length_mm, b.measured_t4_diff_mm,
            b.measured_t4_line, b.measured_t5_line, b.measured_height_line,
        )
        for b in curr.boxes_on_T5
    ]:
        return True
    # Transition d'état important d'un convoyeur
    for a, b in (
        (prev.state_tEA_T3, curr.state_tEA_T3),
        (prev.state_tT3_T4, curr.state_tT3_T4),
        (prev.state_tT4_T5, curr.state_tT4_T5),
        (prev.state_T5,     curr.state_T5),
    ):
        if a != b:
            return True
    if prev.t4_direction != curr.t4_direction:
        return True
    if prev.t5_direction != curr.t5_direction:
        return True
    if (
        prev.t5_active_id_alpha != curr.t5_active_id_alpha
        or prev.t5_x_butee != curr.t5_x_butee
        or prev.t5_visual_offset_mm != curr.t5_visual_offset_mm
    ):
        return True
    if (
        prev.cubestop_present != curr.cubestop_present
        or prev.cubestop_position != curr.cubestop_position
        or prev.cubestop_reason != curr.cubestop_reason
    ):
        return True
    return False


# ── Fonction principale ───────────────────────────────────────────────────────
def timestamped_lines(filepath, progress_cb=None, total=0, source_metadata_output=None):
    """Horodatages et lignes canoniques communs au parser et aux diagnostics texte."""
    chunk = 1024 * 1024
    next_progress = chunk
    previous_clock = previous_fraction = None
    prefix = ''
    prefix_end = 0
    with closing(canonical_lines(filepath, source_metadata_output)) as source:
        for file_line, raw, position in source:
            if progress_cb and position >= next_progress:
                progress_cb(position, total)
                next_progress = (position // chunk + 1) * chunk

            if prefix and raw.startswith(prefix) and len(raw) > prefix_end + 2 and (
                    '0' <= raw[prefix_end] <= '9' and raw[prefix_end + 1] == ' '
                    and not raw[prefix_end + 2].isspace()):
                ds = raw[prefix_end]
                text = raw[prefix_end + 2:]
            else:
                if '|' not in raw:
                    continue
                mo = _HDR.search(raw)
                if not mo:
                    continue
                day, h, m, s, ds, text = mo.groups()
                clock = (day, h, m, s)
                if clock != previous_clock:
                    # La base entière et le libellé restent communs à cette seconde.
                    clock_base = int(day) * 86400 + int(h) * 3600 + int(m) * 60 + int(s)
                    ts_str = f"{h}:{m}:{s}"
                    previous_clock = clock
                    previous_fraction = None
                # Le raccourci exige un en-tête ancré et la même seconde littérale.
                prefix_end = mo.start(5)
                prefix = raw[:prefix_end] if mo.start() == 0 else ''
            if ds != previous_fraction:
                ts = clock_base + int(ds) * 0.1
                previous_fraction = ds

            yield file_line, ts, ts_str, text


def iter_frames(
    filepath: str,
    progress_cb: Optional[Callable[[int, int], None]] = None,
    min_dt: float = 2.0,
    source_metadata_output: Optional[dict] = None,
    *,
    _borrow_for_loading: bool = False,
) -> Iterator[MachineState]:
    """
    Parse un fichier .old en produisant des snapshots independants.

    min_dt   : intervalle minimal entre deux frames conservés (secondes).
                Défaut 2.0 s → ~1 frame/2 s + tous les événements clés.
                Un frame est toujours ajouté en cas de changement significatif.
    progress_cb(done_bytes, total_bytes) est appelé périodiquement.
    source_metadata_output reçoit les plages copiées et leurs lignes originales.
    """
    if _borrow_for_loading and min_dt > 0:
        raise ValueError('Le flux interne du chargement doit conserver chaque horodatage')
    total = os.path.getsize(filepath)

    current       = _MachineStateForLoading() if _borrow_for_loading else MachineState()
    prev_saved:    Optional[MachineState] = None
    current_ts:    Optional[float] = None
    first_ts:      Optional[float] = None
    last_saved_ts: float = -999.0
    ctx: dict     = {}

    # Les décisions mises en cache ne dépendent que du texte, jamais de la machine.
    decode = lru_cache(maxsize=16384)(_decode_line)

    with closing(timestamped_lines(filepath, progress_cb, total, source_metadata_output)) as source:
        for file_line, ts, ts_str, text in source:

            if first_ts is None:
                first_ts          = ts
                current_ts        = ts
                current.timestamp     = 0.0
                current.timestamp_str = ts_str
                current.line_num      = file_line

            if ts != current_ts:
                # -- Sauvegarde conditionnelle du frame courant ---------------
                dt = current.timestamp - last_saved_ts
                if _borrow_for_loading:
                    # Le worker projette et sérialise cette vue avant de demander la suivante.
                    yield current
                elif prev_saved is None:
                    prev_saved    = current.deep_copy()
                    last_saved_ts = current.timestamp
                    yield prev_saved
                elif min_dt <= 0 or dt >= min_dt or _is_significant(prev_saved, current):
                    prev_saved    = current.deep_copy()
                    last_saved_ts = current.timestamp
                    yield prev_saved

                # -- Mise à jour timestamp (in-place, sans copie) -------------
                current.timestamp     = ts - first_ts
                current.timestamp_str = ts_str
                current.line_num      = file_line   # première ligne de ce groupe
                current.raw_lines     = []
                current.events        = []
                current_ts = ts

            raw, kind, details = decode(text)
            current.raw_lines.append((file_line, raw, kind != _UNKNOWN_LINE))
            if kind == _STATUS_LINE:
                # Les états ordinaires ne modifient aucune identité T5.
                _apply_ordinary_status(current, text, ctx, file_line, details, True)
            elif kind == _GENERAL_LINE:
                _update(current, text, ctx, file_line, details[0], details[1])
            elif kind == _KNOWN_LINE and 'last_sensors' not in ctx:
                _track_signal_edges(current, file_line, ctx)

    # Dernier frame
    if current_ts is not None:
        yield current if _borrow_for_loading else current.deep_copy()

    if progress_cb:
        progress_cb(total, total)


def parse_file(
    filepath: str,
    progress_cb: Optional[Callable[[int, int], None]] = None,
    min_dt: float = 2.0,
    source_metadata_output: Optional[dict] = None,
) -> List[MachineState]:
    """Retourne la liste des frames, avec les memes options que iter_frames."""
    return list(iter_frames(filepath, progress_cb, min_dt, source_metadata_output))
