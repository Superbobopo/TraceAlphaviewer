"""Frequences et priorites partagees des demandes de vidage T5 robot."""
from __future__ import annotations
from bisect import bisect_right
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from dataclasses import replace
import re

from Models.dimension_check import dimension_tolerance, orientation_category
from Models.identification_analysis import unknown_reference, unknown_t3_recovery
from Models.occurrence_order import recent_proofs
from Models.t5_list import t5_list_records
from Models.trace_observations import TurntablePickEvidence

_ROBOT_REQUEST = re.compile(r'OMEGA:T5-DemVidageComplet\b', re.I)
_PICK_OK = re.compile(r'OMEGA:T5-DEL-PACK@Ok@(\d+)\b', re.I)
_REMOVE = re.compile(r'supp\. de T5 la boite Id:(\d+)\s+ref:(\S+)', re.I)
_DRAIN_START = re.compile(r'T5v:\s*Une demande de vidage complet', re.I)
_CLEAR = re.compile(r'Suppression de toutes les boites', re.I)
_LIST_END = re.compile(r'envoi en UDP la liste des boites valides sur T5\.\s*(\d+) boite', re.I)
_CREATION = re.compile(r"Cr\S*ation de la boite .*?\bIdA:(\d+)", re.I)
_REMOVED_ID = re.compile(r'(?:-suppression de la boite ID:|Suppr\. la boite IdA:|'
                         r'Suppr\. derni\S*re boite transf.*?IdT5:)(\d+)', re.I)
_T5_REFERENCE_CHANGE = re.compile(
    r'Change r\S*f derni\S* boite transf\S*.*?IdBdD:(\d+)\s+IdT5:\1\)\s*(.*?)\s*->\s*(\S+)', re.I)
_T5_VALID_BOX = re.compile(r'ajoute cette boite \(id:(\d+)\s+(\S+)\)\s+\S+\s+la liste des boites valides', re.I)
_T5_SUFFIX_REASONS = {
    'LGMIN': 't5_short_length',
    'MQL': 't5_missing_lot',
    'DINH': 't5_inconsistent_dimensions',
    'LZ': 'laser_check',
    'HDIM': 'dimension_rejection',
    'MQDP': 'missing_expiration',
    'RP': 't5_repeat_unknown',
}
_BOX_RELEVANT = re.compile('|'.join(f'(?:{pattern.pattern})' for pattern in (
    _ROBOT_REQUEST, _PICK_OK, _REMOVE, _DRAIN_START, _CLEAR, _LIST_END, _CREATION))
    + r'|version logiciel VBalpha:', re.I)


def good_box_count(cycles, finals, line_states):
    """Rattache la mesure et la prise à la création Alpha du même passage."""
    return robot_pick_summary(cycles, finals, line_states)[0]


def _sample_exclusion(cycle, sample, last_proof):
    if (sample['camera_identity_source'] not in ('CB1', 'CB2') or
            not cycle.first_line <= sample['sources']['identity'] <= last_proof or
            (cycle.id_b and sample['id_b'] and cycle.id_b != sample['id_b'])):
        return 'identity_unconfirmed'
    if sample['invalid']:
        return 'invalid'
    if any(sample['sources'].get(axis, 0) <= 0 for axis in ('length', 'width', 'height')):
        return 'incomplete'
    if sample['rejected_dimensions']:
        return 't5_inconsistent_dimensions'
    if (not _product_reference(sample['barcode']) or
            sample['barcode'] != sample['current_reference'] or sample['barcode'] != cycle.creation[1]):
        return 'reference_conflict'
    return ''


def _eligible_after_quarter_turn(sample):
    if (sample.get('orientation_state') != 'orientation' or sample['rejected_dimensions']
            or sample['current_reference'] != sample['barcode']):
        return False
    measured, expected = sample['measured'], sample['expected']
    width, height, length = expected
    corrected = (length, height, width)
    return (all(abs(value - target) <= dimension_tolerance(axis)
                for axis, (value, target) in enumerate(zip(measured, corrected)))
            and orientation_category(measured, expected) == 'flat_rotation')


