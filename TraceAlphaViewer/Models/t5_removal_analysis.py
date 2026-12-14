"""Suppressions T5 explicites, sans déduction de cause mécanique."""
from collections import deque
from dataclasses import replace
import re

from Models.trace_calendar import observation_clock


CODE = 'T5_BOX_REMOVED_UNMEASURED'
_REASON = re.compile(
    r'T5:\s*Suppr\.\s*dern\.\s*boite charg\S*\s+car largeur lue sur T5\s*<\s*2\s*mm\s*\(?et\s+C9=0\b', re.I)
_LINK = re.compile(r'AjoutBtT5\.idA(\d+)\.idB(\d+)', re.I)
_CONFIRMATION = re.compile(r'Suppr\. derni\S* boite transf\S* \(IdBdD:(\d+) IdT5:(\d+) Ref:([^)]*)\)', re.I)
_STAMP = re.compile(r'\d+\|\d{2}:\d{2}:\d{2}(?:\.\d+)?')


def metric_text(count, metrics):
    return (f"{count} suppression(s) informatique(s) T5 ; "
            f"maximum {metrics.get('max_2h_count', 0)} sur 2 heures glissantes")


def severity(metrics):
    return 'error' if metrics.get('max_2h_count', 0) >= 5 else 'warning'


def build_removal_incidents(lines, origin=None):
    from Models.diagnostic import DiagnosticIncident

    clock = observation_clock(lines, origin)
    window, proofs = deque(), []
    maximum, previous = 0, None
    link = candidate = None
    for (line, text, state), time in zip(lines, clock.values(lines)):
        lower = text.lower()
        if 'version logiciel vbalpha:' in lower or (previous is not None and time < previous - 2):
            window.clear()
            link = candidate = None
        previous = time
        special_case = not text.isascii() and any(char in text for char in '\u0130\u0131\u017f\u212a')
        if ('ajoutbtt5.' in lower or special_case) and (match := _LINK.search(text)):
            link = (int(match[1]), int(match[2]), time)
        if (candidate and 0 <= time - candidate['time'] <= 2 and line - candidate['line'] <= 5
                and ('suppr.' in lower or special_case) and (confirmation := _CONFIRMATION.search(text))):
            if confirmation[1] == confirmation[2]:
                ida = int(confirmation[1])
                candidate.update(id_alpha=ida, barcode=confirmation[3], box=f'IdA:{ida}',
                                 sources={'Motif de suppression': candidate['line'], 'Confirmation': line})
                if link and link[0] == ida and 0 <= time - link[2] <= 120:
                    candidate.update(id_b=link[1], box=f'idB:{link[1]} / IdA:{ida}')
            candidate = None
        if ('largeur lue sur t5' not in lower and not special_case) or not _REASON.search(text):
            continue
        while window and time - window[0] > 7200:
            window.popleft()
        window.append(time)
        maximum = max(maximum, len(window))
        stamp = _STAMP.search(text)
        proofs.append(dict(line=line, time=time,
            time_str=clock.label(line, time, state.timestamp_str, stamp[0] if stamp else None),
            detail=text.strip(), box='', barcode=''))
        candidate = proofs[-1]
    if not proofs:
        return []
    metrics = {'t5_removal_metrics_version': 1, 'max_2h_count': maximum}
    first, last = proofs[0], proofs[-1]
    return [DiagnosticIncident(
        severity=severity(metrics), title='T5 — boîte supprimée : largeur <2 mm et C9 inactif',
        belt='T5', code=CODE, count=len(proofs),
        first_line=first['line'], last_line=last['line'],
        start_time=first['time'], end_time=last['time'],
        start_time_str=first['time_str'], end_time_str=last['time_str'],
        summary=metric_text(len(proofs), metrics),
        symptom='Le logiciel supprime un enregistrement T5 après une largeur inférieure à 2 mm avec C9 inactif.',
        probable_causes=['Détection ou passage de boîte perturbé ; origine à vérifier dans le cycle amont et sur T5.'],
        checks=['Comparer les transferts T3/T4, les détections C5/C6 et les mesures T5 autour des suppressions.',
                'Vérifier la présence et le passage réels des boîtes ; la suppression informatique ne prouve pas leur évacuation.'],
        confidence='forte sur la suppression, cause indéterminée',
        event_lines=[row['line'] for row in proofs], examples=proofs[-10:], metrics=metrics)]


def normalize_removals(incidents):
    rows = [row for row in incidents if row.code == CODE]
    if not rows:
        return list(incidents)
    # Les maximums restent propres aux segments ; ils ne s'additionnent jamais.
    metrics = {'t5_removal_metrics_version': 1,
               'max_2h_count': max(row.metrics.get('max_2h_count', 0) for row in rows)}
    if len(rows) == 1:
        metrics.update(rows[0].metrics)
    first = min(rows, key=lambda row: row.first_line)
    last = max(rows, key=lambda row: row.last_line)
    count = sum(row.count for row in rows)
    merged = replace(first, count=count, severity=severity(metrics), metrics=metrics,
        summary=metric_text(count, metrics), last_line=last.last_line,
        end_time=last.end_time, end_time_str=last.end_time_str,
        event_lines=[line for row in rows for line in row.event_lines],
        examples=sorted((sample for row in rows for sample in row.examples),
                        key=lambda sample: sample['line'], reverse=True)[:10])
    return [row for row in incidents if row.code != CODE] + [merged]
