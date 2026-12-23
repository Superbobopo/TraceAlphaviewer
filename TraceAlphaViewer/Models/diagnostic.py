from __future__ import annotations

from bisect import bisect_left, bisect_right
from operator import itemgetter
from datetime import timedelta
import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import NamedTuple

from Models.dimension_check import (
    DIMENSION_TOLERANCE_MM,
    dimension_finding_code as _shared_dimension_finding_code,
    dimension_ok as _shared_dimension_ok,
    dimension_tuple_matches_unordered as _shared_dimension_tuple_matches_unordered,
)
from Models.et_codes import et_description
from Models.diagnostic_knowledge import knowledge
from Models.identification_analysis import identification_cycles, unknown_reference, unknown_t3_recovery
from Models.state import MachineEvent, MachineState
from Models.robot_drain import drain_metrics, drain_metric_text, TraceCalendar, date_drain_metrics, trace_period
from Models.t5_list import t5_list_records as _iter_t5_list_records
from Models.c2_analysis import analyze_c2, analyze_c3, signal_metric_text
from Models.c5_analysis import analyze_c5, c5_metric_text, c5_is_critical
from Models.dimension_check import dimension_severity
from Models.trace_observations import (
    analyze_motor_communication, analyze_code_modes, analyze_turntable, observation_metric_text, observations,
)
from Models.trace_calendar import trace_calendar, TraceLines, clock_seconds, observation_clock
from Models.diagnostic_summary import normalize_summary_incidents, motor_metrics


class DiagnosticState(NamedTuple):
    """Projection immuable des seuls champs lus par les diagnostics de lignes."""
    timestamp: float
    timestamp_str: str
    C6: int


@dataclass
class DiagnosticIncident:
    severity: str
    title: str
    belt: str = ""
    code: str = ""
    first_line: int = 0
    last_line: int = 0
    start_time: float = 0.0
    end_time: float = 0.0
    start_time_str: str = ""
    end_time_str: str = ""
    count: int = 0
    summary: str = ""
    symptom: str = ""
    probable_causes: list[str] = field(default_factory=list)
    checks: list[str] = field(default_factory=list)
    confidence: str = ""
    event_lines: list[int] = field(default_factory=list)
    measurement_stats: dict = field(default_factory=dict)
    examples: list[dict] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)

    def duration_label(self) -> str:
        duration = max(0, int(self.end_time - self.start_time))
        minutes, seconds = divmod(duration, 60)
        hours, minutes = divmod(minutes, 60)
        if hours:
            return f"{hours}h{minutes:02d}m{seconds:02d}s"
        if minutes:
            return f"{minutes}m{seconds:02d}s"
        return f"{seconds}s"


_MOTOR_ERROR = re.compile(r'^(T\d)\s+en erreur eT:(-?\d+)')
_T4_DIFF = re.compile(r'Controle longueur T4 diff\s+(-?\d+)mm')
_TRACE_T4_INIT_REQUEST = re.compile(r'InitMachine:\s+demande initialisation de T4', re.IGNORECASE)
_TRACE_T5_DEM_VIDAGE = re.compile(r'OMEGA:T5-DemVidageComplet', re.IGNORECASE)
_TRACE_017 = re.compile(r'017-Avt:\s*boite coinc.ee sur C4 apr.s .* ejects', re.IGNORECASE)
_TRACE_C4_STUCK_AFTER_EJECTS = re.compile(
    r'boite\s+coinc\S*\s+sur\s+C4\s+apr\S*s.*ject',
    re.IGNORECASE,
)
_TRACE_028 = re.compile(r'028-Avt:\s*d.faut communication carte moteurs', re.IGNORECASE)
_TRACE_118 = re.compile(r'118-Vide T5 suite blocage poubelle', re.IGNORECASE)
_ALPHA_RESET_UPTIME = re.compile(
    r'Temps depuis RESET carte ALPHA\s*:\s*(\d+)\s*mn',
    re.IGNORECASE,
)
_ALPHA_RESET_MAX_RESTART_MINUTES = 10
_ALPHA_RESET_MIN_DROP_MINUTES = 5
_CUBESTOP_INFO = re.compile(r'\bCubeStop:([YN])\b', re.IGNORECASE)
_CUBESTOP_MOVE = re.compile(
    r'mvt\s+CubeStop\s+vers\s+le\s+(HAUT|BAS)(?:\s*\((.*?)\))?',
    re.IGNORECASE,
)
_CUBESTOP_TEA = re.compile(
    r'tEA-T3:\s+(\S+)\s+C4:(\d+)\s+C5:(\d+)\s+fgBfinT3:(\d+)'
    r'\s+eT3:(-?\d+)\s+pT3:(-?\d+)mm',
    re.IGNORECASE,
)
_CUBESTOP_TEA_ERROR = re.compile(r'tEA-T3:\s+ERREUR transfert EA->T3\s+(-?\d+)', re.IGNORECASE)
_CUBESTOP_TRANSFER_DONE = re.compile(r'le transfert \(EA->T3\) est termin', re.IGNORECASE)
_T2_C4_TRANSFER_ERROR = re.compile(r'T2:\s+Transfert de T2->EA termin\S* sur ERREUR -88\b', re.I)
C4_TRANSFER_ERRORS = (('T2', '-88'), ('T3', '-43'))
_CAMERA_HIST = re.compile(
    r'\bCB([12]):\s+ajout Hist_LectCB .*?boite n\S*?(\d+)\s+(\d+)code\(s\) lu\(s\)',
    re.IGNORECASE,
)
_CAMERA_SUCCESS_READER = re.compile(r'\bidCB([12]):', re.IGNORECASE)
_CAMERA_SUCCESS_TOKEN = re.compile(r'(?:/Soh/|<Soh>|\x01)(\d+)', re.IGNORECASE)
_CAMERA_UNKNOWN_THRESHOLD = 0.07
_CAMERA_MIN_BOXES_FOR_INACTIVE = 50
_CAMERA_EXPECTED = {
    'CB1': ('1', '2', '4', '5', '6'),
    'CB2': ('3',),
}
_DIMENSION_TOLERANCE_MM = DIMENSION_TOLERANCE_MM
_T5_WIDTH_C9_INVALID = re.compile(
    r'largeur lue sur T5\s*<\s*2mm\s+et\s+C9=1',
    re.IGNORECASE,
)
_T5_BOX_CREATE = re.compile(
    r"Cr\S*ation de la boite '([^']*)'\s+(.+?)\s+x=(\d+)"
    r"\s+\((\d+)x(\d+)x(\d+)\)\s+IdA:(\d+)",
    re.IGNORECASE,
)
_T5_AJOUT = re.compile(r"AjoutBtT5\.idA(\d+)\.idB(-?\d+)", re.IGNORECASE)
_T5_BUTEE = re.compile(
    r"MAJ \(BUTEE-T5\) boite Id:(\d+) ref:(\S*).*?nvlle dim:\d+x(\d+)\s+X:(\d+)",
    re.IGNORECASE,
)
_T5_MESURE = re.compile(
    r"MAJ \(APRES-MESURE-LARG\) bt IdA:(\d+) '([^']*)'.*?"
    r"nvlle lxH:(\d+)x(\d+) \[x(\d+)\] X:(\d+)",
    re.IGNORECASE,
)
_T5_REMOVE = re.compile(r"supp\. de T5 la boite Id:(\d+)\s+ref:(\S+)", re.IGNORECASE)
_T5_REMOVE2 = re.compile(r"-suppression de la boite ID:(\d+)", re.IGNORECASE)
_T5_REMOVE3 = re.compile(r"Suppr\. la boite IdA:(\d+)", re.IGNORECASE)
_T5_NO_SPACE = re.compile(r"pas assez de place", re.IGNORECASE)
_T5_VIDAGE = re.compile(r"DEM-VIDAGE|demande de vidage complet|AvVideCompletDeT5", re.IGNORECASE)
_T5_STALE_RELEVANT = re.compile(
    r'Cr\S*ation de la boite|AjoutBtT5|MAJ|supp\.|suppression de la boite|Suppr\.|'
    r'pas assez de place|DEM-VIDAGE|demande de vidage complet|AvVideCompletDeT5|ALPHA:T5-LIST-PACK', re.I)
_T5_STALE_MIN_SECONDS = 120
_T5_STALE_MIN_NO_SPACE = 5
_DIMENSION_CONTEXT_PATTERNS = (
    ('boite trop proche', re.compile(r'A DETRUIRE|trop pr', re.IGNORECASE)),
    ('vidage T5', re.compile(r'T5-DemVidageComplet|Une demande de vidage complet', re.IGNORECASE)),
    ('poubelle pleine longue', re.compile(r'FlagPoubellePleineLong', re.IGNORECASE)),
    ('suppression T5', re.compile(r'T5-DEL-PACK|supp\. de T5|Suppr\. la boite|suppression de la boite', re.IGNORECASE)),
)
_T4_INIT_MIN_REPEAT = 3
_T4_NORMAL_CYCLE_TITLES = (
    'T3 vers T4 demarre',
    'Mesure longueur T4 en cours',
    'C6 declenche longueur',
    'T3 vers T4 termine',
    'Transfert T4 vers T5 demarre',
    'Retour index T4 apres depot',
    'Cycle T4 termine',
    'T3->T4 en cours',
    'T3->T4 idB=',
    'T4 vers T5',
)


def _frame_line_states(frames: list[MachineState]) -> list[tuple[int, str, MachineState]]:
    lines: list[tuple[int, str, MachineState]] = TraceLines()
    seen: set[int] = set()
    for frame in frames:
        for line_num, text, *_ in frame.raw_lines:
            if line_num in seen:
                continue
            seen.add(line_num)
            lines.append((line_num, text, frame))
    return lines


def _event_group_incident(
    severity: str,
    title: str,
    belt: str,
    code: str,
    events: list[MachineEvent],
    summary: str,
    causes: list[str],
    symptom: str = "",
    checks: list[str] | None = None,
    confidence: str = "",
) -> DiagnosticIncident:
    first = events[0]
    last = events[-1]
    return DiagnosticIncident(
        severity=severity,
        title=title,
        belt=belt,
        code=code,
        first_line=first.line_num,
        last_line=last.line_num,
        start_time=first.timestamp,
        end_time=last.timestamp,
        start_time_str=first.timestamp_str,
        end_time_str=last.timestamp_str,
        count=len(events),
        summary=summary,
        symptom=symptom,
        probable_causes=causes,
        checks=list(checks or []),
        confidence=confidence,
        event_lines=[event.line_num for event in events],
    )


def _motor_error_title(belt: str, code: str) -> str:
    desc = et_description(belt, code)
    if desc:
        return f'{belt} eT:{code} - {desc}'
    return f'{belt} eT:{code} - Erreur moteur non documentee'


def _motor_error_causes(belt: str, code: str) -> list[str]:
    if belt == 'T2' and code == '-88':
        return list(knowledge('t2_error_minus_88_c4').get('causes', []))
    if belt == 'T3' and code == '-43':
        return list(knowledge('t3_error_minus_43_c4_stuck').get('causes', []))
    if belt == 'T3' and code == '-48':
        return list(knowledge('t3_error_minus_48_c4_missing').get('causes', []))
    if belt == 'T4' and code == '-18':
        return list(knowledge('t4_error_minus_18').get('causes', []))
    return list(knowledge('motor_error_generic').get('causes', []))


def _motor_error_rule_id(belt: str, code: str) -> str:
    if belt == 'T2' and code == '-88':
        return 't2_error_minus_88_c4'
    if belt == 'T3' and code == '-43':
        return 't3_error_minus_43_c4_stuck'
    if belt == 'T3' and code == '-48':
        return 't3_error_minus_48_c4_missing'
    if belt == 'T4' and code == '-18':
        return 't4_error_minus_18'
    return 'motor_error_generic'


def t2_c4_error_severity(metrics: dict) -> str:
    return 'error' if metrics.get('max_24h_count', 0) >= 10 else 'warning'


def max_transfers_24h(timestamps):
    times = sorted(timestamps)
    left = maximum = 0
    for right, timestamp in enumerate(times):
        while timestamp - times[left] > 86400:
            left += 1
        maximum = max(maximum, right - left + 1)
    return maximum