def _t5_suffix_reason(reference):
    start = reference.rfind('[')
    if start >= 0 and reference.endswith(']') and _technical_t5_reference(reference):
        return _T5_SUFFIX_REASONS.get(reference[start + 1:-1].upper(), '')
    return ''


def _technical_t5_reference(reference):
    return unknown_reference(reference) or reference.upper().startswith('ALPHA-RTF')


def _product_reference(reference):
    return (reference and not _technical_t5_reference(reference)
            and reference.casefold() not in ('-', 'unknow', '-unknow', 'unknown'))


def _pick_exclusion(cycle, has_pick, removed, measure_reason, t5_reason):
    refusals = {proof.get('reason', 'absent') for proof in cycle.refusals}
    if 'non_alphatisable' in refusals:
        return 'non_alphatisable'
    if 'absent' in refusals:
        return 'creation_refused'
    if cycle.dp_final:
        return 'missing_expiration'
    if not cycle.creation:
        return 'creation_not_observed'
    if unknown_t3_recovery(cycle):
        return 'unknown_t3_recovery'
    if unknown_reference(cycle.creation[1]) and 'unknow' in cycle.creation[4].lower():
        readers = cycle.unknown_readers
        if 'CB1' in readers and 'CB2' in readers:
            return 'unknown_cb1_cb2'
        if readers:
            return 'unknown_cb1' if 'CB1' in readers else 'unknown_cb2'
        return t5_reason or 'unknown_product'
    if t5_reason:
        return t5_reason
    if not has_pick and removed:
        return 'removed'
    return measure_reason or 'undetermined'


def _robot_example(cycle, reason, reason_line, removed_line, pick_line):
    creation = cycle.creation
    reference = creation[1] if creation else cycle.reference
    if reason == 'unknown_t3_recovery':
        proof = unknown_t3_recovery(cycle)
        return {**proof, 'id_alpha': cycle.id_alpha, 'id_b': cycle.id_b}
    if reason in ('non_alphatisable', 'creation_refused'):
        refusal = 'absent' if reason == 'creation_refused' else reason
        row = max((row for row in cycle.refusals if row.get('reason', 'absent') == refusal),
                  key=lambda proof: proof['line'])
        line = row['line']
        reference = row.get('barcode') or reference
    elif reason == 'missing_expiration' and cycle.dp_final:
        line = max(row['line'] for row in cycle.dp_final)
    elif reason == 'removed':
        line = removed_line
    elif reason == 'pick_before_measure':
        line = pick_line
    elif reason == 'reference_conflict':
        line = creation[0]
    elif reason.startswith('unknown_') and reason != 'unknown_after_creation':
        line = creation[0]
    else:
        line = reason_line or (creation[0] if creation else max(
            cycle.first_line, cycle.result_line, *cycle.reader_last_lines.values()))
    return {'line': line, 'id_alpha': cycle.id_alpha, 'id_b': cycle.id_b,
            'reference': reference}


