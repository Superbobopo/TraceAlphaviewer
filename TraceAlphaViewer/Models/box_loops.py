"""Boîtes qui reviennent sans cesse sur T5 et boîtes refusées pour leurs dimensions."""
from collections import Counter
import re
from statistics import median

from Models.dimension_check import DIMENSION_AXES, dimension_tolerance, measurement_orientation, orientation_category
from Models.robot_trace import ALPHA_MEASUREMENT

LOOP_PASSAGES = 5
_LOOP_GAP_SECONDS = 1800
_SHEET_BOXES = 3

_EXIT = re.compile(r'suppression de la boite ID:(\d+) \S+ (\S+) (.*?) lot:.*? sn:([A-Za-z0-9]{7,}) dp')
_REFUSED = re.compile(r'Dim\. incoh\S+ \(l=(\d+) L=(\d+) h=(\d+)\) (\d+)\s+(.*)')
_SUFFIX = re.compile(r'\[(\w+)\]$')

ON_EDGE, FLAT, OTHER, DIFFERENT, CLOSE, NO_SHEET = 'on_edge', 'flat_rotation', 'other', 'different', 'close', 'no_sheet'


def refusal_kind(measured, sheet):
    """Même règle d'orientation que la rubrique « Boîtes dans le mauvais sens »."""
    if not sheet or not all(sheet):
        return NO_SHEET
    state = measurement_orientation(tuple(measured), tuple(sheet))
    if state == 'orientation':
        return orientation_category(measured, sheet)
    if state == 'orientation_uncertain':
        return OTHER
    near = all(abs(a - b) <= dimension_tolerance(axis) for axis, a, b in zip(DIMENSION_AXES, measured, sheet))
    return CLOSE if near else DIFFERENT


class T5BoxTracker:
    """Un passage est un cycle T5 terminé, avec son IdA : une boîte relue sur place n'en crée pas."""

    def __init__(self):
        self.passages, self.refusals = [], []
        self._measures, self._refused = {}, {}
        self._last = None

    def feed(self, index, line, text, state):
        if 'APRES-MESURE-LARG' in text:
            if match := ALPHA_MEASUREMENT.search(text):
                values = [int(value) for value in match.groups()[2:]]
                self._last = int(match[1]), match[2], values[:3], values[3:]
                self._measures[self._last[0]] = self._last
        elif 'Dim. incoh' in text:
            if match := _REFUSED.search(text):
                self._refuse(index, line, state, match)
        elif 'suppression de la boite ID:' in text:
            if match := _EXIT.search(text):
                self._leave(index, line, state, match)
        elif 'OUVERTURE DE LA TRACE' in text or 'version logiciel VBalpha' in text:
            self._measures, self._refused, self._last = {}, {}, None

    def _refuse(self, index, line, state, match):
        width, length, height = (int(value) for value in match.groups()[:3])
        row = {'box': 0, 'reference': match[4], 'label': match[5].strip(), 'serial': '',
               'measured': [width, height, length], 'sheet': None}
        # Le message suit la mesure de la même boîte ; un écart de référence ou de dimensions l'en détache.
        if self._last and self._last[1:3] == (row['reference'], row['measured']):
            row.update(box=self._last[0], sheet=self._last[3] if all(self._last[3]) else None)
            self._refused[row['box']] = row
        row['kind'] = refusal_kind(row['measured'], row['sheet'])
        self.refusals.append((index, line, state, row))

    def _leave(self, index, line, state, match):
        box, final, serial = int(match[1]), match[2], match[4]
        measure, refusal = self._measures.pop(box, None), self._refused.pop(box, None)
        if refusal:
            refusal['serial'] = serial
        reference = next((value for value in (measure[1] if measure else '', final) if value.isdigit()), '')
        if not reference:
            return
        suffix = _SUFFIX.search(final)
        label = refusal['label'] if refusal else match[3].split('[', 1)[0].strip()
        self.passages.append((index, line, state, {
            'box': box, 'reference': reference, 'label': label, 'serial': serial,
            'reason': suffix[1] if suffix else '', 'kind': refusal['kind'] if refusal else '',
            'measured': measure[2] if measure else None, 'sheet': measure[3] if measure and all(measure[3]) else None}))


