"""Qualification des passages à partir des événements locaux d'Alpha."""

from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from itertools import groupby
from operator import itemgetter
from pathlib import Path
from types import SimpleNamespace
import re

from Models.alpha_repasses import RepeatEvidence
from Models.camera_attempts import CB1Attempts, multiple_codes, scenarios
from Models.dimension_check import best_orientation_dimensions, measurement_orientation, orientation_category
from Models.identification_analysis import _RESULT, identification_cycles, unknown_reference, unknown_t3_recovery
from Models.occurrence_order import recent_proofs
from Models.robot_drain import _DRAIN_START, _LIST_END, _REMOVE, _t5_suffix_reason
from Models.t5_removal_analysis import _CONFIRMATION as _WIDTH_REMOVAL, _REASON as _WIDTH_REMOVAL_REASON
from Models.alpha_messages import TOO_CLOSE as _TOO_CLOSE
from Models.robot_trace import (
    ALPHA_CAMERA_SERIAL, ALPHA_MEASUREMENT, ALPHA_SERIAL_HISTORY, ALPHA_VALID_BOX, STAMP,
    clock_label, dated_rows, source_stat,
)


_CREATE = re.compile(r"Cr\S*ation de la boite '([^']*)'.*?\bIdA:(\d+)\b", re.I)
_WITHDRAWAL = re.compile(r'-suppression de la boite ID:(\d+)\b(?:\s+[XZ]\d+\s+(\S+))?', re.I)
_OTHER_REMOVAL = re.compile(r'(?:supp\. de T5 la boite Id:|Suppr\. la boite IdA:)(\d+)\b', re.I)
_CHANGE = re.compile(r'Change r\S*f derni\S* boite transf\S*.*?\bIdT5:(\d+)\)\s*.*?\s*->\s*(\S+)', re.I)
_MOTOR = re.compile(r'\b(M[RW]),12,([^\r\n]*?)\s+-->\s*(\S+)', re.I)
_CLEAR = 'Suppression de toutes les boites'
_T5_INIT = 'InitMachine: demande initialisation de T5'
_TOLERANCES = (3, 3, 5)  # Largeur, hauteur, longueur après correction éventuelle.
_TURNTABLE_SECONDS = 30
_DRAIN_SECONDS = 120
_REPLAY_SECONDS = 30 * 60
_CLOCK_REWIND_TICKS = 20  # Deux secondes en dixièmes.
_ESTIMATED = ('t5_validated', 'quarter_turn', 'fallback_dimensions')
_QUALIFIED = ('t5_validated', 'quarter_turn')


@dataclass(slots=True)
class _Passage:
    identity: int
    reference: str
    created: tuple
    segment: int
    validation: tuple | None = None
    measures: tuple | None = None
    measurement: tuple | None = None
    withdrawn: tuple | None = None
    pickup_seen: bool = False
    withdrawal_conflict: bool = False
    turned: tuple | None = None
    turn_issue: tuple | None = None
    changed: tuple | None = None
    removed: tuple | None = None
    width_removal: tuple | None = None
    too_close: tuple | None = None
    cleared: tuple | None = None
    evacuated: tuple | None = None
    drain: tuple | None = None
    serial: tuple | None = None
    replayed: tuple | None = None


def _product_reference(reference):
    reference = reference.upper()
    return bool(reference and reference != '-' and not reference.startswith('ALPHA-') and 'UNKNOW' not in reference)