def robot_pick_summary(cycles, finals, line_states, excluded_cycles=None, evidence=None):
    """Calcule le compteur et, si possible, la ventilation des mêmes passages."""
    creations = defaultdict(list)
    for cycle in cycles:
        if cycle.id_alpha and cycle.creation:
            creations[cycle.id_alpha].append(cycle)
    for rows in creations.values():
        rows.sort(key=lambda cycle: cycle.creation[0])
    creation_lines = {identity: [cycle.creation[0] for cycle in rows]
                      for identity, rows in creations.items()}
    creation_refs = {cycle.creation[0]: cycle.creation[1] for rows in creations.values() for cycle in rows}
    matches = defaultdict(list)
    for sample in finals:
        identity = sample['id_alpha']
        lines = creation_lines.get(identity)
        if lines:
            last_proof = max(sample['display_line'], *sample['sources'].values())
            index = bisect_right(lines, last_proof) - 1
            if index >= 0:
                matches[lines[index]].append((creations[identity][index], sample, last_proof))

    eligible = {}
    rotated = set()
    reasons = {}
    reason_lines = {}
    for line, rows in matches.items():
        if len(rows) != 1:
            continue
        cycle, sample, last_proof = rows[0]
        reason = _sample_exclusion(cycle, sample, last_proof)
        if reason:
            reasons[line] = reason
            reason_lines[line] = max(sample['sources']['length'], sample['sources']['width'],
                                     sample['sources']['height'])
        elif not cycle.refusals and not cycle.dp_final:
            if _eligible_after_quarter_turn(sample):
                rotated.add(line)
            eligible[line] = (min(v for v in sample['sources'].values() if v > 0), last_proof,
                              max(sample['sources'][axis] for axis in ('length', 'width', 'height')))

    detailed = excluded_cycles is not None
    active = {}
    cleared = {}
    clear_time = None
    good, picked, removed = set(), {}, {}
    first_restart = {}
    ended_at = {}
    restarts = []
    reference_changes = {}
    validated = {}
    restart_line = 0
    turntable = TurntablePickEvidence()
    for line, raw, state in line_states:
        if cleared and clear_time is not None and state is not None and not 0 <= state.timestamp - clear_time <= 120:
            cleared.clear()
        if 'version logiciel VBalpha:' in raw:
            turntable.finish()
            ended_at.update((creation, line) for creation in active.values())
            active.clear()
            cleared.clear()
            restart_line = line
            if detailed:
                restarts.append(line)
        if 'ation de la boite' in raw and (created := _CREATION.search(raw)):
            identity = int(created[1])
            if turntable.active and identity == turntable.identity:
                turntable.finish()
            previous = active.pop(identity, None)
            if previous is not None:
                ended_at[previous] = line
            cleared.pop(identity, None)
            proof = eligible.get(line)
            if (proof and proof[0] > restart_line) or (detailed and line in creation_refs):
                active[identity] = line
                first_restart[line] = restart_line
        if 'Change r' in raw:
            change = _T5_REFERENCE_CHANGE.search(raw)
            if change and change[2] != change[3]:
                creation = active.get(int(change[1]))
                if creation is not None and change[3] != creation_refs[creation]:
                    reference_changes[creation] = (line, change[2], change[3])
        if active and ('liste des boites valides' in raw or 'ALPHA:T5-LIST-PACK' in raw):
            candidates = defaultdict(set)
            if added := _T5_VALID_BOX.search(raw):
                candidates[int(added[1])].add(added[2])
            for fields in t5_list_records(raw, minimum_fields=14):
                candidates[int(fields[0])].add(fields[2])
            for identity, refs in candidates.items():
                creation = active.get(identity)
                if creation not in eligible:
                    continue
                if refs != {creation_refs[creation]}:
                    validated.pop(creation, None)
                elif line >= eligible[creation][2]:
                    validated[creation] = line
        if 'Suppression de toutes les boites' in raw:
            turntable.finish()
            ended_at.update((creation, line) for creation in active.values())
            cleared = active.copy() if detailed else {}
            clear_time = state.timestamp if state is not None else None
            active.clear()
        elif cleared and _LIST_END.search(raw):
            cleared.clear()
        elif 'T5-DEL-PACK@Ok@' in raw and (pick := _PICK_OK.search(raw)):
            turntable.finish()
            identity = int(pick[1])
            creation = active.pop(identity, None)
            if creation is not None:
                picked[creation] = line
                ended_at[creation] = line
                proof = eligible.get(creation)
                if proof and first_restart[creation] < proof[0] and creation not in reference_changes:
                    if proof[1] >= line:
                        reasons[creation] = 'pick_before_measure'
                    elif creation not in validated:
                        reasons[creation] = 't5_validation_missing'
                        reason_lines[creation] = line
                    else:
                        if creation in rotated:
                            turntable.start(creation, identity, line, state)
                        else:
                            good.add(creation)
        elif turntable.active and ('OMEGA:T5-State=REQUEST-USE' in raw or _ROBOT_REQUEST.search(raw)):
            turntable.finish()
        elif turntable.active and ('MOT-AUX@' in raw or ',12,' in raw or 'ALLOW-TRANSM-PACK@' in raw or
                                  (state is not None and state.timestamp != turntable.previous_time)):
            turntable.observe(line, raw, state)
        if (active or cleared) and 'supp' in raw.lower() and (match := _REMOVE.search(raw) or _REMOVED_ID.search(raw)):
            identity = int(match[1])
            creation = active.pop(identity, None)
            if creation is not None:
                ended_at[creation] = line
                removed[creation] = line
            elif _REMOVE.search(raw) and identity in cleared:
                removed[cleared.pop(identity)] = line

    turntable.finish()
    corrected = {line for line, (outcome, _) in turntable.results.items() if outcome == 'turntable_corrected'}
    good.update(corrected)
    count = len(good)
    if not detailed:
        return count, None
    if len({cycle.first_line for cycle in cycles}) != len(cycles):
        return count, None

    for creation, candidates in matches.items():
        if any(bisect_right(restarts, last_proof) != bisect_right(restarts, creation)
               for _, _, last_proof in candidates):
            reasons.pop(creation, None)
            reason_lines.pop(creation, None)
    exclusions = defaultdict(list)
    for identity, id_b, first_observed, last_observed, reason, reference, *proof in excluded_cycles:
        lines = creation_lines.get(identity)
        index = bisect_right(lines, first_observed) - 1 if lines else -1
        if index < 0:
            continue
        creation = lines[index]
        cycle = creations[identity][index]
        if (creation not in first_restart or
                (creation in ended_at and first_observed > ended_at[creation]) or
                bisect_right(lines, last_observed) != index + 1 or
                bisect_right(restarts, last_observed) != bisect_right(restarts, creation) or
                (id_b and cycle.id_b and id_b != cycle.id_b)):
            continue
        exclusions[creation].append((reason, proof[0] if proof else last_observed, reference))
    observed_codes = {}
    for creation, candidates in exclusions.items():
        if len(candidates) == 1 and not matches.get(creation):
            reason, line, reference = candidates[0]
            reasons[creation], reason_lines[creation] = reason, line
            if reason == 'unknown' and _t5_suffix_reason(reference):
                observed_codes[creation] = (line, '', reference)

    confirmed, unconfirmed = Counter(), Counter()
    examples = {'confirmed': {}, 'unconfirmed': {}}
    for cycle in cycles:
        creation = cycle.creation[0] if cycle.creation else None
        turntable_result = turntable.results.get(creation)
        if creation in good:
            if turntable_result and evidence is not None:
                outcome, sources = turntable_result
                example = _robot_example(cycle, outcome, sources['prise T5'], None, None)
                example['turntable_sources'] = {'validation T5': validated[creation], **sources}
                bucket = examples.setdefault('good', {})
                bucket[outcome] = recent_proofs([*bucket.get(outcome, []), example], 10)
            continue
        has_pick = creation in picked
        measure_reason = reasons.get(creation)
        measured = matches.get(creation, ())
        sample = None
        if len(measured) == 1:
            _, candidate, last_proof = measured[0]
            if (measure_reason and last_proof <= ended_at.get(creation, last_proof)
                    and measure_reason not in ('identity_unconfirmed', 'reference_conflict')):
                sample = candidate
        rename = reference_changes.get(creation)
        assignment = rename or observed_codes.get(creation)
        if assignment is None and sample and sample['rejected_dimensions']:
            assignment = (sample['display_line'], '', sample['current_reference'])
        t5_reason = ''
        if assignment:
            if _technical_t5_reference(assignment[2]):
                t5_reason = _t5_suffix_reason(assignment[2])
                if not t5_reason and rename and _product_reference(assignment[1]):
                    t5_reason = 'unknown_after_creation'
            elif rename:
                t5_reason = 'reference_conflict'
        if not has_pick and creation in eligible and creation not in validated and not measure_reason:
            measure_reason = 't5_validation_missing'
        reason = _pick_exclusion(cycle, has_pick, creation in removed,
                                 turntable_result[0] if turntable_result else measure_reason, t5_reason)
        group = 'confirmed' if has_pick else 'unconfirmed'
        (confirmed if has_pick else unconfirmed)[reason] += 1
        if evidence is not None:
            example = _robot_example(cycle, reason, reason_lines.get(creation), removed.get(creation),
                                     picked.get(creation))
            if turntable_result and reason == turntable_result[0]:
                example.update(line=picked[creation], turntable_sources=turntable_result[1])
            if assignment and _technical_t5_reference(assignment[2]):
                line, previous, code = assignment
                example['final_reference'] = code
                example['original_cip'] = next(
                    (ref for ref in (cycle.creation[1], previous) if _product_reference(ref)), '')
                if t5_reason and reason == t5_reason:
                    example['line'] = line
                elif line != example['line']:
                    example['t5_line'] = line
            bucket = examples[group]
            bucket[reason] = recent_proofs([*bucket.get(reason, []), example], 10)
    if count + sum(confirmed.values()) + sum(unconfirmed.values()) != len(cycles):
        return count, None
    breakdown = {'version': 1, 'confirmed': dict(confirmed), 'unconfirmed': dict(unconfirmed)}
    if corrected:
        breakdown['turntable_corrected'] = len(corrected)
    if evidence is not None and any(examples.values()):
        evidence.update(examples)
    return count, breakdown