def _loops(passages, seconds):
    """Même produit et même numéro de série, revenus sur T5 à moins de 30 minutes d'écart."""
    active, loops = {}, []
    for row in passages:
        moment = seconds(row)
        key = row[3]['reference'], row[3]['serial']
        loop = active.get(key)
        if loop is None or not 0 <= moment - loop[-1][0] <= _LOOP_GAP_SECONDS:
            loop = active[key] = []
            loops.append(loop)
        loop.append((moment, row))
    return [loop for loop in loops if len(loop) >= LOOP_PASSAGES]


def loop_values(passages, seconds):
    """Une boucle par ligne : son bilan, sa première et sa dernière sortie de T5."""
    result = []
    for loop in _loops(passages, seconds):
        values = [row[3] for _, row in loop]
        reasons = Counter(value['reason'] for value in values if value['reason'])
        kinds = Counter(value['kind'] for value in values if value['kind'])
        usual = kinds.most_common(1)[0][0] if kinds else ''
        # Dernier passage du motif habituel : ses mesures illustrent la boucle.
        shown = next(value for value in reversed(values) if value['kind'] == usual)
        result.append(({
            'reference': shown['reference'], 'label': shown['label'], 'serial': shown['serial'], 'count': len(values),
            'seconds': round(loop[-1][0] - loop[0][0]), 'reasons': dict(reasons), 'kinds': dict(kinds),
            'measured': shown['measured'], 'sheet': shown['sheet'], 'boxes': [value['box'] for value in values]},
            loop[0][1], loop[-1][1]))
    return result


def loop_metrics(values, total):
    """Bilan commun à un fichier ou à plusieurs segments : une boîte ne compte qu'une fois."""
    boxes = {}
    for value in values:
        known = boxes.get(key := (value['reference'], value['serial']))
        if known is None:
            boxes[key] = dict(value)
            continue
        largest = max(known, value, key=lambda item: item['count'])
        boxes[key] = dict(largest, count=known['count'] + value['count'], seconds=known['seconds'] + value['seconds'],
                          reasons=dict(Counter(known['reasons']) + Counter(value['reasons'])),
                          kinds=dict(Counter(known['kinds']) + Counter(value['kinds'])),
                          boxes=known['boxes'] + value['boxes'])
    ordered = sorted(boxes.values(), key=lambda box: -box['count'])
    return {'box_loop_version': 1, 'boxes': ordered, 'passage_count': sum(box['count'] for box in ordered),
            'passage_total': total}


def refusal_metrics(rows):
    """Bilan commun à un fichier ou à plusieurs segments, par sens probable et par produit."""
    products = {}
    for row in rows:
        products.setdefault(row['reference'], []).append(row)
    summary, sheets = [], []
    for reference, items in products.items():
        # Sans numéro de série, chaque passage reste une boîte à part.
        boxes = {row['serial'] or f"{number}:{row['box']}" for number, row in enumerate(items)}
        summary.append({'reference': reference, 'label': items[-1]['label'], 'count': len(items), 'boxes': len(boxes)})
        different = [row for row in items if row['kind'] == DIFFERENT]
        serials = {row['serial'] for row in different if row['serial']}
        if len(serials) >= _SHEET_BOXES and 2 * len(different) >= len(items):
            sheets.append({'reference': reference, 'label': items[-1]['label'], 'boxes': len(serials),
                           'measured': [round(median(values)) for values in zip(*(row['measured'] for row in different))],
                           'sheet': different[-1]['sheet']})
    return {'dimension_refusal_version': 1, 'refusal_count': len(rows), 'refusals': rows,
            'kinds': dict(Counter(row['kind'] for row in rows)),
            'products': sorted(summary, key=lambda item: (-item['count'], item['reference'])),
            'sheets': sorted(sheets, key=lambda item: (-item['boxes'], item['reference']))}