def _c4_transfer_observations(line_states, grouped):
    runs = []
    explicit = {}
    restarts = []
    active = False
    previous_time = None
    recovery_count = 0
    last_recovery = None
    for line, text, state in line_states:
        if 'version logiciel VBalpha:' in text:
            runs.append(explicit)
            restarts.append(line)
            explicit = {}
            active = False
        if previous_time is not None and not -2 <= state.timestamp - previous_time <= 120:
            active = False
        previous_time = state.timestamp
        key = None
        if 'ERREUR -88' in text and _T2_C4_TRANSFER_ERROR.search(text):
            key = ('T2', '-88')
        elif 'EA->T3' in text:
            error = _CUBESTOP_TEA_ERROR.search(text)
            if error and error[1] == '-43':
                key = ('T3', '-43')
                active = True
            elif active and 'erreur' not in text.lower() and _CUBESTOP_TRANSFER_DONE.search(text):
                recovery_count += 1
                last_recovery = {'line': line, 'time_str': state.timestamp_str}
                active = False
        if key:
            explicit.setdefault(key, []).append(MachineEvent(
                line, state.timestamp, state.timestamp_str, 'error', 'ERREUR',
                f'{key[0]} en erreur eT:{key[1]}', text.strip()))
    runs.append(explicit)

    for key in C4_TRANSFER_ERRORS:
        fallback = [[] for _ in runs]
        for event in grouped.pop(key, []):
            fallback[bisect_right(restarts, event.line_num)].append(event)
        selected = [run.get(key) or events for run, events in zip(runs, fallback)]
        effective = [event for events in selected for event in events]
        if effective:
            grouped[key] = effective
    return recovery_count, last_recovery


def c4_transfer_summary(belt, count, metrics):
    detail = f'{count} tentative(s) de transfert en erreur.'
    if belt == 'T2':
        return f"{detail} Maximum sur 24 h glissantes : {metrics.get('max_24h_count', 0)}."
    recovery = metrics.get('last_recovery')
    if recovery:
        return (f"{detail} Dernière reprise EA→T3 confirmée à {recovery['time_str']} "
                f"(L.{recovery['line']}).")
    return detail


def _build_motor_error_incidents(events: list[MachineEvent], line_states=None) -> list[DiagnosticIncident]:
    grouped: dict[tuple[str, str], list[MachineEvent]] = {}
    for event in events:
        if event.kind != 'ERREUR':
            continue
        match = _MOTOR_ERROR.search(event.title)
        if not match:
            continue
        belt, code = match.groups()
        if code == '-1':
            continue
        grouped.setdefault((belt, code), []).append(event)

    c4_observations = _c4_transfer_observations(line_states, grouped) if line_states else None
    incidents: list[DiagnosticIncident] = []
    for (belt, code), group in grouped.items():
        group.sort(key=lambda event: event.line_num)
        title = _motor_error_title(belt, code)
        summary = (
            f"{len(group)} apparition(s), de L.{group[0].line_num} "
            f"a L.{group[-1].line_num}, entre {group[0].timestamp_str} "
            f"et {group[-1].timestamp_str}."
        )
        rule = knowledge(_motor_error_rule_id(belt, code))
        incident = _event_group_incident(
            'error',
            title,
            belt,
            code,
            group,
            summary,
            _motor_error_causes(belt, code),
            symptom=str(rule.get('symptom', '')),
            checks=list(rule.get('checks', [])),
            confidence=str(rule.get('confidence', '')),
        )
        if belt == 'T2' and code == '-88':
            maximum = max_transfers_24h(event.timestamp for event in group)
            incident.metrics = {'max_24h_count': maximum}
            incident.severity = t2_c4_error_severity(incident.metrics)
            incident.summary = c4_transfer_summary(belt, incident.count, incident.metrics)
        if belt == 'T3' and code == '-43' and c4_observations is not None:
            recovery_count, last_recovery = c4_observations
            incident.metrics = {'confirmed_recovery_count': recovery_count, 'last_recovery': last_recovery}
            incident.summary = c4_transfer_summary(belt, incident.count, incident.metrics)
        incidents.append(incident)
    return incidents


def _build_t4_diff_incidents(events: list[MachineEvent]) -> list[DiagnosticIncident]:
    group: list[MachineEvent] = []
    max_diff = 0
    for event in events:
        if event.kind != 'T4':
            continue
        match = _T4_DIFF.search(event.title)
        if not match:
            continue
        diff = int(match.group(1))
        if abs(diff) <= 10:
            continue
        max_diff = max(max_diff, abs(diff))
        group.append(event)

    if not group:
        return []

    incident = _event_group_incident(
        'warning',
        f'T4 - Ecart firmware T4C/T4T > 10mm (max {max_diff}mm)',
        'T4',
        'diffT4',
        sorted(group, key=lambda event: event.line_num),
        "Le firmware signale un ecart diffT4 entre T4C et T4T ; ce bilan est distinct des ecarts mesure/BdD.",
        [
            "Boite mal tassee ou glissement pendant la mesure longueur.",
            "C6 declenche trop tot/trop tard.",
            "Mesures T4C/T4T incoherentes.",
        ],
        symptom="Les mesures firmware T4C et T4T different de plus de 10 mm.",
        checks=[
            "Comparer T4C et T4T dans les lignes sources ; verifier separement la longueur mesuree face a la BdD.",
            "Verifier le declenchement de C6 pendant la mesure.",
        ],
        confidence='possible',
    )
    incident.metrics = {'t4_diff_metrics_version': 1, 'max_abs_diff_mm': max_diff}
    incident.examples = [{'line': event.line_num, 'time_str': event.timestamp_str,
                          'box': '', 'barcode': '',
                          'detail': f'{event.title} · {event.detail}'} for event in group[-10:]]
    return [incident]


def _build_missing_c6_incidents(events: list[MachineEvent]) -> list[DiagnosticIncident]:
    incidents: list[DiagnosticIncident] = []
    t4_events = [event for event in events if event.kind == 'T4']
    open_measure: MachineEvent | None = None
    saw_c6 = False

    for event in t4_events:
        if event.title.startswith('Mesure longueur T4 en cours'):
            if open_measure is not None and not saw_c6:
                incidents.append(_missing_c6_incident(open_measure, event))
            open_measure = event
            saw_c6 = False
            continue
        if open_measure is None:
            continue
        if event.title.startswith('C6 declenche longueur') or ('C6:1' in event.detail and 'Lg:' in event.detail):
            saw_c6 = True
        if event.title.startswith('T3 vers T4 termine') or event.title.startswith('Transfert T4 vers T5'):
            if not saw_c6:
                incidents.append(_missing_c6_incident(open_measure, event))
            open_measure = None
            saw_c6 = False

    if open_measure is not None and not saw_c6:
        incidents.append(_missing_c6_incident(open_measure, open_measure))
    return incidents


def _missing_c6_incident(start: MachineEvent, end: MachineEvent) -> DiagnosticIncident:
    return DiagnosticIncident(
        severity='warning',
        title='T4 - C6 non declenche pendant la mesure longueur',
        belt='T4',
        code='C6',
        first_line=start.line_num,
        last_line=end.line_num,
        start_time=start.timestamp,
        end_time=end.timestamp,
        start_time_str=start.timestamp_str,
        end_time_str=end.timestamp_str,
        count=1,
        summary="Une mesure longueur T4 commence sans evenement C6 associe avant la fin du cycle.",
        symptom="Une mesure T4 se lance mais aucun declenchement C6 n'est observe avant la fin du cycle.",
        probable_causes=[
            "Boite n'atteint pas le capteur C6.",
            "Capteur C6 absent, deregle ou cable.",
            "Mouvement T4 interrompu avant detection.",
        ],
        checks=[
            "Verifier le capteur C6 et son positionnement.",
            "Verifier si la boite atteint bien la zone C6.",
        ],
        confidence='probable',
        event_lines=[start.line_num, end.line_num],
    )


def _build_missing_t5_creation_incidents(events: list[MachineEvent]) -> list[DiagnosticIncident]:
    incidents: list[DiagnosticIncident] = []
    creation_lines = sorted(
        event.line_num for event in events
        if event.kind == 'BOITE' and event.title.startswith('T4->T5')
    )
    for event in events:
        if event.kind != 'TRANSFERT' or not event.title.startswith('T4 vers T5'):
            continue
        position = bisect_left(creation_lines, event.line_num)
        has_creation = position < len(creation_lines) and creation_lines[position] <= event.line_num + 20
        if has_creation:
            continue
        incidents.append(DiagnosticIncident(
            severity='warning',
            title='T5 - Boite rendue sans creation BdD proche',
            belt='T5',
            code='CREATE',
            first_line=event.line_num,
            last_line=event.line_num,
            start_time=event.timestamp,
            end_time=event.timestamp,
            start_time_str=event.timestamp_str,
            end_time_str=event.timestamp_str,
            count=1,
            summary="Une boite arrive physiquement sur T5, mais aucune creation BdD n'est detectee dans les 20 lignes suivantes.",
            symptom="Une boite est rendue sur T5 sans creation BdD detectee juste apres.",
            probable_causes=[
                "Creation BdD absente, retardee ou format de trace non reconnu.",
                "Probleme dans la transition T4->T5 ou l'ajout de boite T5.",
            ],
            checks=[
                "Verifier les lignes proches de l'arrivee physique sur T5.",
                "Verifier la creation/ajout de boite cote BdD.",
            ],
            confidence='possible',
            event_lines=[event.line_num],
        ))
    return incidents


class _IncidentPosition(NamedTuple):
    line_num: int
    timestamp: float
    timestamp_str: str


class StateIncidentCollector:
    """Suit les attentes et blocages pendant le parcours commun des frames."""

    def __init__(self):
        self._waits = {belt: [None, None, '', []] for belt in ('T4', 'T5')}
        self._blocked = [None, None]
        self._blocks = []

    def consume(self, frame):
        for belt, current, sensor in (('T4', frame.state_tT3_T4, frame.C6),
                                      ('T5', frame.state_T5, frame.C9)):
            item = self._waits[belt]
            suspicious = current.startswith('WAIT-') and current != 'WAIT-COND' and sensor == 0
            if item[0] is not None and (not suspicious or current != item[2]):
                self._close_wait(belt)
            if suspicious:
                position = _IncidentPosition(frame.line_num, frame.timestamp, frame.timestamp_str)
                if item[0] is None:
                    item[0], item[2] = position, current
                item[1] = position
        if (frame.state_T2 in ('WAIT-COND-TRSF', 'WAIT-FIN-TRSF')
                and frame.C2 == 1 and frame.C3 == 1 and frame.C4 == 0):
            position = _IncidentPosition(frame.line_num, frame.timestamp, frame.timestamp_str)
            self._blocked[0] = self._blocked[0] or position
            self._blocked[1] = position
        elif self._blocked[0] is not None:
            self._close_block()

    def _close_wait(self, belt):
        first, last, name, incidents = self._waits[belt]
        if first is not None and last.timestamp - first.timestamp >= 120.0:
            incidents.append(_wait_incident(belt, name, first, last))
        self._waits[belt][:3] = [None, None, '']

    def _close_block(self):
        first, last = self._blocked
        if first is not None and last.timestamp - first.timestamp >= 8.0:
            self._blocks.append(_t2_blocked_before_ea_incident(first, last, knowledge('t2_block_before_ea')))
        self._blocked[:] = [None, None]

    def finish(self):
        for belt in self._waits:
            self._close_wait(belt)
        self._close_block()
        return self._waits['T4'][3] + self._waits['T5'][3] + self._blocks


def _build_wait_incidents(frames: list[MachineState]) -> list[DiagnosticIncident]:
    incidents: list[DiagnosticIncident] = []
    checks = [
        ('T4', lambda st: st.state_tT3_T4, lambda st: st.C6),
        ('T5', lambda st: st.state_T5, lambda st: st.C9),
    ]
    threshold = 120.0

    for belt, state_getter, sensor_getter in checks:
        start: MachineState | None = None
        last: MachineState | None = None
        state_name = ''
        for frame in frames:
            current = state_getter(frame)
            is_suspicious = current.startswith('WAIT-') and current != 'WAIT-COND' and sensor_getter(frame) == 0
            if not is_suspicious:
                if start and last and last.timestamp - start.timestamp >= threshold:
                    incidents.append(_wait_incident(belt, state_name, start, last))
                start = None
                last = None
                state_name = ''
                continue
            if start is None or current != state_name:
                if start and last and last.timestamp - start.timestamp >= threshold:
                    incidents.append(_wait_incident(belt, state_name, start, last))
                start = frame
                state_name = current
            last = frame

        if start and last and last.timestamp - start.timestamp >= threshold:
            incidents.append(_wait_incident(belt, state_name, start, last))
    return incidents


def _wait_incident(belt: str, state_name: str, start: MachineState, end: MachineState) -> DiagnosticIncident:
    return DiagnosticIncident(
        severity='warning',
        title=f'{belt} - Attente longue {state_name}',
        belt=belt,
        code=state_name,
        first_line=start.line_num,
        last_line=end.line_num,
        start_time=start.timestamp,
        end_time=end.timestamp,
        start_time_str=start.timestamp_str,
        end_time_str=end.timestamp_str,
        count=1,
        summary=f"Etat {state_name} maintenu pendant environ {int(end.timestamp - start.timestamp)}s.",
        symptom=f"L'etat {state_name} reste actif anormalement longtemps sur {belt}.",
        probable_causes=[
            "Capteur attendu absent ou non stable.",
            "Mouvement non termine ou commande non acquittee.",
            "Verifier les lignes de trace autour du debut de l'attente.",
        ],
        checks=[
            "Ouvrir les lignes au debut de l'attente longue.",
            "Verifier le capteur associe et la commande attendue.",
        ],
        confidence='possible',
        event_lines=[start.line_num, end.line_num],
    )