def _within(first, last, seconds):
    return (first is not None and last is not None and
            (first // 10 == last // 10 or 0 <= last - first <= seconds * 10))


def _segmented_rows(rows):
    highest_tick = previous_epoch = None
    segment = 0
    for line, raw, tick, epoch in rows:
        current_tick = tick if tick is not None else _local_tick(raw, tick)
        if (epoch != previous_epoch or
                (highest_tick is not None and current_tick is not None and
                 highest_tick - current_tick > _CLOCK_REWIND_TICKS)):
            segment += 1
            highest_tick = None
        if current_tick is not None:
            highest_tick = current_tick if highest_tick is None else max(highest_tick, current_tick)
        previous_epoch = epoch
        yield line, raw, tick, segment


def _local_tick(raw, tick):
    if tick is None and (stamp := STAMP.match(raw)):
        day, hour, minute, second, tenth = map(int, stamp.groups())
        return ((day * 24 + hour) * 3600 + minute * 60 + second) * 10 + tenth
    return tick


def _collect(rows, repeated=None, pick_lines=None):
    passages = []
    active = {}
    logged_validation = set()
    withdrawals = deque()
    readings = {}
    history = previous_turn = previous_segment = None
    width_removal = None
    drain_line = drain_boxes = None
    drain_tick = None
    drained = {}

    for line, raw, tick, segment in _segmented_rows(rows):
        if segment != previous_segment:
            active.clear()
            withdrawals.clear()
            readings.clear()
            history = previous_turn = None
            width_removal = None
            previous_segment = segment
            drain_line = drain_boxes = None
            drained.clear()

        if pick_lines and line in pick_lines:
            passage = active.get(pick_lines[line])
            if passage:
                passage.pickup_seen = True
            continue

        if repeated is not None:
            repeated.observe(line, raw, tick, segment, active)

        local_tick = tick if tick is not None else _local_tick(raw, tick)
        if (drain_line and drain_tick is not None and local_tick is not None and
                not _within(drain_tick, local_tick, _DRAIN_SECONDS)):
            drain_line = drain_boxes = None
            drained.clear()

        if _CLEAR in raw or 'T5v:' in raw and _DRAIN_START.search(raw) or _T5_INIT in raw:
            if _CLEAR in raw:
                for passage in active.values():
                    passage.cleared = (line, tick)
                # Le vidage forme un bloc borné, même si la liste est déjà vide.
                if drain_line and drain_boxes is None:
                    drain_boxes = active.copy()
                else:
                    drain_line = drain_boxes = None
                    drained.clear()
                active.clear()
            else:
                drain_line = (line, tick) if _T5_INIT not in raw else None
                drain_tick = local_tick
                drain_boxes = None
                drained.clear()
            withdrawals.clear()
            history = previous_turn = None
            width_removal = None
            continue

        if 'ation de la boite' in raw and (match := _CREATE.search(raw)):
            width_removal = None
            identity = int(match[2])
            if any(row and row.identity == identity for _, row in withdrawals):
                withdrawals.clear()
            if previous_turn and previous_turn[0].identity == identity:
                previous_turn = None
            if drain_boxes is not None:
                drain_line = drain_boxes = None
                drained.clear()
            passage = _Passage(identity, match[1], (line, tick), segment)
            passages.append(passage)
            active[identity] = passage
        elif 'Historise Lot, SN' in raw and (match := ALPHA_SERIAL_HISTORY.search(raw)):
            history = (line, (match[1], match[2]))
        elif 'SN:' in raw and (match := ALPHA_CAMERA_SERIAL.search(raw)) and len(set(match[2])) > 2:
            readings[match[1], match[2]] = (line, tick)
        elif 'APRES-MESURE-LARG' in raw and (match := ALPHA_MEASUREMENT.search(raw)):
            passage = active.get(int(match[1]))
            if not passage or match[2] != passage.reference or not _product_reference(match[2]):
                continue
            values = tuple(map(int, match.groups()[2:]))
            passage.measures = (values[:3], values[3:]) if min(values) > 0 else None
            passage.measurement = (line, tick)
            if history and line - history[0] <= 8 and history[1][0] == match[2]:
                proof = readings.pop(history[1], None)
                if proof and _within(proof[1], tick, 300):
                    passage.serial = (history[1], proof[0])
                history = None
        elif 'liste des boites valides' in raw and (match := ALPHA_VALID_BOX.search(raw)):
            logged_validation.add(segment)
            passage = active.get(int(match[1]))
            if passage:
                passage.validation = (line, tick) if match[2] == passage.reference else None
        elif 'Change r' in raw and (match := _CHANGE.search(raw)):
            passage = active.get(int(match[1]))
            if passage and match[2] != passage.reference:
                passage.changed = (line, tick, match[2])
        elif '-suppression de la boite ID:' in raw and (match := _WITHDRAWAL.search(raw)):
            passage = active.pop(int(match[1]), None)
            if passage:
                references = {passage.reference}
                if passage.changed:
                    references.add(passage.changed[2])
                if match[2] and match[2] not in references:
                    passage.removed = (line, tick)
                    passage.withdrawal_conflict = True
                    passage = None
                else:
                    passage.withdrawn = (line, tick)
            previous_turn = None
            while withdrawals and not _within(withdrawals[0][0], local_tick, _TURNTABLE_SECONDS):
                withdrawals.popleft()
            withdrawals.append((local_tick, passage))
            if drain_boxes is not None:
                drain_line = drain_boxes = None
                drained.clear()
        elif 'la boite Id' in raw and (match := _OTHER_REMOVAL.search(raw)):
            passage = active.pop(int(match[1]), None)
            if passage:
                passage.removed = (line, tick)
            elif drain_boxes is not None and (removed := _REMOVE.search(raw)):
                passage = drain_boxes.get(int(removed[1]))
                if (passage and passage.identity not in drained and
                        removed[2] in (passage.reference, passage.changed[2] if passage.changed else None)):
                    drained[passage.identity] = (passage, (line, tick))
            withdrawals.clear()
        elif 'A DETRUIRE' in raw and (match := _TOO_CLOSE.search(raw)):
            if passage := active.get(int(match[2])):
                passage.too_close = (line, tick)
        elif 'largeur lue sur T5' in raw and _WIDTH_REMOVAL_REASON.search(raw):
            width_removal = (line, tick, local_tick)
        elif width_removal and 'Suppr.' in raw and (match := _WIDTH_REMOVAL.search(raw)):
            passage = active.get(int(match[1]))
            if (passage and match[1] == match[2] and 0 < line - width_removal[0] <= 5
                    and _within(width_removal[2], local_tick, 2)
                    and match[3] in (passage.reference, passage.changed[2] if passage.changed else None)):
                passage.width_removal = ((line, tick), width_removal[:2])
            width_removal = None
        elif drain_boxes is not None and 'liste des boites valides' in raw and (ended := _LIST_END.search(raw)):
            if int(ended[1]) == 0:
                for passage, proof in drained.values():
                    passage.evacuated, passage.drain = proof, drain_line
            drain_line = drain_boxes = None
            drained.clear()
        elif ',12,' in raw and (match := _MOTOR.search(raw)):
            while withdrawals and not _within(withdrawals[0][0], local_tick, _TURNTABLE_SECONDS):
                withdrawals.popleft()
            quarter = match[1].upper() == 'MR' and match[2].strip() == '1,20,800'
            motor_ok = match[3].casefold() == 'ok'
            if len(withdrawals) == 1 and withdrawals[0][1] and quarter:
                passage = withdrawals[0][1]
                if motor_ok:
                    passage.turned = (line, tick)
                    previous_turn = passage, local_tick
                else:
                    passage.turn_issue = (line, tick)
            elif previous_turn and (quarter or not motor_ok) and _within(previous_turn[1], local_tick, 5):
                previous_turn[0].turned = None
                previous_turn[0].turn_issue = (line, tick)
            if quarter or not motor_ok:
                withdrawals.clear()
    return passages, logged_validation


def _mark_replays(passages):
    previous = {}
    for passage in passages:
        if not passage.serial:
            continue
        serial, reading_line = passage.serial
        key = (passage.segment, serial)
        older = previous.get(key)
        if (older and older.withdrawn and older.withdrawn[0] < min(passage.created[0], reading_line)
                and _within(older.withdrawn[1], passage.created[1], _REPLAY_SECONDS)):
            older.replayed = passage.created
        previous[key] = passage


def _conforming(measured, expected):
    return all(abs(value - target) <= tolerance
               for value, target, tolerance in zip(measured, expected, _TOLERANCES))


def _decision(passage, fallback):
    if passage.withdrawn is None:
        return 'withdrawal_unseen', passage.measurement or passage.created
    if passage.changed or not _product_reference(passage.reference):
        return 'reference_unconfirmed', passage.changed[:2] if passage.changed else passage.withdrawn
    if passage.validation:
        reason = 't5_validated'
    elif passage.measures:
        measured, expected = passage.measures
        direct = _conforming(measured, expected)
        if (passage.turned and not direct
                and _conforming((measured[2], measured[1], measured[0]), expected)):
            reason = 'quarter_turn'
        elif fallback and direct:
            reason = 'fallback_dimensions'
        else:
            reason = 'dimensions_outside' if fallback else 'validation_unseen'
    else:
        reason = 'measurement_unavailable' if fallback else 'validation_unseen'
    if passage.replayed and reason in _ESTIMATED:
        reason = 'replayed'
    return reason, passage.withdrawn


def _identification_rows(rows, clocks, reads, attempts=None):
    previous, state = None, None
    for line, raw, tick, _ in rows:
        if attempts is not None:
            attempts.feed(line, raw, tick)
        if 'CB1:' in raw or 'CB2:' in raw or 'manque la DP' in raw:
            clocks[line] = tick
            if '-->' in raw and (result := _RESULT.search(raw)) and _product_reference(result[2]):
                reads[line] = result[2]
        local_tick = tick if tick is not None else _local_tick(raw, tick)
        if state is None or local_tick != previous:
            state = SimpleNamespace(timestamp=(local_tick or 0) / 10, timestamp_str='')
            previous = local_tick
        yield line, raw, state


def _identify_passages(path, attempt_output=None):
    identified, unlinked, clocks, reads = {}, [], {}, {}
    rows = _segmented_rows(dated_rows(path, native_only=True))
    for _, segment in groupby(rows, key=itemgetter(3)):
        attempts = CB1Attempts() if attempt_output is not None else None
        for cycle in identification_cycles(_identification_rows(segment, clocks, reads, attempts)):
            if cycle.creation is None:
                unlinked.append(cycle)
            else:
                identified[cycle.creation[0], cycle.id_alpha, cycle.creation[1]] = cycle
        if attempts is not None:
            attempts.finish()
            attempt_output.extend(attempts.attempts)
    return identified, unlinked, clocks, reads


def _camera_result(passage, cycle, reads):
    if (cycle is not None and not cycle.refusals and not cycle.dp_final and
            cycle.result_line < passage.created[0] and reads.get(cycle.result_line) == passage.reference):
        return cycle.result_line
    return None


def _qualified_decision(passage, read_line):
    proof = passage.withdrawn or passage.evacuated or passage.removed or passage.cleared or passage.created
    if passage.changed or not _product_reference(passage.reference):
        if passage.withdrawn:
            return 'reference_unconfirmed', passage.changed[:2] if passage.changed else proof
        return 'withdrawal_unseen', proof
    if not read_line:
        return 'camera_unconfirmed', proof
    if not passage.measures:
        return 'measurement_unavailable', passage.measurement or proof
    measured, expected = passage.measures
    direct = _conforming(measured, expected)
    rotated = not direct and _conforming((measured[2], measured[1], measured[0]), expected)
    if not (direct or rotated):
        return 'dimensions_outside', passage.measurement
    if not passage.validation or passage.validation[0] <= passage.measurement[0]:
        return 'validation_unseen', proof
    if direct:
        if passage.withdrawn:
            return 't5_validated', passage.withdrawn
        return 'ready_without_pick', proof if proof != passage.created else passage.validation
    if passage.withdrawn and passage.turned:
        return 'quarter_turn', passage.turned
    return 'turntable_unconfirmed', passage.turn_issue or proof


def _camera_issue(cycle, reference, attempt=None):
    if cycle is None:
        return None
    refusals = [row for row in cycle.refusals if cycle.creation is None or row['technical_reference'] == reference]
    if refusals:
        proof = max(refusals, key=lambda row: row['line'])
        return ('non_alphatisable' if proof['reason'] == 'non_alphatisable' else 'creation_refused', proof['line'])
    if cycle.dp_final:
        return 'missing_expiration', max(row['line'] for row in cycle.dp_final)
    if not unknown_reference(reference) or not cycle.unknown_readers or not cycle.result_line:
        return None
    if cycle.creation and ('unknow' not in cycle.creation[4].lower() or cycle.result_line > cycle.creation[0]):
        return None
    if unknown_t3_recovery(cycle):
        return 'unknown_t3_recovery', cycle.result_line
    if multiple_codes(attempt):
        return 'camera_multiple_cb1', cycle.result_line
    reader = '_'.join(sorted(cycle.unknown_readers)).lower()
    return f'camera_unknown_{reader}', cycle.result_line


def _final_unknown_cb1_cb2(cycle):
    # Même population que le compteur caméra : création UNKNOWN après les deux lecteurs.
    return (cycle is not None and cycle.creation is not None
            and {'CB1', 'CB2'} <= cycle.unknown_readers
            and unknown_reference(cycle.creation[1]) and 'unknow' in cycle.creation[4].lower()
            and not cycle.refusals and not cycle.dp_final and not unknown_t3_recovery(cycle))


def _orientation_detail(passage, line):
    if not passage.measures or passage.measurement[0] > line:
        return ''
    measured, expected = passage.measures
    state = measurement_orientation(measured, expected)
    if state != 'orientation':
        return 'orientation_uncertain' if state == 'orientation_uncertain' else ''
    matches = best_orientation_dimensions(measured, expected)
    if len(matches) == 1 and len(set(expected)) == 3:
        width, height, length = expected
        if matches[0]['dimensions'] == [width, length, height]:
            return 'upright_rotation'
    return orientation_category(measured, expected, matches)


def _passage_detail(passage, reason, proof, camera_issue):
    if reason == 'unknown_cb1_cb2':
        return ('unknown_withdrawn' if passage.withdrawn else 'unknown_withdrawal_unseen'), passage.created
    if reason == 'ready_without_pick':
        if passage.evacuated:
            return 'ready_evacuated', proof
        if passage.cleared:
            return 'ready_cleared', proof
        if passage.removed:
            return 'ready_removed', proof
        return 'ready_waiting', proof
    if reason in ('camera_unconfirmed', 'turntable_unconfirmed'):
        return reason, proof
    if reason == 'replayed':
        if passage.validation:
            return 'replay_after_validation', proof
        if passage.turned and not _conforming(*passage.measures):
            return 'replay_after_turn', proof
        return 'replay_after_measurements', proof
    if reason in ('validation_unseen', 'dimensions_outside', 'measurement_unavailable'):
        if not passage.measures:
            return ('measurements_invalid' if passage.measurement else 'measurements_unseen'), proof
        if orientation := _orientation_detail(passage, proof[0]):
            return orientation, passage.measurement
        if reason == 'dimensions_outside':
            measured, expected = passage.measures
            axes = [axis for axis, value, target, tolerance in zip(('width', 'height', 'length'), measured,
                                                                  expected, _TOLERANCES)
                    if abs(value - target) > tolerance]
            return ('outside_' + axes[0] if len(axes) == 1 else 'outside_multiple'), passage.measurement
        return 'measured_without_validation', proof

    assignment = passage.changed or (*passage.created, passage.reference)
    suffix = _t5_suffix_reason(assignment[2])
    if suffix == 't5_inconsistent_dimensions' and (orientation := _orientation_detail(passage, assignment[0])):
        return orientation, passage.measurement
    if suffix:
        return suffix, assignment[:2]
    if reason == 'reference_unconfirmed' and passage.changed:
        return ('product_code_changed' if _product_reference(assignment[2]) else 'technical_code_assigned'), assignment[:2]
    if camera_issue:
        return camera_issue[0], passage.created
    if reason == 'reference_unconfirmed':
        return ('product_code_missing' if passage.reference in ('', '-') else 'created_with_technical_code'), passage.created
    if passage.removed:
        return 't5_removal_logged', passage.removed
    if passage.cleared:
        return 't5_clear_logged', passage.cleared
    if passage.validation:
        return 'valid_box_without_withdrawal', passage.validation
    return 't5_without_followup', proof


def _unlinked_detail(cycle, attempt=None):
    if issue := _camera_issue(cycle, cycle.reference, attempt):
        return issue
    if _product_reference(cycle.reference) and cycle.result_line:
        return 'read_without_t5', cycle.result_line
    line = max(cycle.first_line, cycle.result_line, *cycle.reader_last_lines.values())
    if cycle.id_b:
        return 'id_b_without_t5', line
    return 'trace_upstream_only', line


def _occurrence(name, offset, proof, **fields):
    line, tick = proof
    return dict(line=line + offset, source_line=line, file=name, time_str=clock_label(tick), **fields)


def _passage_occurrence(passage, proof, name, offset, *, camera=None, repeat=None, steps=(), t5_reason=''):
    sample = _occurrence(name, offset, proof, id_alpha=passage.identity, reference=passage.reference)
    if passage.changed:
        sample['final_reference'] = passage.changed[2]
        if _product_reference(passage.reference):
            sample['original_cip'] = passage.reference
    if t5_reason:
        sample['t5_reason'] = t5_reason
    steps = ((passage.changed, 'Changement de référence'), (passage.removed, 'Suppression T5'),
             (passage.cleared, 'Effacement de T5'), *steps)
    if camera:
        steps += ((camera, 'Identification caméra'),)
    proofs = {row[0]: (row[:2], label) for row, label in steps if row and row[0] != proof[0]}
    if repeat:
        sample['repeat_unknown'] = True
        if repeat['threshold'] is not None:
            sample['repeat_threshold'] = repeat['threshold']
        proofs.update({line: ((line, tick), label) for line, tick, label in repeat['proofs'] if line != proof[0]})
    if proofs:
        sample['proofs'] = [_occurrence(name, offset, row, label=label)
                            for row, label in (proofs[key] for key in sorted(proofs))]
    return sample


def _before_pick_occurrence(passage, reason, issue, camera, repeat, name, offset, qualification=None):
    steps = ((passage.validation, 'Validation T5'), (passage.drain, 'Début du vidage'))
    if passage.evacuated:
        group, proof = 'drain', passage.evacuated
        detail = 'ready_at_drain' if reason == 'ready_without_pick' else 'other_at_drain'
    elif passage.withdrawal_conflict:
        group, detail, proof = 'uncertain', 'withdrawal_conflict', passage.removed
    elif passage.width_removal:
        group, detail = 'individual', 'width_under_2_removal'
        proof, width_proof = passage.width_removal
        steps += ((width_proof, 'Largeur inférieure à 2 mm et C9 inactif'),)
    elif passage.removed:
        group, proof = 'individual', passage.removed
        reference = passage.changed[2] if passage.changed else passage.reference
        detail = _t5_suffix_reason(reference) or (issue[0] if issue else
                                                   'removed_too_close' if passage.too_close else 'removal_reason_unknown')
        steps += ((passage.too_close, 'Boîte trop proche'),)
    elif passage.cleared:
        group, detail, proof = 'uncertain', 't5_clear_logged', passage.cleared
    else:
        group, detail, proof = 'uncertain', 'cycle_end_unseen', passage.validation or passage.measurement or passage.created
    if qualification:
        qualification_detail, qualification_proof = qualification
        if qualification_detail != detail:
            steps = ((qualification_proof, 'Motif de non-qualification'), *steps)
    sample = _passage_occurrence(passage, proof, name, offset, camera=camera, repeat=repeat, steps=steps)
    if qualification:
        sample.update(qualification_reason=reason, qualification_detail=qualification_detail)
    return group, detail, sample


def _group_occurrences(groups):
    return {key: {reason: dict(count=len(rows), occurrences=recent_proofs(rows))
                  for reason, rows in reasons.items()} for key, reasons in groups.items()}


def _analyze_passages(sources, total, *, qualified, pick_sources=None):
    counts = Counter()
    details = defaultdict(lambda: defaultdict(list))
    unlinked = defaultdict(list)
    before_pick = defaultdict(lambda: defaultdict(list))
    before_unlinked = []
    camera_scenarios = defaultdict(list)
    qualification = pick_sources is None
    anchors = {(row['filepath'], row['line_offset']): row for row in pick_sources or ()}
    complete_identification = True
    passages_without_validation_log = analyzed_sources = observed = withdrawn_outside = 0
    unavailable = []
    included = _QUALIFIED if qualified else _ESTIMATED
    for source in sources:
        path = Path(source['filepath'])
        name = source.get('name') or path.name
        offset = source.get('line_offset', 0)
        try:
            before = source_stat(path)
            if before != source.get('source_stat', before):
                unavailable.append(name)
                continue
            anchor = anchors.get((str(path.resolve()), offset)) if anchors else None
            if anchor and tuple(anchor['source_stat']) != before:
                unavailable.append(name)
                continue
            pick_lines = dict(anchor['lines']) if anchor else {}
            repeated = RepeatEvidence() if qualified else None
            passages, logged_validation = _collect(
                dated_rows(path, native_only=True, native_exceptions=pick_lines), repeated, pick_lines)
            identified, uncreated, clocks, reads = {}, [], {}, {}
            camera_attempts = []
            if qualified or len(passages) < total or any(not _product_reference(box.reference) for box in passages):
                identified, uncreated, clocks, reads = _identify_passages(path, camera_attempts)
            if source_stat(path) != before:
                unavailable.append(name)
                continue
        except OSError:
            unavailable.append(name)
            continue
        analyzed_sources += 1
        attempts_by_result = {row['result'][0]: row for row in camera_attempts if row['result']}
        owners_by_result = defaultdict(list)
        for owner in identified.values():
            owners_by_result[owner.result_line].append(owner)
        for attempt in camera_attempts:
            for scenario, anchor, proofs in scenarios(attempt):
                fields = dict(reference=attempt['reference'], reader='CB1',
                              attempt_start_line=attempt['start'][0] + offset)
                # Le résultat exact est une preuve de rattachement ; les anciens
                # essais sans ce résultat restent navigables par leur ligne seule.
                owners = owners_by_result.get(attempt['result'][0], []) if attempt['result'] else []
                if len(owners) == 1:
                    fields['id_alpha'] = owners[0].id_alpha
                sample = _occurrence(name, offset, anchor, **fields)
                sample['proofs'] = [_occurrence(name, offset, proof, label=label)
                                    for proof, label in proofs if proof and proof[0] != anchor[0]]
                sample['proofs'].sort(key=lambda row: row['source_line'])
                camera_scenarios[scenario].append(sample)
        observed += len(passages)
        if not qualified:
            _mark_replays(passages)
        complete_identification &= identified.keys() == {
            (passage.created[0], passage.identity, passage.reference) for passage in passages}
        for cycle in uncreated:
            attempt = attempts_by_result.get(cycle.result_line)
            detail, line = _unlinked_detail(cycle, attempt)
            sample = _occurrence(name, offset, (line, clocks.get(line)), id_b=cycle.id_b, reference=cycle.reference)
            if detail == 'camera_multiple_cb1':
                _, anchor, proofs = next(scenarios(attempt))
                sample['proofs'] = [_occurrence(name, offset, proof, label=label)
                                    for proof, label in (*proofs, (anchor, 'Rejet de références différentes'))
                                    if proof and proof[0] != line]
                sample['proofs'].sort(key=lambda row: row['source_line'])
            unlinked[detail].append(sample)
            if qualified:
                refused = (detail in ('creation_refused', 'non_alphatisable', 'missing_expiration')
                           and not (_product_reference(cycle.reference) and cycle.result_line > line))
                before_unlinked.append(('individual' if refused else 'uncertain', detail, sample.copy()))
        for passage in passages:
            fallback = passage.segment not in logged_validation
            passages_without_validation_log += fallback
            cycle = identified.get((passage.created[0], passage.identity, passage.reference))
            read_line = _camera_result(passage, cycle, reads) if qualified else None
            if qualified and _final_unknown_cb1_cb2(cycle):
                reason, proof = 'unknown_cb1_cb2', passage.created
            else:
                reason, proof = (_qualified_decision(passage, read_line) if qualified else _decision(passage, fallback))
            attempt = attempts_by_result.get(cycle.result_line) if cycle else None
            issue = _camera_issue(cycle, passage.reference, attempt) if not _product_reference(passage.reference) else None
            repeat = repeated.results.get(passage.created[0]) if repeated else None
            if qualification and reason not in included:
                detail, proof = _passage_detail(passage, reason, proof, issue)
                if qualified and detail == 't5_repeat_unknown' and issue and issue[0].startswith('camera_unknown_'):
                    detail, proof = issue[0], passage.created
            if qualified and not (passage.withdrawn or passage.pickup_seen):
                camera_line = read_line or (issue[1] if issue else None)
                camera = (camera_line, clocks.get(camera_line)) if camera_line else None
                context = (detail, proof) if qualification and reason not in included else None
                group, end_detail, sample = _before_pick_occurrence(
                    passage, reason, issue, camera, repeat, name, offset, context)
                before_pick[group][end_detail].append(sample)
            if not qualification:
                continue
            counts[reason] += 1
            if reason in included:
                continue
            steps = ((passage.replayed, 'Passage suivant'),)
            if qualified:
                steps += ((passage.validation, 'Validation T5'), (passage.drain, 'Début du vidage'),
                          (passage.withdrawn, 'Retrait individuel de T5'))
            t5_reason = ''
            if reason == 'unknown_cb1_cb2':
                reference = passage.changed[2] if passage.changed else passage.reference
                t5_reason = _t5_suffix_reason(reference)
            camera_line = read_line or (issue[1] if issue and (detail == issue[0] or reason == 'unknown_cb1_cb2') else None)
            camera = (camera_line, clocks.get(camera_line)) if camera_line else None
            sample = _passage_occurrence(
                passage, proof, name, offset, camera=camera, repeat=repeat, steps=steps, t5_reason=t5_reason)
            if detail == 'camera_multiple_cb1' and attempt:
                extra = [row for key, _, rows in scenarios(attempt) if key == detail for row in rows]
                extra.append((attempt['multiple'], 'Plusieurs références différentes lues sur CB1'))
                sample.setdefault('proofs', []).extend(
                    _occurrence(name, offset, row, label=label) for row, label in extra
                    if row and row[0] != proof[0] and row[0] not in {
                        old['source_line'] for old in sample.get('proofs', [])})
                sample['proofs'].sort(key=lambda row: row['source_line'])
            if qualified and passage.withdrawn:
                sample['withdrawal_confirmed'] = True
                withdrawn_outside += 1
            details[reason][detail].append(sample)
    missing = max(0, total - observed)
    unlinked_complete = (complete_identification and not unavailable
                         and sum(map(len, unlinked.values())) == missing)
    available = 0 < observed <= total
    before_summary = {}
    if qualified:
        if unlinked_complete:
            for group, reason, sample in before_unlinked:
                before_pick[group][reason].append(sample)
        groups = _group_occurrences(before_pick)
        if missing and not unlinked_complete and not unavailable:
            groups.setdefault('uncertain', {})['unlinked_unattributed'] = dict(count=missing, occurrences=[])
        group_counts = {key: sum(row['count'] for row in entries.values()) for key, entries in groups.items()}
        before_summary = dict(available=available or (total > 0 and unlinked_complete),
                              count=sum(group_counts.values()), reasons=group_counts,
                              details=groups, unavailable_sources=unavailable)
        if not qualification:
            before_summary['camera_scenarios'] = {
                key: dict(count=len(rows), occurrences=recent_proofs(rows))
                for key, rows in camera_scenarios.items()}
            return {'before_robot_pick': before_summary}
    breakdown = _group_occurrences(details)
    if observed < total:
        counts['passage_unlinked'] = missing
        # L'écart global ne désigne des cycles précis que si leurs créations concordent.
        if unlinked_complete:
            breakdown['passage_unlinked'] = {detail: dict(count=len(rows), occurrences=recent_proofs(rows))
                                              for detail, rows in unlinked.items()}
        else:
            breakdown['passage_unlinked'] = {'unlinked_unattributed': dict(count=missing, occurrences=[])}
    result = dict(version=3 if qualified else 2, count=sum(counts[key] for key in included), total=total,
                  available=available, observed=observed, analyzed_sources=analyzed_sources,
                  unavailable_sources=unavailable, reasons=dict(counts), details=breakdown)
    result['camera_scenarios'] = {key: dict(count=len(rows), occurrences=recent_proofs(rows))
                                  for key, rows in camera_scenarios.items()}
    if qualified:
        ready = breakdown.get('ready_without_pick', {})
        result.update(ready=counts['t5_validated'] + counts['ready_without_pick'],
                      ready_evacuated=ready.get('ready_evacuated', {}).get('count', 0),
                      ready_cleared=ready.get('ready_cleared', {}).get('count', 0),
                      quarter_turn_count=counts['quarter_turn'], withdrawn_outside=withdrawn_outside,
                      unvalidated_segments=passages_without_validation_log,
                      before_robot_pick=before_summary)
    else:
        result['fallback_passages'] = passages_without_validation_log
    return result


def qualify_alpha_picks(sources, total, *, pick_sources=None):
    """Analyse les passages locaux, avec les prises attestées en entrée du mode mixte."""
    return _analyze_passages(sources, total, qualified=True, pick_sources=pick_sources)


def estimate_alpha_storage(sources, total):
    """Conserve le calcul d'estimation des anciens rapports."""
    return _analyze_passages(sources, total, qualified=False)