def analyze_robot_boxes(line_states, trace_origin=None, absolute_origin=False):
    """Attribue uniquement les blocs complets dont l'origine robot est prouvee."""
    result = {'box_metrics_version': 1, 'rejected_boxes_count': 0, 'robot_picked_boxes_count': 0,
              'unattributed_removed_boxes_count': 0, 'drain_episodes': [], 'box_daily': {}, 'undated_requests': []}
    calendar = TraceCalendar(trace_origin) if trace_origin and not absolute_origin else None
    from Models.trace_calendar import TraceLines, observation_clock
    axis = observation_clock(line_states, trace_origin) if calendar and isinstance(line_states, TraceLines) else None
    pending, active = [], None
    picked, versions, requests = set(), {}, set()
    seen = None if getattr(line_states, 'strictly_ordered', False) else set()

    def observation(line, state):
        moment = (trace_origin + timedelta(seconds=clock) if axis is not None else
                  trace_origin + timedelta(seconds=state.timestamp) if absolute_origin and trace_origin else
                  calendar.at(state.timestamp) if calendar else None)
        return {'line': line, 'time_str': state.timestamp_str, 'date': moment.date().isoformat() if moment else '',
                'display_time_str': moment.strftime('%d/%m/%Y à %H:%M:%S') if moment else state.timestamp_str}

    def daily(date):
        return result['box_daily'].setdefault(date, {'rejected_boxes_count': 0, 'robot_picked_boxes_count': 0,
                                                   'unattributed_removed_boxes_count': 0, 'pick_examples': []})

    def finish(complete=False):
        nonlocal active
        if active is None:
            return
        active['complete'] = complete
        active['attributed'] = bool(complete and active['request_lines'] and not active['ambiguous'])
        active['box_count'] = len(active['boxes']) if active['attributed'] else None
        key = 'rejected_boxes_count' if active['attributed'] else 'unattributed_removed_boxes_count'
        for box in active['boxes']:
            result[key] += 1
            daily(box['date'])[key] += 1
        result['drain_episodes'].append(active)
        active = None

    for index, (line, text, state) in enumerate(line_states):
        if seen is not None:
            if line in seen:
                continue
            seen.add(line)
        if calendar and axis is None:
            calendar.observe(state.timestamp)
        clock = (axis.times[index] if axis is not None else
                 (calendar.at(state.timestamp) - trace_origin).total_seconds() if calendar else state.timestamp)
        if 'version logiciel VBalpha:' in text:
            finish()
            pending, picked, versions = [], set(), {}
        # Une attente ancienne ne prouve pas l'origine d'un vidage ulterieur.
        if pending and not 0 <= clock - pending[0]['time'] <= 120:
            pending = []
        if active and not 0 <= clock - active['last_time'] <= 120:
            finish()
        lower = text.lower()
        if text.isascii() and not any(token in lower for token in (
                'omega:t5-', 'supp. de t5 la boite id:', 't5v:', 'suppression de toutes les boites',
                'envoi en udp la liste des boites valides sur t5.', 'ation de la boite', 'version logiciel vbalpha:')):
            continue
        if not _BOX_RELEVANT.search(text):
            continue
        if _ROBOT_REQUEST.search(text):
            requests.add(line)
            proof = observation(line, state)
            pending.append(dict(proof, time=clock))
            if not proof['date']:
                result['undated_requests'].append(proof)
                del result['undated_requests'][:-10]
        if _DRAIN_START.search(text):
            finish()
            active = dict(observation(line, state), request_lines=[row['line'] for row in pending],
                          boxes=[], block_line=0, end_line=0, last_time=clock, ambiguous=False)
            pending = []
        if _CLEAR.search(text):
            if active is None or active['block_line']:
                finish()
                active = dict(observation(line, state), request_lines=[row['line'] for row in pending], boxes=[], end_line=0,
                              last_time=clock, ambiguous=False)
                pending = []
            active['block_line'] = line
        removal = _REMOVE.search(text)
        if removal:
            box = dict(observation(line, state), id_alpha=int(removal[1]), barcode=removal[2])
            if active and active['block_line']:
                if not any(row['id_alpha'] == box['id_alpha'] for row in active['boxes']):
                    active['boxes'].append(box)
                active['last_time'] = clock
            else:
                result['unattributed_removed_boxes_count'] += 1
                daily(box['date'])['unattributed_removed_boxes_count'] += 1
        ending = _LIST_END.search(text)
        if ending and active and active['block_line']:
            active['end_line'] = line
            finish(complete=int(ending[1]) == 0)
        creation = _CREATION.search(text)
        if creation:
            identity = int(creation[1])
            versions[identity] = versions.get(identity, 0) + 1
        pick = _PICK_OK.search(text)
        if pick:
            identity = int(pick[1])
            key = (identity, versions.get(identity, 0))
            if key not in picked:
                picked.add(key)
                result['robot_picked_boxes_count'] += 1
                proof = dict(observation(line, state), id_alpha=identity)
                day = daily(proof['date'])
                day['robot_picked_boxes_count'] += 1
                day['pick_examples'].append(proof)
                del day['pick_examples'][:-10]
            if active:
                active['ambiguous'] = True
    finish()
    attributed = {line for episode in result['drain_episodes'] if episode['attributed'] for line in episode['request_lines']}
    result['unattributed_request_count'] = len(requests - attributed)
    return result