def _t2_blocked_before_ea_incident(start, last, rule):
    return DiagnosticIncident(
        severity='warning',
        title='T2 -> EA - Boite probablement bloquee avant C4',
        belt='T2',
        code='T2-EA',
        first_line=start.line_num,
        last_line=last.line_num,
        start_time=start.timestamp,
        end_time=last.timestamp,
        start_time_str=start.timestamp_str,
        end_time_str=last.timestamp_str,
        count=1,
        summary=(
            "C2 et C3 restent actifs pendant une demande de transfert vers EA "
            f"sans allumage de C4 pendant environ {int(last.timestamp - start.timestamp)}s."
        ),
        symptom=str(rule.get('symptom', '')),
        probable_causes=list(rule.get('causes', [])),
        checks=list(rule.get('checks', [])),
        confidence=str(rule.get('confidence', '')),
        event_lines=[start.line_num, last.line_num],
    )


def _build_t2_blocked_before_ea_incidents(frames: list[MachineState]) -> list[DiagnosticIncident]:
    incidents: list[DiagnosticIncident] = []
    rule = knowledge('t2_block_before_ea')
    start: MachineState | None = None
    last: MachineState | None = None
    threshold = 8.0

    for frame in frames:
        suspicious = (
            frame.state_T2 in ('WAIT-COND-TRSF', 'WAIT-FIN-TRSF')
            and frame.C2 == 1
            and frame.C3 == 1
            and frame.C4 == 0
        )
        if suspicious:
            if start is None:
                start = frame
            last = frame
            continue
        if start and last and last.timestamp - start.timestamp >= threshold:
            incidents.append(_t2_blocked_before_ea_incident(start, last, rule))
        start = None
        last = None

    if start and last and last.timestamp - start.timestamp >= threshold:
        incidents.append(_t2_blocked_before_ea_incident(start, last, rule))
    return incidents


def _build_cubestop_c4_blocked_incidents(
    line_states: list[tuple[int, str, MachineState]],
) -> list[DiagnosticIncident]:
    has_cubestop = False
    for _, text, _ in line_states:
        if text.isascii() and 'cubestop' not in text.lower():
            continue
        info = _CUBESTOP_INFO.search(text)
        if info and info.group(1).upper() == 'Y':
            has_cubestop = True
            break
        if _CUBESTOP_MOVE.search(text):
            has_cubestop = True
            break
    if not has_cubestop:
        return []

    @lru_cache(maxsize=2048)
    def facts(text):
        lower = text.lower()
        unicode_case = not text.isascii()
        move = _CUBESTOP_MOVE.search(text) if unicode_case or 'cubestop' in lower else None
        stuck = ((_TRACE_C4_STUCK_AFTER_EJECTS.search(text) or _TRACE_017.search(text))
                 if unicode_case or '017-avt:' in lower or ('coinc' in lower and 'c4' in lower) else None)
        tea = _CUBESTOP_TEA.search(text) if unicode_case or 'tea-t3:' in lower else None
        error = _CUBESTOP_TEA_ERROR.search(text) if unicode_case or ('tea-t3:' in lower and 'erreur transfert' in lower) else None
        done = _CUBESTOP_TRANSFER_DONE.search(text) if unicode_case or 'ea->t3' in lower else None
        sample = (tea[1], int(tea[2]), int(tea[3]), int(tea[5]), int(tea[6])) if tea else None
        return move, bool(stuck), error, sample, bool(done)

    attempts: list[dict[str, object]] = []
    last_haut: tuple[int, float, str, str] | None = None
    active: dict[str, object] | None = None

    def start_attempt(line_num: int, state: MachineState) -> dict[str, object]:
        haut_line, haut_ts, haut_ts_str, haut_reason = last_haut or (
            line_num,
            state.timestamp,
            state.timestamp_str,
            '',
        )
        return {
            'first_line': haut_line,
            'last_line': line_num,
            'start_time': haut_ts,
            'end_time': state.timestamp,
            'start_time_str': haut_ts_str,
            'end_time_str': state.timestamp_str,
            'reason': haut_reason,
            'lines': [haut_line, line_num] if haut_line != line_num else [line_num],
            'samples': 0,
            'near_end': False,
            'error_code': '',
            'explicit': False,
        }

    def remember_line(attempt: dict[str, object], line_num: int, state: MachineState) -> None:
        attempt['last_line'] = line_num
        attempt['end_time'] = state.timestamp
        attempt['end_time_str'] = state.timestamp_str
        lines = attempt.setdefault('lines', [])
        if isinstance(lines, list) and line_num not in lines and len(lines) < 16:
            lines.append(line_num)

    def close_attempt(force_issue: bool = False, success: bool = False) -> None:
        nonlocal active
        if not active:
            return
        issue = (
            force_issue
            or bool(active.get('explicit'))
            or bool(active.get('error_code'))
            or bool(active.get('near_end'))
        )
        if success or not issue or int(active.get('samples', 0)) < 2:
            active = None
            return
        attempts.append(active)
        active = None

    for line_num, text, state in line_states:
        move, explicit_stuck, error, sample, done = facts(text)
        if move:
            position = move.group(1).upper()
            reason = (move.group(2) or '').strip()
            if position == 'HAUT':
                close_attempt(force_issue=True)
                last_haut = (line_num, state.timestamp, state.timestamp_str, reason)
            elif active:
                close_attempt(force_issue=bool(active.get('near_end') or active.get('error_code')))

        if explicit_stuck:
            if active is None:
                active = start_attempt(line_num, state)
            active['explicit'] = True
            active['error_code'] = active.get('error_code') or '-43'
            remember_line(active, line_num, state)
            close_attempt(force_issue=True)
            continue

        if error and active is not None:
            active['error_code'] = error.group(1)
            remember_line(active, line_num, state)

        if sample:
            task, c4, c5, e_t3, p_t3 = sample
            if (
                task == 'DEM-TRSF'
                and c4 == 1
                and c5 == 0
                and last_haut is not None
                and state.timestamp - last_haut[1] <= 90
            ):
                active = start_attempt(line_num, state)

            if active is not None:
                remember_line(active, line_num, state)
                if c4 == 0 or c5 == 1 or done:
                    close_attempt(success=True)
                    continue
                if c4 == 1 and c5 == 0 and task in {'DEM-TRSF', 'WAIT-FIN-TRSF', 'ERREUR'}:
                    active['samples'] = int(active.get('samples', 0)) + 1
                    if p_t3 <= -430:
                        active['near_end'] = True
                    if e_t3 < 0 or task == 'ERREUR':
                        active['error_code'] = str(e_t3)

        elif active is not None and done:
            close_attempt(success=True)

    close_attempt(force_issue=True)
    if not attempts:
        return []

    attempts.sort(key=lambda item: int(item['first_line']))
    first = attempts[0]
    last = attempts[-1]
    explicit = any(bool(item.get('explicit')) for item in attempts)
    severity = 'error' if explicit or len(attempts) >= 2 else 'warning'
    examples = []
    event_lines: list[int] = []
    for item in attempts:
        error_code = f" eT3:{item['error_code']}" if item.get('error_code') else ""
        examples.append(
            f"L.{item['first_line']}->{item['last_line']} "
            f"C4 reste actif pendant transfert EA->T3{error_code}"
        )
        del examples[:-4]
        key_lines = [int(item['first_line']), int(item['last_line'])]
        key_lines.extend(line for line in item.get('lines', []) if isinstance(line, int))
        for line in key_lines:
            if isinstance(line, int) and line not in event_lines:
                event_lines.append(line)

    rule = knowledge('cubestop_c4_blocked')
    return [DiagnosticIncident(
        severity=severity,
        title='CubeStop / C4 - Passage vers T3 bloque',
        belt='EA',
        code='CUBESTOP_C4_BLOCKED',
        first_line=int(first['first_line']),
        last_line=int(last['last_line']),
        start_time=float(first['start_time']),
        end_time=float(last['end_time']),
        start_time_str=str(first['start_time_str']),
        end_time_str=str(last['end_time_str']),
        count=len(attempts),
        summary=(
            f"{len(attempts)} tentative(s) suspecte(s): le CubeStop est commande en haut, "
            "le transfert EA->T3 est demande, mais C4 reste actif et C5 ne voit pas la boite. "
            f"Derniers exemples: {'; '.join(reversed(examples))}."
        ),
        symptom=str(rule.get('symptom', '')),
        probable_causes=list(rule.get('causes', [])),
        checks=list(rule.get('checks', [])),
        confidence=str(rule.get('confidence', '')),
        event_lines=event_lines,
    )]


def _is_t4_normal_cycle_event(event: MachineEvent) -> bool:
    if event.kind not in {'T4', 'TRANSFERT'}:
        return False
    return any(event.title.startswith(title) for title in _T4_NORMAL_CYCLE_TITLES)


def _c6_stats_for_lines(
    line_states: list[tuple[int, str, MachineState]],
    first_line: int,
    last_line: int,
) -> tuple[int, int]:
    samples = [
        state.C6
        for line_num, _, state in line_states
        if first_line <= line_num <= last_line
    ]
    if not samples:
        return 0, 0
    active_count = sum(1 for value in samples if value == 1)
    return active_count, len(samples)


def _t4_repeated_init_incident(
    sequence: list[tuple[int, MachineState]],
    line_states: list[tuple[int, str, MachineState]],
    events: list[MachineEvent],
    line_numbers=None,
    event_numbers=None,
) -> DiagnosticIncident:
    first_line, first_state = sequence[0]
    last_line, last_state = sequence[-1]
    if line_numbers is not None:
        left, right = bisect_left(line_numbers, first_line), bisect_right(line_numbers, last_line)
        line_states = line_states[left:right]
    if event_numbers is not None:
        events = events[bisect_left(event_numbers, first_line):bisect_right(event_numbers, last_line)]
    active_count, sample_count = _c6_stats_for_lines(line_states, first_line, last_line)
    c6_stuck_active = sample_count > 0 and active_count == sample_count
    rule_id = 't4_init_repeated_c6_active' if c6_stuck_active else 't4_init_repeated_index_missing'
    rule = knowledge(rule_id)
    minus_18 = [
        event for event in events
        if first_line <= event.line_num <= last_line
        and event.kind == 'ERREUR'
        and event.title.startswith('T4 en erreur eT:-18')
    ]
    summary = (
        f"{len(sequence)} demande(s) d'initialisation T4 d'affilee, "
        f"de L.{first_line} a L.{last_line}."
    )
    if sample_count:
        summary += f" C6 actif sur {active_count}/{sample_count} etat(s) observes."
    if minus_18:
        summary += f" Erreur eT:-18 observee {len(minus_18)} fois dans la sequence."

    return DiagnosticIncident(
        severity='error',
        title=(
            'T4 - Initialisations repetees avec C6 toujours actif'
            if c6_stuck_active
            else 'T4 - Initialisations repetees, index C6 non retrouve'
        ),
        belt='T4',
        code='INIT-C6' if c6_stuck_active else 'INIT-INDEX',
        first_line=first_line,
        last_line=last_line,
        start_time=first_state.timestamp,
        end_time=last_state.timestamp,
        start_time_str=first_state.timestamp_str,
        end_time_str=last_state.timestamp_str,
        count=len(sequence),
        summary=summary,
        symptom=str(rule.get('symptom', '')),
        probable_causes=list(rule.get('causes', [])),
        checks=list(rule.get('checks', [])),
        confidence=str(rule.get('confidence', '')),
        event_lines=[line_num for line_num, _ in sequence],
    )


def _build_t4_init_loop_incidents(
    line_states: list[tuple[int, str, MachineState]],
    events: list[MachineEvent],
) -> list[DiagnosticIncident]:
    incidents: list[DiagnosticIncident] = []
    markers: list[tuple[int, str, MachineState | MachineEvent]] = []
    for line_num, text, state in line_states:
        if ('initmachine:' in text.lower() or not text.isascii()) and _TRACE_T4_INIT_REQUEST.search(text):
            markers.append((line_num, 'init', state))
    if len(markers) < _T4_INIT_MIN_REPEAT:
        return incidents
    line_numbers = [row[0] for row in line_states]
    events = sorted(events, key=lambda event: event.line_num)
    event_numbers = [event.line_num for event in events]
    for event in events:
        if _is_t4_normal_cycle_event(event):
            markers.append((event.line_num, 'reset', event))

    sequence: list[tuple[int, MachineState]] = []
    for line_num, marker, payload in sorted(markers, key=lambda item: (item[0], 0 if item[1] == 'reset' else 1)):
        if marker == 'reset':
            if len(sequence) >= _T4_INIT_MIN_REPEAT:
                incidents.append(_t4_repeated_init_incident(sequence, line_states, events, line_numbers, event_numbers))
            sequence = []
            continue
        if isinstance(payload, (MachineState, DiagnosticState)):
            sequence.append((line_num, payload))

    if len(sequence) >= _T4_INIT_MIN_REPEAT:
        incidents.append(_t4_repeated_init_incident(sequence, line_states, events, line_numbers, event_numbers))
    return incidents


