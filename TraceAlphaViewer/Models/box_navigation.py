"""Index de contexte et des boîtes construit pendant l'écriture des frames."""
from array import array
from bisect import bisect_right
from collections import defaultdict
from math import isfinite
from uuid import uuid4
import re


_STAGES = {'EA': 0, 'T3': 1, 'T4': 2, 'T5': 3}
_ID_IN_LABEL = re.compile(r'\b(idA|idB|Nboite)\s*[:=]?\s*(\d+)\b', re.I)


def explicit_box_ids(text):
    found = defaultdict(set)
    for kind, value in _ID_IN_LABEL.findall(text or ''):
        found['id_alpha' if kind.lower() == 'ida' else 'id_b'].add(int(value))
    return {kind: next(iter(values)) for kind, values in found.items() if len(values) == 1}


def _technical(reference):
    return reference if reference and reference.startswith(('ALPHA-INC-', 'ALPHA-DET-', 'ALPHA-DIF-', 'ALPHA-RTF-')) else ''


def box_signature(stage, box):
    ref = _technical(box.source_ref) or _technical(box.barcode)
    return stage, box.id_alpha, box.id_b, box.t5_transfer_id, ref


def _keys(signature):
    return tuple((kind, value) for kind, value in enumerate(signature[1:], 1) if value)


def _compatible(previous, current):
    return all(not left or not right or left == right for left, right in zip(previous[1:4], current[1:4]))


def _restart(frame):
    for row in frame.raw_lines:
        if 'version logiciel VBalpha:' in (row[1] if isinstance(row, tuple) and len(row) >= 2 else str(row)):
            return True
    return False


def playback_discontinuity(start, end):
    delta = end.timestamp - start.timestamp
    return not isfinite(delta) or delta < -2 or delta > 120 or _restart(end)


class BoxNavigationBuilder:
    def __init__(self, sources):
        self.source_starts = [row['first_line'] for row in sources]
        self.times = array('d')
        self.starts = []
        self.tracks = []
        self.identities = []
        self.aliases = defaultdict(set)
        self.previous = ()
        self.previous_signatures = ()
        self.previous_source = None
        self.previous_timestamp = None
        self.navigation_id = uuid4().hex

    def consume(self, frame, *, boxes_unchanged=False):
        index = len(self.times)
        source = bisect_right(self.source_starts, frame.line_num)
        timestamp = frame.timestamp
        delta = timestamp - self.previous_timestamp if self.previous_timestamp is not None else 0
        boundary = (not index or source != self.previous_source or not isfinite(delta)
                    or delta < -2 or delta > 120 or _restart(frame))
        self.previous_source, self.previous_timestamp = source, timestamp
        if not isfinite(timestamp):
            timestamp = 0.0
        self.times.append(timestamp if boundary else max(timestamp, self.times[-1]))
        if boundary:
            self.starts.append(index)
            for track, _ in self.previous:
                self.tracks[track][-1][1] = index - 1
            self.previous = self.previous_signatures = ()
        elif boxes_unchanged:
            return

        current_signatures = []
        for stage, box in (('EA', frame.box_in_EA), ('T3', frame.box_on_T3), ('T4', frame.box_on_T4)):
            if box:
                signature = box_signature(stage, box)
                if signature[1] or signature[2] or signature[3] or signature[4]:
                    current_signatures.append(signature)
        for box in frame.boxes_on_T5:
            signature = box_signature('T5', box)
            if signature[1] or signature[2] or signature[3] or signature[4]:
                current_signatures.append(signature)
        signatures = tuple(current_signatures)
        if signatures == self.previous_signatures:
            return

        old, current = defaultdict(list), defaultdict(list)
        for track, signature in self.previous:
            # La dernière image de l'intervalle est connue au changement d'état.
            self.tracks[track][-1][1] = index - 1
            for key in _keys(signature):
                old[key].append((track, signature))
        for position, signature in enumerate(signatures):
            for key in _keys(signature):
                current[key].append(position)
        used = set()
        next_boxes = []
        for position, signature in enumerate(signatures):
            track = None
            for kind, value in _keys(signature):
                key = kind, value
                if current[key] != [position]:
                    continue
                candidates = [i for i, previous in old[key] if i not in used
                              and _compatible(self.identities[i], signature)
                              and (kind < 4 or 0 <= _STAGES[signature[0]] - _STAGES[previous[0]] <= 1)]
                if len(candidates) == 1:
                    track = candidates[0]
                    break
            if track is None:
                track = len(self.tracks)
                self.tracks.append([])
                self.identities.append(signature)
            else:
                known = self.identities[track]
                self.identities[track] = (signature[0], *(a or b for a, b in zip(known[1:], signature[1:])))
            used.add(track)
            next_boxes.append((track, signature))
            spans = self.tracks[track]
            if spans and spans[-1][2] == signature:
                spans[-1][1] = index
            else:
                spans.append([index, index, signature])
                for key in _keys(signature):
                    self.aliases[key].add(track)
        self.previous_signatures, self.previous = signatures, tuple(next_boxes)

    def finish(self):
        last = len(self.times) - 1
        for track, _ in self.previous:
            self.tracks[track][-1][1] = last
        return self.times, self.starts, self.tracks, dict(self.aliases)


class BoxNavigation:
    def __init__(self, data, navigation_id):
        self.times, self.starts, self.tracks, self.aliases = data
        self.navigation_id = navigation_id

    def for_sample(self, sample, frames, *, box_example=False):
        line = sample.get('display_line') or sample['line']
        anchor = sample.get('display_frame_index')
        anchor = frames.frame_index_for_line(line) if anchor is None else anchor
        if not 0 <= anchor < len(self.times):
            return None
        values = [sample.get('id_alpha') or 0, sample.get('id_b') or 0]
        labelled = explicit_box_ids(sample.get('box'))
        values = [value or labelled.get(key, 0) for key, value in zip(('id_alpha', 'id_b'), values)]
        ref = (_technical(sample.get('source_ref')) or _technical(sample.get('reference'))
               or _technical(sample.get('barcode')))
        if not box_example and not any(values) and not ref and sample.get('display_frame_index') is None:
            return None
        region = bisect_right(self.starts, anchor) - 1
        lower = self.starts[region]
        upper = self.starts[region + 1] if region + 1 < len(self.starts) else len(self.times)
        preview = bisect_right(self.times, self.times[anchor] - 2, lower, anchor + 1) - 1
        selected = []
        for kind, value in ((1, values[0]), (2, values[1]), (4, ref)):
            if not value:
                continue
            candidates = []
            for track in self.aliases.get((kind, value), ()):
                spans = self.tracks[track]
                first, last = spans[0][0], spans[-1][1]
                if first < lower or last >= upper:
                    continue
                if any(not _compatible(span[2], ('', *values, 0)) for span in spans):
                    continue
                closest = min(last, max(first, anchor))
                if abs(self.times[anchor] - self.times[closest]) <= 120:
                    candidates.append(spans)
            containing = [spans for spans in candidates if spans[0][0] <= anchor <= spans[-1][1]]
            eligible = containing or candidates
            if len(eligible) == 1:
                selected = eligible[0]
            if eligible or kind == 1:
                # Une discordance d'IdA interdit le repli sur une référence.
                break
        return {'store': self.navigation_id, 'preview': max(lower, preview), 'anchor': anchor,
                'line': line, 'spans': selected}