def attach_robot_box_metrics(metrics, analysis):
    metrics.update(analysis)
    if not metrics.get('daily') and analysis.get('undated_requests'):
        metrics['daily'] = [{'date': '', 'label': 'Dates indisponibles', 'count': metrics['total'],
                             'first_time': '', 'last_time': '', 'examples': [dict(row) for row in analysis['undated_requests']]}]
    by_request = {line: episode for episode in analysis['drain_episodes'] for line in episode['request_lines']}
    for day in metrics.get('daily', []):
        if day.get('observed') is False:
            continue
        counts = analysis['box_daily'].get(day['date'], {})
        for key in ('rejected_boxes_count', 'robot_picked_boxes_count', 'unattributed_removed_boxes_count'):
            day[key] = counts.get(key, 0)
        day['pick_examples'] = counts.get('pick_examples', [])[-10:]
        for proof in day['examples']:
            episode = by_request.get(proof['line'])
            proof['box_count'] = episode['box_count'] if episode else None
            proof['box_ids'] = [box['id_alpha'] for box in episode['boxes']] if episode else []
            proof['sources'] = ({'commande robot': proof['line'], 'debut du bloc': episode['block_line'],
                                 **{f"boite IdA:{box['id_alpha']}": box['line'] for box in episode['boxes']},
                                 'fin du bloc': episode['end_line']} if episode else {'commande robot': proof['line']})
            proof['sources'] = {label: line for label, line in proof['sources'].items() if line}
            proof['detail'] = (f"{proof['box_count']} boîte(s) évacuée(s) : " + ', '.join(map(str, proof['box_ids']))
                               if proof['box_count'] is not None else 'Nombre de boîtes évacuées non attribuable.')