def _build_text_pattern_incidents(
    line_states: list[tuple[int, str, MachineState]],
    trace_origin=None, trace_bounds=None, trace_metadata_output=None,
    robot_box_analysis=None,
) -> list[DiagnosticIncident]:
    incidents: list[DiagnosticIncident] = _build_robot_drain_incidents(
        line_states, trace_origin, trace_bounds, trace_metadata_output, robot_box_analysis)
    patterns = [
        (
            'C4 - Boite coincee apres ejects',
            'EA',
            '017-Avt',
            _TRACE_017,
            'code_017_c4_eject',
            'warning',
            "La trace signale une boite coincee sur C4 apres plusieurs ejects.",
            1,
        ),
        (
            'T5 - Vidage suite blocage poubelle',
            'T5',
            '118-Vide T5',
            _TRACE_118,
            'code_118_t5_bin_block',
            'warning',
            "Le T5 est vide suite a un blocage poubelle.",
            1,
        ),
    ]

    for title, belt, code, pattern, rule_id, severity, summary, minimum_count in patterns:
        anchor = code.split('-')[0]
        matched = [
            (line_num, state.timestamp, state.timestamp_str)
            for line_num, text, state in line_states
            if anchor in text and pattern.search(text)
        ]
        if len(matched) < minimum_count:
            continue
        rule = knowledge(rule_id)
        first_line, first_ts, first_ts_str = matched[0]
        last_line, last_ts, last_ts_str = matched[-1]
        incidents.append(DiagnosticIncident(
            severity=severity,
            title=title,
            belt=belt,
            code=code,
            first_line=first_line,
            last_line=last_line,
            start_time=first_ts,
            end_time=last_ts,
            start_time_str=first_ts_str,
            end_time_str=last_ts_str,
            count=len(matched),
            summary=summary,
            symptom=str(rule.get('symptom', '')),
            probable_causes=list(rule.get('causes', [])),
            checks=list(rule.get('checks', [])),
            confidence=str(rule.get('confidence', '')),
            event_lines=[line_num for line_num, _, _ in matched],
        ))
    from Models.alpha_messages import build_message_incidents
    return incidents + build_message_incidents(line_states, trace_origin)


def _build_robot_drain_incidents(line_states, trace_origin=None, trace_bounds=None, trace_metadata_output=None,
                                robot_box_analysis=None):
    matched = []
    dated = []
    seen = set()
    calendar = TraceCalendar(trace_origin) if trace_origin is not None else None
    bounds = trace_bounds or ((line_states[0][2].timestamp, line_states[-1][2].timestamp) if line_states else (0, 0))
    # Reutiliser la chronologie seulement si ses bornes sont celles du segment.
    axis = (observation_clock(line_states, trace_origin) if calendar and isinstance(line_states, TraceLines)
            and line_states and bounds == (line_states[0][2].timestamp, line_states[-1][2].timestamp) else None)
    trace_start = (trace_origin + timedelta(seconds=axis.times[0]) if axis is not None else
                   calendar.at(bounds[0]) if calendar else None)
    for index, (line, text, state) in enumerate(line_states):
        if calendar and axis is None:
            calendar.observe(state.timestamp)
        if line in seen or (text.isascii() and 'omega:t5-demvidagecomplet' not in text.lower()):
            continue
        if not _TRACE_T5_DEM_VIDAGE.search(text):
            continue
        seen.add(line)
        if calendar:
            date = trace_origin + timedelta(seconds=axis.times[index]) if axis is not None else calendar.at(state.timestamp)
            dated.append((line, date))
            matched.append((line, (date - trace_origin).total_seconds(), date.strftime('%d/%m/%Y à %H:%M:%S')))
        else:
            matched.append((line, state.timestamp, state.timestamp_str))
    trace_end = (trace_origin + timedelta(seconds=axis.times[-1]) if axis is not None else
                 calendar.at(bounds[1]) if calendar else None)
    if trace_metadata_output is not None:
        trace_metadata_output.update(trace_period(trace_start, trace_end) if calendar else {'available': False})
    if not matched:
        return []
    metrics = drain_metrics(matched)
    if calendar:
        date_drain_metrics(metrics, dated, trace_start, trace_end)
    from Models.robot_drain import analyze_robot_boxes, attach_robot_box_metrics
    attach_robot_box_metrics(metrics, robot_box_analysis if robot_box_analysis is not None else
                             analyze_robot_boxes(line_states, trace_origin))
    rule = knowledge('t5_dem_vidage_complet')
    first, last = matched[0], matched[-1]
    return [DiagnosticIncident(
        severity='error' if metrics['critical'] else 'info',
        title='T5 - Vidage complet demande par le robot', belt='T5', code='DemVidageComplet',
        first_line=first[0], last_line=last[0], start_time=first[1], end_time=last[1],
        start_time_str=first[2], end_time_str=last[2], count=len(matched),
        summary=drain_metric_text(metrics),
        symptom=str(rule['symptom']), probable_causes=list(rule['causes']),
        checks=list(rule['checks']), confidence=str(rule['confidence']),
        event_lines=[item[0] for item in matched], metrics=metrics)]


def _duration_text(seconds: float) -> str:
    duration = max(0, int(seconds))
    minutes, seconds = divmod(duration, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}h{minutes:02d}m{seconds:02d}s"
    if minutes:
        return f"{minutes}m{seconds:02d}s"
    return f"{seconds}s"


def _build_signal_incidents(line_states, sensor):
    analysis = (analyze_c2 if sensor == 'C2' else analyze_c3)(line_states)
    if not analysis:
        return []
    metrics, examples = analysis
    episodes = metrics['episodes']
    first, last = episodes[0], episodes[-1]
    rule = knowledge(f'{sensor.lower()}_signal_anomaly')
    return [DiagnosticIncident(
        severity='error' if metrics['drain_relaunches'] else 'warning',
        title=f'Capteur {sensor} — signal anormal', belt='T2', code=f'{sensor}_SIGNAL_ANOMALY',
        first_line=first['first_line'], last_line=last['last_line'],
        start_time=first['start_time'], end_time=last['end_time'],
        start_time_str=first['start_time_str'], end_time_str=last['end_time_str'],
        count=len(episodes), summary=signal_metric_text(metrics, sensor),
        symptom=rule['symptom'], probable_causes=list(rule['causes']),
        checks=list(rule['checks']), confidence=rule['confidence'],
        event_lines=[example['line'] for example in examples], examples=examples, metrics=metrics)]


def _build_c5_incidents(line_states, trace_origin=None):
    analysis = analyze_c5(line_states, trace_origin)
    if not analysis:
        return []
    metrics, examples = analysis
    first = min(metrics['episodes'], key=lambda item: item['first_line'])
    last = max(metrics['episodes'], key=lambda item: item['last_line'])
    rule = knowledge('c5_signal_anomaly')
    return [DiagnosticIncident(
        severity='error' if c5_is_critical(metrics) else 'warning',
        title='Capteur C5 / transfert T3→T4', belt='T3', code='C5_SIGNAL_ANOMALY',
        first_line=first['first_line'], last_line=last['last_line'],
        start_time=first['start_time'], end_time=last['end_time'],
        start_time_str=first['start_time_str'], end_time_str=last['end_time_str'],
        count=metrics['episode_count'], summary=c5_metric_text(metrics),
        symptom=rule['symptom'], probable_causes=list(rule['causes']), checks=list(rule['checks']),
        confidence=rule['confidence'], event_lines=[row['line'] for row in examples],
        examples=examples, metrics=metrics)]


def _observation_incident(code, title, belt, severity, count, metrics, rule_id):
    episodes=metrics['episodes']
    if not episodes:return []
    episodes.sort(key=lambda row:row['first_line'])
    first,last=episodes[0],max(episodes,key=lambda row:row['last_line'])
    rule=knowledge(rule_id)
    examples=[]
    for number,episode in enumerate(episodes,1):
        examples.append({'line':episode['first_line'],'time_str':episode['start_time_str'],
            'display_time_str':episode['start_time_str'],'box':episode.get('box',''),
            'barcode':episode.get('barcode',''),'detail':episode['detail'],
            'sources':dict(list(episode['sources'].items())[:10]),'episode':number})
    return [DiagnosticIncident(severity,title,belt,code,first_line=first['first_line'],last_line=last['last_line'],
        start_time=first['start_time'],end_time=last['end_time'],start_time_str=first['start_time_str'],
        end_time_str=last['end_time_str'],count=count,summary=observation_metric_text(code,metrics),
        symptom=rule['symptom'],probable_causes=list(rule['causes']),checks=list(rule['checks']),
        confidence=rule['confidence'],event_lines=[row['line'] for row in examples],examples=examples,metrics=metrics)]


def _build_communication_and_mode_incidents(line_states, origin=None):
    episodes=[row for row in analyze_motor_communication(line_states,origin) if row['severity']=='error']
    critical=sum(row['severity']=='error' for row in episodes)
    metrics=motor_metrics(episodes)
    incidents=_observation_incident('MOTOR_COMM','Communication moteurs perturbée','MOTOR',
        'error' if critical else 'info',critical or len(episodes),metrics,'motor_comm')
    periods=analyze_code_modes(line_states,origin)
    metrics={'observation_metrics_version':1,'episode_count':len(periods),'episodes':periods,
             'request_count':sum(row['request_count'] for row in periods)}
    incidents.extend(_observation_incident('CAMERA_CODE_MODE','Lecture de codes-barres autorisée','IDENTIF',
        'warning',len(periods),metrics,'camera_code_mode'))
    metrics = analyze_turntable(line_states, origin)
    return incidents + _observation_incident('TURNTABLE_COMMAND', 'Plateau tournant', 'ROBOT',
        'warning' if metrics['refused_count'] else 'info', metrics['episode_count'], metrics, 'turntable_command')


def _build_dp_incidents(stats,line_states,origin=None):
    candidates=[cycle for cycle in stats['cycles'] if cycle.dp_final or cycle.dp_recoveries]
    signals=stats.get('dp_unattributed',[])
    wanted={row['line'] for cycle in candidates for row in cycle.dp_final+cycle.dp_recoveries+cycle.dp_attempts+cycle.raw_codes}
    wanted.update(cycle.first_line for cycle in candidates)
    wanted.update(row['line'] for row in signals)
    dated={obs['line']:obs for _,obs in observations(line_states,origin,wanted=wanted)}
    episodes=[]
    confirmed=recovered=0
    for cycle in candidates:
        final=bool(cycle.dp_final)
        confirmed+=final
        recovered+=not final
        proofs=cycle.dp_final or cycle.dp_recoveries
        first=dated.get(cycle.first_line) or dated[proofs[0]['line']]
        last=dated[max(row['line'] for row in proofs)]
        sources={'début du cycle':first['line']}
        for row in cycle.dp_attempts[:1]:sources['demande de relecture DP']=row['line']
        for index,row in enumerate(proofs[:3],1):sources[f'constat final {index}' if final else f'DP retrouvée {index}']=row['line']
        barcode=proofs[-1]['barcode']
        raw=next((row for row in cycle.raw_codes if row['code']==barcode),None)
        if raw:sources['code brut limité au CIP']=raw['line']
        detail=('Péremption absente confirmée après identification. ' if final else 'Péremption retrouvée par relecture, sans rejet final observé. ')
        if raw:detail+='Code brut limité au CIP observé ; présence physique du DataMatrix à vérifier. '
        detail+='Les valeurs génériques/BdD ne constituent pas une confirmation caméra.'
        episodes.append(dict(first_line=first['line'],last_line=last['line'],start_time=first['time'],end_time=last['time'],
            start_time_str=first['time_str'],end_time_str=last['time_str'],duration_seconds=max(0,last['time']-first['time']),
            confirmed=final,barcode=barcode,box=f'IdB:{cycle.id_b or "?"} · IdA:{cycle.id_alpha or "?"}',
            sources=sources,detail=detail))
    for row in signals:
        obs=dated[row['line']]
        episodes.append(dict(first_line=obs['line'],last_line=obs['line'],start_time=obs['time'],end_time=obs['time'],
            start_time_str=obs['time_str'],end_time_str=obs['time_str'],duration_seconds=0,
            barcode=row['barcode'],sources={'signalement non attribuable':obs['line']},
            detail='Signalement DP sans attribution fiable à un cycle ; non compté comme boîte supplémentaire.'))
    metrics={'observation_metrics_version':1,'confirmed_count':confirmed,'recovered_count':recovered,
        'unattributed_signal_count':len(signals),'episode_count':len(episodes),'episodes':episodes}
    return _observation_incident('DP_MISSING','Péremption absente après identification','REFERENCES',
        'warning' if confirmed else 'info',confirmed or recovered,metrics,'dp_missing')


def alpha_reset_severity(count: int, metrics: dict) -> str:
    if not count:
        return 'info'
    return 'error' if metrics.get('max_daily_count', 0) >= 3 else 'warning'


def _build_alpha_card_reset_incident(
    line_states: list[tuple[int, str, MachineState]],
) -> list[DiagnosticIncident]:
    readings: list[tuple[int, int, MachineState]] = []

    @lru_cache(maxsize=2048)
    def uptime(text):
        match = (_ALPHA_RESET_UPTIME.search(text)
                 if 'reset carte alpha' in text.lower() or not text.isascii() else None)
        return int(match[1]) if match is not None else None

    for line_num, text, state in line_states:
        value = uptime(text)
        if value is not None:
            readings.append((line_num, value, state))
    if not readings:
        return []

    resets: list[tuple[tuple[int, int, MachineState], tuple[int, int, MachineState], int]] = []
    for index in range(1, len(readings)):
        previous = readings[index - 1]
        current = readings[index]
        drop = previous[1] - current[1]
        if current[1] <= _ALPHA_RESET_MAX_RESTART_MINUTES and drop >= _ALPHA_RESET_MIN_DROP_MINUTES:
            resets.append((previous, current, index))

    trace_duration = _duration_text(line_states[-1][2].timestamp - line_states[0][2].timestamp)
    rule = knowledge('alpha_card_reset')
    if not resets:
        first_line, first_uptime, first_state = readings[0]
        last_line, last_uptime, last_state = readings[-1]
        summary = (
            f"0 reset carte Alpha detecte sur {trace_duration} de trace. "
            f"Compteur observe de {first_uptime} a {last_uptime} mn "
            f"({len(readings)} releve(s))."
        )
        return [DiagnosticIncident(
            severity='info',
            title='Carte Alpha - Aucun reset detecte',
            belt='ALPHA',
            code='ALPHA_CARD_RESET',
            first_line=first_line,
            last_line=last_line,
            start_time=first_state.timestamp,
            end_time=last_state.timestamp,
            start_time_str=first_state.timestamp_str,
            end_time_str=last_state.timestamp_str,
            count=0,
            summary=summary,
            symptom="Le compteur d'uptime de la carte Alpha ne redescend pas dans la trace.",
            probable_causes=[],
            checks=["Aucune action requise sur la base de ce compteur."],
            confidence='forte',
            event_lines=[first_line, last_line] if first_line != last_line else [first_line],
            metrics={'trace_duration': trace_duration},
        )]

    reset_lines = {current[0] for _, current, _ in resets}
    reading_days: dict[int, int] = {}
    elapsed = 0.0
    previous = previous_state = seconds = None
    for line_num, text, state in line_states:
        if state is not previous_state:
            previous_state = state
            seconds = clock_seconds(state.timestamp_str)
            if seconds is not None:
                if previous is None:
                    elapsed = seconds
                else:
                    delta = state.timestamp - previous[0]
                    # Le compteur du firmware revient à 1 au changement de mois.
                    elapsed += delta if delta > -86400 else (seconds - previous[1]) % 86400
                previous = (state.timestamp, seconds)
        if seconds is not None and line_num in reset_lines and uptime(text) is not None:
            reading_days[line_num] = int(elapsed // 86400)

    event_lines: list[int] = []
    evidence: list[str] = []
    for previous, current, index in resets:
        event_lines.extend([previous[0], current[0]])
        event_lines.extend(item[0] for item in readings[index + 1:index + 4])
        evidence.append(
            f"{previous[1]} -> {current[1]} mn a {current[2].timestamp_str} (L.{current[0]})"
        )
    first_reset = resets[0][1]
    last_reset = resets[-1][1]
    daily_counts: dict[int, int] = {}
    for _, current, _ in resets:
        day = reading_days.get(current[0])
        if day is not None:
            daily_counts[day] = daily_counts.get(day, 0) + 1
    metrics = {'trace_duration': trace_duration, 'max_daily_count': max(daily_counts.values(), default=0)}
    summary = (
        f"{len(resets)} reset(s) carte Alpha detecte(s) sur {trace_duration} de trace. "
        + " ; ".join(evidence[:4])
        + "."
    )
    return [DiagnosticIncident(
        severity=alpha_reset_severity(len(resets), metrics),
        title='Carte Alpha - Reset inattendu detecte',
        belt='ALPHA',
        code='ALPHA_CARD_RESET',
        first_line=first_reset[0],
        last_line=last_reset[0],
        start_time=first_reset[2].timestamp,
        end_time=last_reset[2].timestamp,
        start_time_str=first_reset[2].timestamp_str,
        end_time_str=last_reset[2].timestamp_str,
        count=len(resets),
        summary=summary,
        symptom=str(rule.get('symptom', '')),
        probable_causes=list(rule.get('causes', [])),
        checks=list(rule.get('checks', [])),
        confidence=str(rule.get('confidence', 'forte')),
        event_lines=list(dict.fromkeys(event_lines)),
        metrics=metrics,
    )]


def _dimension_ok(measured: int, expected: int) -> bool:
    return _shared_dimension_ok(measured, expected)


def _dimension_tuple_matches_unordered(
    measured: tuple[int, int, int],
    expected: tuple[int, int, int],
) -> bool:
    return _shared_dimension_tuple_matches_unordered(measured, expected)


def _dimension_context_labels(
    line_states: list[tuple[int, str, MachineState]],
    line_num: int,
    margin: int = 30,
) -> list[str]:
    labels: list[str] = []
    # Les lignes issues des frames sont ordonnees par numero de fichier.
    start = bisect_left(line_states, line_num - margin, key=itemgetter(0))
    end = bisect_right(line_states, line_num + margin, key=itemgetter(0))
    for _, text, _ in line_states[start:end]:
        for label, pattern in _DIMENSION_CONTEXT_PATTERNS:
            if label not in labels and pattern.search(text):
                labels.append(label)
    return labels


def _dimension_box_label(box) -> str:
    if box.id_alpha:
        return f'IdA:{box.id_alpha}'
    if box.id_b:
        return f'idB:{box.id_b}'
    return box.barcode or box.source_ref or 'boite'


def _dimension_finding_code(
    measured: tuple[int, int, int],
    expected: tuple[int, int, int],
) -> str:
    return _shared_dimension_finding_code(measured, expected)


def _dimension_title(code: str) -> str:
    titles = {
        'ORIENTATION': 'Dimensions - Orientation probable ou indecidable',
        'T4_LENGTH': 'Dimensions - Longueur T4/C6 incoherente',
        'T5_HEIGHT': 'Dimensions - Hauteur T5/LzB incoherente',
        'T5_WIDTH': 'Dimensions - Largeur T5/C9 incoherente',
        'GLOBAL': 'Dimensions - Mesures incoherentes avec la BdD',
    }
    return titles.get(code, 'Dimensions - Mesures incoherentes')


def _dimension_causes_checks(code: str, measurement_summary=None) -> tuple[list[str], list[str], str]:
    if code == 'ORIENTATION':
        return (
            ["Une autre presentation explique mieux les dimensions, ou le sens reste indecidable."],
            ["Verifier l'orientation physique avant de conclure a un capteur defaillant."],
            'probable',
        )
    if measurement_summary is not None:
        names = {'T4_LENGTH': ('length',), 'T5_WIDTH': ('width',), 'T5_HEIGHT': ('height',)}.get(
            code, ('length', 'width', 'height'))
        causes, checks = [], []
        for name in names:
            axis = measurement_summary['axes'][name]
            for item in axis['recurrence'].values():
                cluster = item['cluster']
                if cluster and cluster['similar']:
                    cause = ('Un réglage/calibrage commun est une piste à confirmer.' if cluster['shared']
                             else 'La fiche BdD ou la présentation du produit répété est une piste à vérifier.')
                    if cause not in causes:
                        causes.append(cause)
                    if cluster['advice'] not in checks:
                        checks.append(cluster['advice'])
            observations = axis['product_observations']
            if observations['dispersed_references']:
                for explanation in axis['interpretation']:
                    if explanation.startswith('Pour cette dispersion') and explanation not in causes:
                        causes.append(explanation)
            for explanation in axis['interpretation']:
                if ('groupes opposés' in explanation or 'réglage unique' in explanation or
                        'variantes analysées séparément' in explanation) and explanation not in checks:
                    checks.append(explanation)
        checks.append('Mesurer physiquement quelques boîtes identifiées et comparer leur présentation et leurs dimensions à la BdD.')
        return (causes or ['Les écarts observés ne suffisent pas à identifier leur cause.'], checks, 'a confirmer')
    if code == 'T4_LENGTH':
        return (
            ["Decalage regulier : reglage/calibrage ou intervention mecanique sans nouveau parametrage possibles.",
             "Ecarts variables en moins : patinage du moteur ou du rouleau moteur T4 possible.",
             "Ecarts variables en trop : mauvais positionnement de C6 ou detection parasite possible."],
            ["Comparer la longueur mesuree a la longueur BdD de la meme boite.",
             "Suivre les pistes du bilan selon le sens et la regularite des ecarts ; verifier aussi la fiche BdD."],
            'probable',
        )
    if code == 'T5_HEIGHT':
        return (
            ["Capteur hauteur T5 mal calibre, desserre ou perturbe."],
            ["Verifier LzB et la fixation/calibration du capteur hauteur."],
            'probable',
        )
    if code == 'T5_WIDTH':
        return (
            ["Mesure C9/T5 decalee.", "Boite pas correctement posee ou mouvement T5 perturbe."],
            ["Verifier C9, la mecanique T5 et la trajectoire de retour position repos."],
            'probable',
        )
    return (
        [
            "Boite bloquee avant la butee T5 ou mauvais tassement.",
            "Mesures perturbees par une boite deja presente.",
            "Probleme mecanique T4/T5 ou capteur C6/C9/hauteur.",
        ],
        [
            "Chercher les lignes 'A DETRUIRE car trop proche' et les vidages T5 proches.",
            "Verifier que la boite atteint bien la butee avant la mesure largeur.",
            "Comparer C6, LzB et C9 sur la meme boite.",
        ],
        'probable',
    )


def _build_dimension_incidents(frames, line_states, measurement_analysis=None):
    from Models.measurement_analysis import analyze_measurements, representative_samples, dimension_findings
    analysis = measurement_analysis if measurement_analysis is not None else analyze_measurements(frames)
    grouped = dimension_findings(analysis)
    incidents = []
    for code, findings in grouped.items():
        findings.sort(key=lambda s: s['line'])
        first, last = findings[0], findings[-1]
        causes, checks, confidence = _dimension_causes_checks(code, analysis['summary'])
        context_labels = []
        examples = representative_samples(findings, code=code)
        for sample in examples:
            for label in _dimension_context_labels(line_states, sample['line']):
                if label not in context_labels:
                    context_labels.append(label)
        thresholds = analysis['summary'].get('tolerances_mm', {})
        axes = {'T4_LENGTH': ('length',), 'T5_WIDTH': ('width',), 'T5_HEIGHT': ('height',)}.get(code, ('length', 'width', 'height'))
        labels = {'length': 'longueur', 'width': 'largeur', 'height': 'hauteur'}
        limits = '; '.join(f"{labels[axis]} > {thresholds.get(axis, 3)} mm" for axis in axes)
        summary = (f"{len(findings)} boite(s), derniere mesure complete par cycle, "
                   f"a verifier ({limits}, ecart absolu).")
        if code == 'ORIENTATION':
            summary = (f"{len(findings)} boite(s) exclue(s) du bilan de mesure : orientation probable "
                       "ou indecidable d'apres les dimensions, sens physique a verifier.")
        if context_labels:
            summary += " Contexte proche: " + ', '.join(context_labels) + '.'
        incidents.append(DiagnosticIncident(
            severity=('warning' if code == 'ORIENTATION' else
                      dimension_severity(len(findings), analysis['summary']['comparable_count'])),
            title=_dimension_title(code), belt='T4' if code == 'T4_LENGTH' else 'T5',
            code=code, first_line=first['line'], last_line=last['line'],
            start_time=first['time'], end_time=last['time'], start_time_str=first['time_str'],
            end_time_str=last['time_str'], count=len(findings), summary=summary,
            symptom="Les dimensions mesurees sont comparees aux dimensions BdD de la meme boite.",
            probable_causes=causes, checks=checks, confidence=confidence,
            event_lines=[sample['line'] for sample in findings],
            measurement_stats=analysis['summary'], examples=examples))
    return incidents


def _t5_box_label(info: dict[str, object]) -> str:
    parts: list[str] = []
    if info.get('id'):
        parts.append(f"IdA:{info['id']}")
    if info.get('id_b'):
        parts.append(f"idB:{info['id_b']}")
    if info.get('name'):
        parts.append(str(info['name']))
    elif info.get('barcode'):
        parts.append(str(info['barcode']))
    return ' | '.join(parts) if parts else 'boite T5'


def _build_stale_unmeasured_t5_incidents(
    line_states: list[tuple[int, str, MachineState]],
) -> list[DiagnosticIncident]:
    boxes: dict[int, dict[str, object]] = {}
    previous_cycles = []
    no_space_lines: list[tuple[int, float, str]] = []
    recent_vidage_line = 0

    @lru_cache(maxsize=2048)
    def relevant(text):
        lower = text.lower()
        if text.isascii() and not ('ation de la boite' in lower or 'ajoutbtt5' in lower or 'maj' in lower
                or 'supp.' in lower or 'suppression de la boite' in lower or 'suppr.' in lower
                or 'pas assez de place' in lower or 'dem-vidage' in lower or 'demande de vidage complet' in lower
                or 'avvidecompletdet5' in lower or 'alpha:t5-list-pack' in lower):
            return False
        return _T5_STALE_RELEVANT.search(text) is not None

    def ensure_box(id_a: int, line_num: int, state: MachineState) -> dict[str, object]:
        info = boxes.get(id_a)
        if info is None:
            info = {
                'id': id_a,
                'first_line': line_num,
                'last_line': line_num,
                'first_time': state.timestamp,
                'last_time': state.timestamp,
                'first_time_str': state.timestamp_str,
                'last_time_str': state.timestamp_str,
                'event_lines': [],
                'id_b': 0,
                'barcode': '',
                'name': '',
                'created_line': 0,
                'butee_line': 0,
                'measured_line': 0,
                'removed_line': 0,
                'removed_by_vidage': False,
                'width_zero_seen': False,
                'status_n_seen': False,
                'last_x': '',
            }
            boxes[id_a] = info
        info['last_line'] = max(int(info['last_line']), line_num)
        info['last_time'] = max(float(info['last_time']), state.timestamp)
        info['last_time_str'] = state.timestamp_str
        if line_num not in info['event_lines']:
            info['event_lines'].append(line_num)
        return info

    for line_num, text, state in line_states:
        if not relevant(text):
            continue
        if _T5_NO_SPACE.search(text):
            no_space_lines.append((line_num, state.timestamp, state.timestamp_str))
        if _T5_VIDAGE.search(text):
            recent_vidage_line = line_num

        mo = _T5_BOX_CREATE.search(text)
        if mo:
            id_a = int(mo.group(7))
            if id_a in boxes and (boxes[id_a]['created_line'] or boxes[id_a]['removed_line']):
                previous_cycles.append((id_a, boxes.pop(id_a)))
            info = ensure_box(id_a, line_num, state)
            info['created_line'] = line_num
            info['barcode'] = mo.group(1)
            info['name'] = mo.group(2).strip()
            info['width_zero_seen'] = info['width_zero_seen'] or int(mo.group(4)) <= 0
            info['first_line'] = min(int(info['first_line']), line_num)
            info['first_time'] = min(float(info['first_time']), state.timestamp)
            info['first_time_str'] = state.timestamp_str

        mo = _T5_AJOUT.search(text)
        if mo:
            info = ensure_box(int(mo.group(1)), line_num, state)
            info['id_b'] = int(mo.group(2))

        mo = _T5_BUTEE.search(text)
        if mo:
            info = ensure_box(int(mo.group(1)), line_num, state)
            info['butee_line'] = line_num
            info['barcode'] = info.get('barcode') or mo.group(2)
            info['width_zero_seen'] = True
            info['last_x'] = mo.group(4)

        mo = _T5_MESURE.search(text)
        if mo:
            info = ensure_box(int(mo.group(1)), line_num, state)
            info['measured_line'] = line_num
            info['barcode'] = info.get('barcode') or mo.group(2)

        for record in _iter_t5_list_records(text):
            id_a = int(record[0])
            info = ensure_box(id_a, line_num, state)
            info['barcode'] = info.get('barcode') or record[2]
            info['name'] = info.get('name') or record[3]
            info['status_n_seen'] = info['status_n_seen'] or record[1] == 'N'
            info['width_zero_seen'] = info['width_zero_seen'] or int(record[4] or 0) <= 0
            info['last_x'] = record[13]

        remove_match = _T5_REMOVE.search(text) or _T5_REMOVE2.search(text) or _T5_REMOVE3.search(text)
        if remove_match:
            id_a = int(remove_match.group(1))
            info = ensure_box(id_a, line_num, state)
            info['removed_line'] = line_num
            info['removed_by_vidage'] = recent_vidage_line and line_num - recent_vidage_line <= 20

    incidents: list[DiagnosticIncident] = []
    all_cycles = previous_cycles + list(boxes.items())
    for id_a, info in sorted(all_cycles, key=lambda row: row[1]['first_line']):
        if info.get('measured_line'):
            continue
        if not info.get('width_zero_seen'):
            continue
        if not info.get('status_n_seen') and not info.get('butee_line'):
            continue

        first_line = int(info['first_line'])
        last_line = int(info.get('removed_line') or info['last_line'])
        first_time = float(info['first_time'])
        last_time = float(info['last_time'])
        duration = max(0, int(last_time - first_time))
        no_space = [
            item for item in no_space_lines
            if first_line <= item[0] <= last_line
        ]
        following = [
            other for other_id, other in all_cycles
            if other is not info
            and int(other['first_line']) > first_line
            and int(other['first_line']) <= last_line
            and not other.get('measured_line')
            and other.get('width_zero_seen')
        ]
        if (
            duration < _T5_STALE_MIN_SECONDS
            and len(no_space) < _T5_STALE_MIN_NO_SPACE
            and not following
        ):
            continue

        following_labels = '; '.join(_t5_box_label(other) for other in following[:4])
        no_space_text = f"{len(no_space)} message(s) 'pas assez de place'"
        removal = "suppression pendant vidage T5" if info.get('removed_by_vidage') else "suppression/fin de presence T5"
        summary = (
            f"{_t5_box_label(info)} reste sur T5 sans MAJ (APRES-MESURE-LARG), "
            f"avec largeur 0/statut non valide. Duree observee {duration}s, {no_space_text}. "
            f"Derniere position X connue: {info.get('last_x') or '-'}. {removal}."
        )
        if following_labels:
            summary += f" Boite(s) suivante(s) egalement bloquees ou non mesurees: {following_labels}."

        useful_lines = [
            int(value) for value in [
                info.get('created_line'),
                info.get('butee_line'),
                no_space[0][0] if no_space else 0,
                following[0]['first_line'] if following else 0,
                info.get('removed_line'),
            ]
            if value
        ]
        for line in info.get('event_lines', []):
            if line not in useful_lines:
                useful_lines.append(int(line))

        incidents.append(DiagnosticIncident(
            severity='error',
            title='T5 - Boite non mesuree bloquante',
            belt='T5',
            code='T5_STALE_UNMEASURED_BOX',
            first_line=first_line,
            last_line=last_line,
            start_time=first_time,
            end_time=last_time,
            start_time_str=str(info['first_time_str']),
            end_time_str=str(info['last_time_str']),
            count=max(1, len(no_space)),
            summary=summary,
            symptom=(
                "Une boite reste dans la base T5 en statut non valide, sans mesure largeur complete, "
                "pendant que T5 signale un manque de place."
            ),
            probable_causes=[
                "Boite physiquement bloquee ou mal positionnee sur T5.",
                "Boite conservee informatiquement alors qu'elle aurait du etre mesuree, prise, detruite ou videe.",
                "Tassage/retour repos impossible sans pousser une boite deja trop loin sur T5.",
            ],
            checks=[
                "Verifier la boite indiquee par IdA et sa goulotte dans les lignes ALPHA:T5-LIST-PACK.",
                "Controler les messages 'pas assez de place' avant de chercher un defaut C9 seul.",
                "Verifier si une vidange T5 tardive supprime plusieurs boites non mesurees.",
            ],
            confidence='forte',
            event_lines=useful_lines,
            metrics={'priority_impact_version': 1, 'blocked_cycle': {
                'id_alpha': id_a, 'first_line': first_line, 'start_time': first_time, 'end_time': last_time}},
        ))

    return incidents


def _build_t5_drive_incidents(line_states, origin=None):
    from Models.t5_drive_analysis import analyze_t5_drive, drive_severity

    incidents = []
    rule = knowledge('t5_drive_suspected')
    for row in analyze_t5_drive(line_states, origin):
        proofs = sorted((row[key] for key in
                         ('length', 'transfer', 't4', 'created', 'link', 'height', 'width', 'removed') if row[key]),
                        key=lambda item: item['line'])
        first, last = proofs[0], proofs[-1]
        label = f"idB:{row['id_b']} / IdA:{row['id_alpha']}"
        t4 = (f"T4C={row['t4']['t4c_mm']} mm, T4T={row['t4']['t4t_mm']} mm" if row['t4'] else
              f"Longueur T4={row['length']['length_mm']:g} mm ; bilan T4C/T4T indisponible")
        detail = (f"{label} — {row['barcode']} {row['name']}. {t4} ; "
                  f"absence hauteur, largeur <2 mm avec C9={row['width']['c9']}, puis suppression informatique.")
        cycle = {key: ({k: v for k, v in value.items() if k not in {'detail', 'label'}}
                       if isinstance(value, dict) else value) for key, value in row.items()
                 if key != 'max_2h_active_count'}
        incidents.append(DiagnosticIncident(
            severity=drive_severity(row['max_2h_active_count']), title="T5 — défaut d’entraînement mécanique suspecté",
            belt='T5', code='T5_DRIVE_SUSPECTED', count=1,
            first_line=first['line'], last_line=last['line'],
            start_time=first['time'], end_time=last['time'],
            start_time_str=first['time_str'], end_time_str=last['time_str'],
            summary=detail,
            symptom=rule['symptom'], probable_causes=list(rule['causes']),
            checks=list(rule['checks']), confidence=rule['confidence'],
            event_lines=[item['line'] for item in proofs],
            examples=[dict(item, box=label, barcode=row['barcode'], name=row['name'],
                           detail=f"{item['label']} : {item['detail']}") for item in proofs],
            metrics={'t5_drive_metrics_version': 2, 'cycle_count': 1, 'cycle': cycle,
                     'max_2h_active_count': row['max_2h_active_count']},
        ))
    return incidents


def _build_c9_invalid_width_incidents(
    line_states: list[tuple[int, str, MachineState]],
) -> list[DiagnosticIncident]:
    matches = [
        (line_num, state.timestamp, state.timestamp_str)
        for line_num, text, state in line_states
        if '<' in text and ('largeur lue sur t5' in text.lower() or not text.isascii())
        and _T5_WIDTH_C9_INVALID.search(text)
    ]
    if not matches:
        return []

    first_line, first_ts, first_ts_str = matches[0]
    last_line, last_ts, last_ts_str = matches[-1]
    return [DiagnosticIncident(
        severity='warning',
        title='T5 - Largeur C9 invalide',
        belt='T5',
        code='C9_WIDTH_INVALID',
        first_line=first_line,
        last_line=last_line,
        start_time=first_ts,
        end_time=last_ts,
        start_time_str=first_ts_str,
        end_time_str=last_ts_str,
        count=len(matches),
        summary=(
            f"{len(matches)} lecture(s) indiquent une largeur T5 <2 mm avec C9 actif. "
            "C'est une suspicion forte C9/T5, differente d'une simple largeur hors tolerance."
        ),
        symptom="Largeur lue sur T5 invalide alors que C9 detecte une presence.",
        probable_causes=[
            "C9 perturbe ou mal positionne.",
            "Boite non passee correctement devant C9.",
            "Blocage ou mauvais tassement sur T5 avant la mesure largeur.",
        ],
        checks=[
            "Verifier C9 et son alignement.",
            "Controler qu'aucune boite ne bloque avant la butee T5.",
            "Comparer avec les lignes de vidage T5 et de boites trop proches autour de l'heure.",
        ],
        confidence='forte',
        event_lines=[line_num for line_num, _, _ in matches],
    )]


def _reader_rate_label(count: int, total: int) -> str:
    if total <= 0:
        return f'{count}/0'
    return f'{count}/{total} ({count / total:.1%})'


def _camera_success_label(success_by_camera: dict[str, int], expected: tuple[str, ...]) -> str:
    parts = [f'{camera}:{success_by_camera.get(camera, 0)}' for camera in expected]
    extra = sorted(camera for camera in success_by_camera if camera not in expected)
    parts.extend(f'{camera}:{success_by_camera[camera]}' for camera in extra)
    return ', '.join(parts) if parts else '-'


def _camera_unknown_bucket(readers: set[str] | frozenset[str]) -> str:
    if 'CB1' in readers and 'CB2' in readers:
        return 'CB1+CB2'
    if 'CB1' in readers:
        return 'CB1 seul'
    if 'CB2' in readers:
        return 'CB2 seul'
    return 'non attribue'


def _camera_stats(
    line_states: list[tuple[int, str, MachineState]],
    *, progress_cb=None,
) -> dict[str, object]:
    dp_output={}
    reader_boxes = {'CB1': set(), 'CB2': set()}
    reader_zero_boxes = {'CB1': set(), 'CB2': set()}
    success_by_reader = {'CB1': {}, 'CB2': {}}
    created_unknown: list[tuple[int, str, float, str, frozenset[str]]] = []
    hist_samples: list[tuple[int, float, str]] = []
    recovery = {'version': 1, 'available': True, 'cb1_zero_count': 0, 'cb2_recovered_count': 0,
                'cb2_zero_count': 0, 'cb2_not_observed_count': 0, 'chronology_unconfirmed_count': 0}
    decoding = {'version': 1, 'available': True, 'total': 0, 'CB1': 0, 'CB2': 0}

    def observe_camera(line_num, text, state):
        lower = text.lower()
        if 'cb' not in lower:
            return
        match = _CAMERA_HIST.search(text) if 'hist_lectcb' in lower or not text.isascii() else None
        if match:
            hist_samples.append((line_num, state.timestamp, state.timestamp_str))

        match = _CAMERA_SUCCESS_READER.search(text) if 'PR' in text else None
        if match:
            reader = f'CB{match.group(1)}'
            expected = set(_CAMERA_EXPECTED.get(reader, ()))
            for token in _CAMERA_SUCCESS_TOKEN.finditer(text):
                camera = token.group(1)
                if camera not in expected:
                    continue
                success_by_reader[reader][camera] = success_by_reader[reader].get(camera, 0) + 1

    cycles = identification_cycles(line_states, dp_output=dp_output,
        progress_cb=(lambda done, total: progress_cb(done, total * 1.05)) if progress_cb else None,
        camera_row_cb=observe_camera)
    all_hist_boxes = {cycle.first_line for cycle in cycles}
    for cycle in cycles:
        first_successes = getattr(cycle, 'reader_first_success_lines', {})
        successful = [reader for reader in ('CB1', 'CB2') if any(cycle.codes.get(reader, []))]
        if any(reader not in first_successes for reader in successful):
            decoding['available'] = False
        elif successful:
            reader = min(successful, key=lambda reader: first_successes[reader])
            decoding['total'] += 1
            decoding[reader] += 1
        for reader, codes in cycle.codes.items():
            reader_boxes[reader].add(cycle.first_line)
            if not any(codes):
                reader_zero_boxes[reader].add(cycle.first_line)
        cb1 = cycle.codes.get('CB1')
        if cb1 and not any(cb1):
            recovery['cb1_zero_count'] += 1
            cb2 = cycle.codes.get('CB2')
            if not cb2:
                recovery['cb2_not_observed_count'] += 1
            elif not any(cb2):
                recovery['cb2_zero_count'] += 1
            elif cycle.reader_success_lines.get('CB2', 0) > cycle.reader_last_lines.get('CB1', 0) > 0:
                recovery['cb2_recovered_count'] += 1
            else:
                recovery['chronology_unconfirmed_count'] += 1
        if cycle.creation and not cycle.refusals and not cycle.dp_final and not unknown_t3_recovery(cycle):
            line, ref, timestamp, time_str, name = cycle.creation
            if unknown_reference(ref) and 'unknow' in name.lower():
                created_unknown.append((line, ref, timestamp, time_str, frozenset(cycle.unknown_readers)))
    created_unknown.sort()
    if progress_cb is not None:
        progress_cb(1, 1)

    return {
        'all_hist_boxes': all_hist_boxes,
        'reader_boxes': reader_boxes,
        'reader_zero_boxes': reader_zero_boxes,
        'success_by_reader': success_by_reader,
        'created_unknown': created_unknown,
        'hist_samples': hist_samples,
        'cycles': cycles,
        'recovery': recovery,
        'decoding_distribution': decoding,
        'dp_unattributed': dp_output.get('unattributed',[]),
    }


def _build_reference_absent_incident(stats: dict[str, object]) -> list[DiagnosticIncident]:
    return _build_reference_rejection_incident(stats, 'absent')


def _build_reference_rejection_incident(stats: dict[str, object], reason: str) -> list[DiagnosticIncident]:
    non_alphatisable = reason == 'non_alphatisable'
    rows_for = lambda cycle: [row for row in cycle.refusals if row.get('reason', 'absent') == reason]
    cycles = [cycle for cycle in stats['cycles'] if rows_for(cycle)]
    if not cycles:
        return []
    refusals = sorted((refusal for cycle in cycles for refusal in rows_for(cycle)), key=lambda row: row['line'])
    first, last = refusals[0], refusals[-1]
    references = sorted({row['barcode'] for row in refusals})
    action = ('Vérifier la fiche du produit et la raison de son exclusion Alpha.' if non_alphatisable else
              'Faire passer cette référence par la zone de chargement manuel pour créer sa fiche '
              'avant son utilisation dans l’Alpha.')
    examples = []
    for cycle in cycles:
        rows = sorted(rows_for(cycle), key=lambda row: row['line'])
        sources = {f'refus_{index + 1}': row['line'] for index, row in enumerate(rows)}
        sources.update({f'reference_{index + 1}': row['reference_line'] for index, row in enumerate(rows)
                        if row.get('reference_line')})
        if cycle.creation:
            sources['creation'] = cycle.creation[0]
        technical_refs = sorted({row['technical_reference'] for row in rows if row['technical_reference']})
        ids = [f'idB:{cycle.id_b}'] if cycle.id_b else []
        if cycle.id_alpha:
            ids.append(f'IdA:{cycle.id_alpha}')
        reasons = list(dict.fromkeys(row['reason_detail'] for row in rows if row.get('reason_detail')))
        detail = (f"CIP lu par {', '.join(sorted({row['reader'] for row in rows}))}, "
                  + ('référence non alphatisable. ' if non_alphatisable else 'référence absente et création refusée. ')
                  + f"Référence technique : {', '.join(technical_refs) or 'non visible'}."
                  + (' Motif : ' + ' ; '.join(reasons) if reasons else ''))
        examples.append(dict(line=rows[0]['line'], time_str=rows[0]['time_str'],
            barcode=', '.join(sorted({row['barcode'] for row in rows})), box=' · '.join(ids),
            readers=sorted({row['reader'] for row in rows}), technical_references=technical_refs,
            reasons=reasons, sources=sources, detail=detail))
    return [DiagnosticIncident(
        severity='warning', title=('Références non alphatisables' if non_alphatisable else
                                   'Références absentes — chargement manuel requis'),
        belt='REFERENCES', code='REFERENCE_NON_ALPHATISABLE' if non_alphatisable else 'REFERENCE_ABSENT',
        first_line=first['line'], last_line=last['line'], start_time=first['time'], end_time=last['time'],
        start_time_str=first['time_str'], end_time_str=last['time_str'], count=len(cycles),
        summary=(f"{len(cycles)} boîte(s) concernée(s), {len(references)} référence(s) distincte(s) : "
                 f"{', '.join(references)}. " + ('CIP lu, référence explicitement non alphatisable.' if non_alphatisable else
                 'CIP lu, référence absente des tables et création refusée par l’Alpha.')),
        symptom=('Le code est décodé, mais la trace indique que la référence est non alphatisable.' if non_alphatisable else
                 'Le code est décodé, mais la fiche produit manque dans les tables consultées par l’Alpha.'),
        probable_causes=(['La trace signale une exclusion Alpha ; le motif exact est conservé dans les preuves.']
                         if non_alphatisable else ['La référence doit être créée par la zone de chargement manuel ; '
                         'la trace ne montre pas tout son historique de chargement.']),
        checks=[action, ('Confirmer si cette exclusion est volontaire et utiliser le circuit de traitement adapté.'
                        if non_alphatisable else 'Vérifier ensuite que le CIP est reconnu dans l’Alpha.')], confidence='forte',
        event_lines=[row['line'] for row in refusals], examples=examples,
        metrics=dict(total_boxes=len(stats['all_hist_boxes']), reference_count=len(references),
                     references=references, refusal_count=len(refusals), rejection_reason=reason),
    )]


def _build_unknown_camera_incident(stats: dict[str, object]) -> list[DiagnosticIncident]:
    all_hist_boxes = stats['all_hist_boxes']
    reader_boxes = stats['reader_boxes']
    reader_zero_boxes = stats['reader_zero_boxes']
    success_by_reader = stats['success_by_reader']
    created_unknown = stats['created_unknown']

    total_boxes = len(all_hist_boxes)
    if total_boxes <= 0 or not created_unknown:
        return []

    by_bucket = {
        'CB1 seul': 0,
        'CB2 seul': 0,
        'CB1+CB2': 0,
        'non attribue': 0,
    }
    confirmed_unknown: list[tuple[int, str, float, str, frozenset[str]]] = []
    for item in created_unknown:
        *_, readers = item
        bucket = _camera_unknown_bucket(readers)
        by_bucket[bucket] += 1
        if bucket == 'CB1+CB2':
            confirmed_unknown.append(item)

    confirmed_count = len(confirmed_unknown)
    ratio = confirmed_count / total_boxes
    if confirmed_count <= 0 or ratio <= _CAMERA_UNKNOWN_THRESHOLD:
        return []

    first_line, _, first_ts, first_ts_str, _ = confirmed_unknown[0]
    last_line, _, last_ts, last_ts_str, _ = confirmed_unknown[-1]

    camera_labels = [
        f"{reader} cameras reussies: {_camera_success_label(success_by_reader[reader], _CAMERA_EXPECTED[reader])}"
        for reader in ('CB1', 'CB2')
    ]
    zero_labels = [
        f"{reader} 0 code: {_reader_rate_label(len(reader_zero_boxes[reader]), len(reader_boxes[reader]))}"
        for reader in ('CB1', 'CB2')
    ]
    attribution = (
        "Attribution unknown finales: "
        f"CB1 seul={by_bucket['CB1 seul']}, "
        f"CB2 seul={by_bucket['CB2 seul']}, "
        f"CB1+CB2={by_bucket['CB1+CB2']}, "
        f"non attribue={by_bucket['non attribue']}"
    )

    rule = knowledge('camera_unknown_rate')
    checks = list(rule.get('checks', []))
    for reader, expected in _CAMERA_EXPECTED.items():
        missing = [camera for camera in expected if success_by_reader[reader].get(camera, 0) == 0]
        if missing:
            checks.append(
                f"{reader}: camera(s) {', '.join(missing)} sans reussite observee, "
                "potentiellement deconnectee(s) ou non contributive(s)."
            )
        else:
            checks.append(f"{reader}: toutes les cameras attendues ont au moins une reussite observee.")

    return [DiagnosticIncident(
        severity='warning',
        title='Camera - Trop de boites finales unknown',
        belt='IDENTIF',
        code='UNKNOWN',
        first_line=first_line,
        last_line=last_line,
        start_time=first_ts,
        end_time=last_ts,
        start_time_str=first_ts_str,
        end_time_str=last_ts_str,
        count=confirmed_count,
        summary=(
            f'{confirmed_count} boite(s) unknown confirmee(s) CB1+CB2 sur {total_boxes} boite(s) passees '
            f'({ratio:.1%}, seuil > {_CAMERA_UNKNOWN_THRESHOLD:.0%}). '
            f'{attribution}. {"; ".join(zero_labels)}. {"; ".join(camera_labels)}.'
        ),
        symptom=str(rule.get('symptom', '')),
        probable_causes=list(rule.get('causes', [])),
        checks=checks,
        confidence=str(rule.get('confidence', '')),
        event_lines=[line_num for line_num, *_ in confirmed_unknown],
        metrics={'total_boxes': total_boxes, 'confirmed_count': confirmed_count, 'unknown_buckets': by_bucket},
    )]


def _build_inactive_camera_incident(stats: dict[str, object]) -> list[DiagnosticIncident]:
    all_hist_boxes = stats['all_hist_boxes']
    success_by_reader = stats['success_by_reader']
    hist_samples = stats['hist_samples']
    total_boxes = len(all_hist_boxes)
    if total_boxes < _CAMERA_MIN_BOXES_FOR_INACTIVE:
        return []

    missing_labels: list[str] = []
    for reader, expected in _CAMERA_EXPECTED.items():
        successes = success_by_reader[reader]
        for camera in expected:
            if successes.get(camera, 0) == 0:
                missing_labels.append(f'{reader} camera {camera}')

    if not missing_labels:
        return []

    first_line, first_ts, first_ts_str = hist_samples[0] if hist_samples else (0, 0.0, '-')
    last_line, last_ts, last_ts_str = hist_samples[-1] if hist_samples else (0, 0.0, '-')
    rule = knowledge('camera_no_success')
    summary = (
        f"Camera(s) sans reussite observee sur {total_boxes} boite(s) passees: "
        f"{', '.join(missing_labels)}."
    )
    return [DiagnosticIncident(
        severity='warning',
        title='Camera - Camera attendue sans aucune lecture',
        belt='IDENTIF',
        code='CAM-NO-READ',
        first_line=first_line,
        last_line=last_line,
        start_time=first_ts,
        end_time=last_ts,
        start_time_str=first_ts_str,
        end_time_str=last_ts_str,
        count=len(missing_labels),
        summary=summary,
        symptom=str(rule.get('symptom', '')),
        probable_causes=list(rule.get('causes', [])),
        checks=list(rule.get('checks', [])),
        confidence=str(rule.get('confidence', '')),
        event_lines=[line_num for line_num, _, _ in hist_samples],
        metrics={'total_boxes': total_boxes, 'missing_cameras': missing_labels},
    )]


def _unknown_report_stats(stats: dict) -> dict:
    buckets = {'CB1 seul': 0, 'CB2 seul': 0, 'CB1+CB2': 0, 'non attribue': 0}
    examples = []
    for line, ref, _, time_str, readers in stats['created_unknown']:
        bucket = _camera_unknown_bucket(readers)
        buckets[bucket] += 1
        if bucket == 'CB1+CB2':
            examples.append({'line': line, 'time_str': time_str, 'barcode': ref,
                             'box': '', 'detail': 'Boîte finale UNKNOWN après CB1 et CB2.'})
            del examples[:-10]
    total = len(stats['all_hist_boxes'])
    count = buckets['CB1+CB2']
    rule = knowledge('camera_unknown_rate')
    return {'count': count, 'total': total, 'ratio': count / total if total else None,
            'alert': bool(total and count * 100 > total * 7), 'buckets': buckets,
            'examples': examples, 'checks': list(rule.get('checks', [])),
            'causes': list(rule.get('causes', []))}


def _add_good_box_stats(stats, measurement_analysis, line_states):
    from Models.robot_drain import robot_pick_summary
    evidence = {}
    finals = measurement_analysis['finals']
    if extra := measurement_analysis.get('robot_measurements'):
        finals = [*finals, *extra]
    count, breakdown = robot_pick_summary(stats['cycles'], finals, line_states,
                                          measurement_analysis.get('excluded_cycles'), evidence)
    stats['good_boxes'] = {
        'version': 3,
        'count': count,
        'total': len(stats['all_hist_boxes']),
    }
    stats['robot_pick_breakdown'] = breakdown
    if evidence:
        stats['robot_pick_evidence'] = evidence


def camera_report_stats(frames: list[MachineState], *, stats=None, measurement_analysis=None) -> dict[str, object]:
    """Statistiques de lecture camera pour le rapport terrain."""
    if stats is None:
        line_states = _frame_line_states(frames)
        stats = _camera_stats(line_states)
        stats['trace'] = trace_calendar(line_states)
        if measurement_analysis is None and isinstance(frames, (list, tuple)):
            from Models.measurement_analysis import analyze_measurements
            measurement_analysis = analyze_measurements(frames)
        if measurement_analysis is not None:
            _add_good_box_stats(stats, measurement_analysis, line_states)
    success_by_reader = stats['success_by_reader']
    reader_boxes = stats['reader_boxes']
    reader_zero_boxes = stats['reader_zero_boxes']

    chart: list[dict[str, object]] = []
    for reader, expected in _CAMERA_EXPECTED.items():
        successes = success_by_reader.get(reader, {})
        reader_max = max([int(successes.get(camera, 0)) for camera in expected] or [0])
        for camera in expected:
            count = int(successes.get(camera, 0))
            if count == 0:
                status = 'zero'
                status_label = 'aucune reussite'
            elif reader_max >= 4 and count <= reader_max * 0.5:
                status = 'weak'
                status_label = 'faible dans son groupe'
            else:
                status = 'ok'
                status_label = 'contributive'
            chart.append({
                'reader': reader,
                'camera': camera,
                'label': f'Camera {camera} / {reader}',
                'success_count': count,
                'expected': True,
                'status': status,
                'status_label': status_label,
            })
    chart.sort(key=lambda item: (-int(item['success_count']), str(item['reader']), str(item['camera'])))

    reader_stats: list[dict[str, object]] = []
    for reader in ('CB1', 'CB2'):
        boxes = len(reader_boxes.get(reader, set()))
        zero_boxes = len(reader_zero_boxes.get(reader, set()))
        rate = zero_boxes / boxes if boxes else 0.0
        reader_stats.append({
            'reader': reader,
            'expected_cameras': ', '.join(_CAMERA_EXPECTED.get(reader, ())),
            'boxes': boxes,
            'zero_code_boxes': zero_boxes,
            'zero_code_rate': rate,
            'zero_code_label': _reader_rate_label(zero_boxes, boxes),
        })

    alerts = [
        item for item in chart
        if str(item['status']) in {'zero', 'weak'}
    ]
    return {
        'available': bool(frames),
        'total_boxes': len(stats['all_hist_boxes']),
        'chart': chart,
        'reader_stats': reader_stats,
        'recovery': stats.get('recovery', {'available': False}),
        'decoding_distribution': stats.get('decoding_distribution', {'available': False}),
        'alerts': alerts,
        'note': 'CB1 = cameras 1, 2, 4, 5, 6. CB2 = camera 3.',
        'unknown': _unknown_report_stats(stats),
        'good_boxes': stats.get('good_boxes'),
        'robot_pick_breakdown': stats.get('robot_pick_breakdown'),
        **({'robot_pick_evidence': stats['robot_pick_evidence']} if 'robot_pick_evidence' in stats else {}),
        'trace': stats.get('trace', {}),
    }


def build_diagnostics(
    frames: list[MachineState],
    events: list[MachineEvent],
    measurement_analysis=None,
    camera_report_output=None,
    trace_origin=None,
    trace_metadata_output=None,
    line_states=None,
    camera_stats_output=None,
    state_incidents=None,
    robot_box_analysis=None,
    progress_cb=None,
    parallel_execution=None,
) -> list[DiagnosticIncident]:
    # Poids mesures sur Monistrol ; seuls les travaux termines les consomment.
    weights = {
        'Lignes diagnostiques': 2.4 if line_states is None else 0.0,
        'Evenements': 0.3,
        'Etats et attentes': 0.5 if state_incidents is None else 0.0,
        'Capteur C2': 2.4, 'Capteur C3': 2.4, 'Capteur C5 / transfert T3-T4': 5.8,
        'Communication et modes': 2.4, 'CubeStop / C4': 1.8, 'Initialisations T4': 0.8,
        'Messages et robot': 3.4, 'Redemarrages Alpha': 1.4, 'Blocages T5': 2.3,
        'Capteur C9': 0.1, 'Entrainement T5': 0.1, 'Dimensions': 0.2, 'Cameras / identification': 6.3,
        'Peremptions': 0.2, 'Bilans cameras': 0.2, 'Classement': 0.1,
    }
    completed = 0.0
    total_work = sum(weights.values())
    active = None
    parallel_names = {'C2': 'Capteur C2', 'C3': 'Capteur C3', 'C5': 'Capteur C5 / transfert T3-T4',
                      'communication': 'Communication et modes', 'resets': 'Redemarrages Alpha',
                      'stale': 'Blocages T5', 'cubestop': 'CubeStop / C4',
                      't5_drive': 'Entrainement T5'} if parallel_execution else {}
    early = getattr(parallel_execution, 'trace_source', None) is not None
    if early:
        parallel_names.update(c9='Capteur C9', camera='Cameras / identification')
        if robot_box_analysis is None:
            parallel_names['messages'] = 'Messages et robot'
    deferred = []

    def family(key, operation):
        if key in parallel_names:
            deferred.append((len(incidents), key))
        else:
            incidents.extend(operation())

    def stage(name):
        nonlocal completed, active
        if active is not None and active not in parallel_names.values():
            completed += weights[active]
        active = name
        if progress_cb is not None:
            progress_cb(name, completed, total_work)

    def camera_progress(done, total):
        if progress_cb is not None and total:
            progress_cb(active, completed + weights[active] * min(1.0, done / total), total_work)

    def completed_family(key):
        nonlocal completed
        if key not in parallel_names:
            return
        completed += weights[parallel_names[key]]
        if progress_cb:
            progress_cb(parallel_names[key], completed, total_work)

    incidents: list[DiagnosticIncident] = []
    stage('Lignes diagnostiques')
    if line_states is None:
        line_states = _frame_line_states(frames)
    stage('Evenements')
    incidents.extend(_build_motor_error_incidents(events, line_states))
    t4_incidents = _build_t4_diff_incidents(events)
    if t4_incidents:
        wanted = {line for incident in t4_incidents for line in
                  [incident.first_line, incident.last_line, *[sample['line'] for sample in incident.examples]]}
        dated = {row['line']: row['time_str'] for _, row in observations(line_states, trace_origin,wanted=wanted)
                 if row['line'] in wanted}
        for incident in t4_incidents:
            incident.start_time_str = dated.get(incident.first_line, incident.start_time_str)
            incident.end_time_str = dated.get(incident.last_line, incident.end_time_str)
            for sample in incident.examples:
                sample['time_str'] = dated.get(sample['line'], sample['time_str'])
    incidents.extend(t4_incidents)
    incidents.extend(_build_missing_c6_incidents(events))
    incidents.extend(_build_missing_t5_creation_incidents(events))
    stage('Etats et attentes')
    if state_incidents is None:
        incidents.extend(_build_wait_incidents(frames))
        incidents.extend(_build_t2_blocked_before_ea_incidents(frames))
    else:
        incidents.extend(state_incidents)
    for sensor in ('C2', 'C3'):
        stage('Capteur ' + sensor)
        family(sensor, lambda sensor=sensor: _build_signal_incidents(line_states, sensor))
    stage('Capteur C5 / transfert T3-T4')
    family('C5', lambda: _build_c5_incidents(line_states, trace_origin))
    stage('Communication et modes')
    family('communication', lambda: _build_communication_and_mode_incidents(line_states, trace_origin))
    stage('CubeStop / C4')
    family('cubestop', lambda: _build_cubestop_c4_blocked_incidents(line_states))
    stage('Initialisations T4')
    incidents.extend(_build_t4_init_loop_incidents(line_states, events))
    stage('Messages et robot')
    family('messages', lambda: _build_text_pattern_incidents(line_states, trace_origin,
                     (frames[0].timestamp, frames[-1].timestamp) if frames else None, trace_metadata_output,
                     robot_box_analysis))
    stage('Redemarrages Alpha')
    family('resets', lambda: _build_alpha_card_reset_incident(line_states))
    stage('Blocages T5')
    family('stale', lambda: _build_stale_unmeasured_t5_incidents(line_states))
    stage('Capteur C9')
    from Models.t5_removal_analysis import build_removal_incidents
    family('c9', lambda: _build_c9_invalid_width_incidents(line_states) +
                         build_removal_incidents(line_states, trace_origin))
    stage('Entrainement T5')
    family('t5_drive', lambda: _build_t5_drive_incidents(line_states, trace_origin))
    stage('Dimensions')
    export_camera = camera_report_output is not None or camera_stats_output is not None
    if export_camera and measurement_analysis is None:
        from Models.measurement_analysis import analyze_measurements
        measurement_analysis = analyze_measurements(frames)
    incidents.extend(_build_dimension_incidents(frames, line_states, measurement_analysis))
    stage('Cameras / identification')
    collected = parallel_execution.finish(completed_family) if early else None
    if collected is not None and isinstance(line_states, TraceLines) and line_states.calendar is None:
        line_states.calendar = collected['calendar']
    camera_stats = (collected['camera'] if collected is not None else
                    _camera_stats(line_states, progress_cb=camera_progress if progress_cb else None))
    if early and 'messages' in parallel_names:
        collected['messages'], period = collected['messages']
        if trace_metadata_output is not None:
            trace_metadata_output.update(period)
    stage('Peremptions')
    incidents.extend(_build_dp_incidents(camera_stats,line_states,trace_origin))
    stage('Bilans cameras')
    if export_camera:
        _add_good_box_stats(camera_stats, measurement_analysis, line_states)
    if camera_report_output is not None:
        camera_stats['trace'] = trace_calendar(line_states)
        camera_report_output.update(camera_report_stats(frames, stats=camera_stats))
    if camera_stats_output is not None:
        camera_stats_output.update(camera_stats)
    incidents.extend(_build_reference_absent_incident(camera_stats))
    incidents.extend(_build_reference_rejection_incident(camera_stats, 'non_alphatisable'))
    incidents.extend(_build_unknown_camera_incident(camera_stats))
    incidents.extend(_build_inactive_camera_incident(camera_stats))

    if parallel_execution:
        if collected is None:
            collected = parallel_execution.finish(completed_family)
        for position, key in reversed(deferred):
            incidents[position:position] = collected[key]

    stage('Classement')
    severity_order = {'error': 0, 'warning': 1, 'info': 2}
    result = sorted(
        normalize_summary_incidents(incidents),
        key=lambda incident: (
            severity_order.get(incident.severity, 9),
            incident.first_line,
            incident.title,
        ),
    )
    if progress_cb is not None:
        progress_cb('finished', 1, 1)
    return result