def drain_box_text(metrics):
    if not metrics.get('box_metrics_version'):
        return 'Données indisponibles — régénérer le rapport'
    text = (f"{metrics['rejected_boxes_count']} boîte(s) évacuée(s) lors des vidages robot · "
            f"{metrics['robot_picked_boxes_count']} prise(s) confirmée(s) par le robot")
    if metrics.get('unattributed_request_count'):
        text += f" · {metrics['unattributed_request_count']} demande(s) sans bilan complet"
    return text


def drain_box_ratio(metrics):
    if not metrics.get('box_metrics_version'):
        return None
    evacuated = metrics['rejected_boxes_count']
    total = evacuated + metrics['robot_picked_boxes_count']
    return evacuated / total if total else None


def drain_compact_box_text(metrics):
    if not metrics.get('box_metrics_version'):
        return 'Données indisponibles — régénérer le rapport'
    def number(value):
        return f'{value:,}'.replace(',', ' ')
    ratio = drain_box_ratio(metrics)
    ratio_text = f'{ratio:.2%}'.replace('.', ',') + ' évacuées' if ratio is not None else 'Ratio indisponible'
    return (f"{number(metrics['rejected_boxes_count'])} boîtes évacuées · "
            f"{number(metrics['robot_picked_boxes_count'])} prises confirmées · {ratio_text}")


def merge_robot_box_metrics(analyses):
    merged = {'box_metrics_version': 1, 'drain_episodes': [], 'box_daily': {},
              'undated_requests': [proof for row in analyses for proof in row.get('undated_requests', [])][-10:]}
    keys = ('rejected_boxes_count', 'robot_picked_boxes_count', 'unattributed_removed_boxes_count')
    for key in keys:
        merged[key] = sum(row[key] for row in analyses)
    merged['unattributed_request_count'] = sum(row.get('unattributed_request_count', 0) for row in analyses)
    for row in analyses:
        merged['drain_episodes'].extend(row['drain_episodes'])
        for date, day in row['box_daily'].items():
            target = merged['box_daily'].setdefault(date, dict.fromkeys(keys, 0))
            for key in keys:
                target[key] += day[key]
            target['pick_examples'] = (target.get('pick_examples', []) + day['pick_examples'])[-10:]
    return merged


def read_trace_origin(path):
    date = None
    first = None
    with open(path, encoding='latin-1', errors='replace') as source:
        for index, text in enumerate(source):
            if index >= 256:
                break
            if 'OUVERTURE DE LA TRACE' in text or re.search(r'cr\S*ation de la trace', text, re.I):
                match = re.search(r'\ble\s+(\d{2}/\d{2}/\d{4})', text)
                if match:
                    try:
                        date = datetime.strptime(match[1], '%d/%m/%Y')
                    except ValueError:
                        pass
            match = re.match(r'\s*\*?\s*(\d+)\|(\d{2}):(\d{2}):(\d{2})\.(\d+)', text)
            if match and first is None:
                first = tuple(map(int, match.groups()))
            if date is not None and first is not None:
                day, hour, minute, second, fraction = first
                if date.day != day:
                    return None
                return date + timedelta(hours=hour, minutes=minute, seconds=second, milliseconds=fraction * 100)
    return None


class TraceCalendar:
    """Reconstitue les mois perdus dans les timestamps relatifs du parser."""
    def __init__(self, origin):
        self.origin = origin
        self.month = origin.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        self.base = origin.day * 86400 + (origin - origin.replace(hour=0, minute=0, second=0, microsecond=0)).total_seconds()
        self.previous_day = origin.day
        self.previous_timestamp = None
        self._moment = None
        self._month_microseconds = None

    def observe(self, timestamp):
        if timestamp == self.previous_timestamp:
            return
        day, ticks = divmod(round((self.base + timestamp) * 10), 864000)
        if day < self.previous_day:
            self.month = (self.month.replace(day=28) + timedelta(days=4)).replace(day=1)
            self._month_microseconds = None
        self.previous_day = day
        self.previous_timestamp = timestamp
        self._ticks = ticks
        self._moment = None

    def at(self, timestamp):
        self.observe(timestamp)
        if self._moment is None:
            self._moment = self.month + timedelta(days=self.previous_day - 1, milliseconds=self._ticks * 100)
        return self._moment

    def elapsed(self, timestamp):
        """Duree exacte en ticks, sans fabriquer une date pour chaque frame."""
        self.observe(timestamp)
        if self._month_microseconds is None:
            delta = self.month - self.origin
            self._month_microseconds = ((delta.days * 86400 + delta.seconds) * 1_000_000
                                        + delta.microseconds)
        return (self._month_microseconds + (self.previous_day - 1) * 86_400_000_000
                + self._ticks * 100_000) / 1_000_000


def format_trace_duration(seconds):
    hours, seconds = divmod(max(0, int(seconds)), 3600)
    minutes, seconds = divmod(seconds, 60)
    return f'{hours} h {minutes:02d} min {seconds:02d} s'


def trace_period(start, end):
    seconds = (end - start).total_seconds()
    return {'available': True, 'start': start.strftime('%d/%m/%Y à %H:%M:%S'),
            'end': end.strftime('%d/%m/%Y à %H:%M:%S'),
            'days': (end.date() - start.date()).days + 1,
            'duration_seconds': seconds, 'duration': format_trace_duration(seconds)}


def date_drain_metrics(metrics, dated, start, end):
    metrics['trace'] = trace_period(start, end)
    months = ('janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet',
              'août', 'septembre', 'octobre', 'novembre', 'décembre')
    days = {}
    date = start.date()
    while date <= end.date():
        key = date.isoformat()
        days[key] = {'date': key, 'label': f'{date.day} {months[date.month - 1]} {date.year}',
                     'count': 0, 'first_time': '', 'last_time': '', 'examples': []}
        date += timedelta(days=1)
    for line, date in dated:
        row = days[date.date().isoformat()]
        time = date.strftime('%H:%M:%S')
        if not row['count']:
            row['first_time'] = time
        row['last_time'] = time
        row['count'] += 1
        row['examples'].append({'line': line, 'time_str': time,
                               'display_time_str': date.strftime('%d/%m/%Y à %H:%M:%S')})
        del row['examples'][:-10]
    metrics['daily'] = list(days.values())
    metrics['requests_start'] = dated[0][1].strftime('%d/%m/%Y à %H:%M:%S')
    metrics['requests_end'] = dated[-1][1].strftime('%d/%m/%Y à %H:%M:%S')


def drain_metrics(occurrences):
    ordered = sorted(occurrences, key=lambda item: (item[1], item[0]))
    result = {'total': len(ordered)}
    for name, seconds in (('hour', 3600), ('day', 86400)):
        left = 0
        best_left, best_right = 0, -1
        for right, item in enumerate(ordered):
            while item[1] - ordered[left][1] > seconds:
                left += 1
            if right - left > best_right - best_left:
                best_left, best_right = left, right
        result[name] = {'count': best_right - best_left + 1,
                        'first_line': ordered[best_left][0] if ordered else 0,
                        'last_line': ordered[best_right][0] if ordered else 0,
                        'start': ordered[best_left][2] if ordered else '',
                        'end': ordered[best_right][2] if ordered else ''}
    result['critical'] = drain_is_critical(result)
    result['reinforced'] = False
    return result


def drain_metric_text(metrics):
    total = metrics.get('total', 0)
    days = metrics.get('trace', {}).get('days')
    return (f"{total} demande{'s' if total != 1 else ''} sur {days} jour{'s' if days != 1 else ''} de trace"
            if days else f"{total} demande{'s' if total != 1 else ''} · Dates indisponibles")


def drain_period_text(metrics):
    period = metrics.get('trace', {})
    return (f"Trace analysée du {period['start']} au {period['end']}" if period.get('available') else
            'Dates indisponibles ; rechargez la trace pour retrouver le calendrier.')


def drain_is_critical(metrics):
    return int((metrics or {}).get('day', {}).get('count', 0)) >= 10


def normalize_robot_incidents(incidents):
    """Recalcule les anciens caches sans reutiliser leurs indicateurs de criticite."""
    result = []
    for incident in incidents:
        if incident.code == 'DemVidageComplet':
            metrics = dict(incident.metrics)
            critical = drain_is_critical(metrics)
            metrics.update(critical=critical, reinforced=False)
            incident = replace(incident, metrics=metrics, severity='error' if critical else 'info',
                               summary=drain_metric_text(metrics))
        result.append(incident)
    return result


def t5_priority_score(code, severity, count, metrics=None):
    base = {'error': 500, 'warning': 190, 'info': 80}.get(severity, 0)
    if code == 'T5_STALE_UNMEASURED_BOX':
        return base + 120 + min(count, 60)
    if code == 'DemVidageComplet':
        metrics = metrics or {}
        critical = drain_is_critical(metrics)
        return ((500 if critical else 80) + (140 if critical else 0)
                + min(int(metrics.get('day', {}).get('count', 0)), 60))
    return None
