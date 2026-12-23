"""Incidents écrits en clair par VBalpha : lecteurs, contrôles T5, balance et logiciel HOST."""
from collections import Counter
import re

from Models.box_loops import (CLOSE, DIFFERENT, FLAT, NO_SHEET, ON_EDGE, OTHER, T5BoxTracker, loop_metrics, loop_values,
                              refusal_metrics)
from Models.diagnostic_knowledge import knowledge
from Models.t3_lost_boxes import LostBoxTracker
from Models.trace_calendar import observation_clock

HOST_REFUSED = 'HOST_REFUSED'
READER_SILENT = 'READER_SILENT'
T5_STOP_MISSING = 'T5_STOP_MISSING'
T5_TOO_CLOSE = 'T5_TOO_CLOSE'
T3_WEIGHT = 'T3_WEIGHT'
T3_LOST = 'T3_LOST'
BIN_FULL = 'BIN_FULL'
BOX_LOOP = 'BOX_LOOP'
DIMENSIONS_REFUSED = 'DIMENSIONS_REFUSED'
MESSAGE_CODES = {HOST_REFUSED, READER_SILENT, T5_STOP_MISSING, T5_TOO_CLOSE, T3_WEIGHT, T3_LOST, BIN_FULL, BOX_LOOP,
                 DIMENSIONS_REFUSED}

_GAP_SECONDS = 300
_SILENT_MINIMUM = 3
# Titre, zone, règle de connaissance et nombre d'alertes à partir duquel le constat devient une alerte.
SCENARIOS = {
    HOST_REFUSED: ('Boîtes refusées par le HOST', 'HOST', 'host_refused', 1),
    READER_SILENT: ('Lecteur de codes sans réponse', 'IDENTIF', 'reader_silent', 1),
    T5_STOP_MISSING: ('T5 — boîtes absentes à la butée', 'T5', 't5_stop_missing', 10),
    T5_TOO_CLOSE: ('T5 — boîtes supprimées, trop proches', 'T5', 't5_too_close', 10),
    T3_WEIGHT: ('T3 — balance chargée avant un transfert', 'T3', 't3_weight', 5),
    T3_LOST: ('Boîtes perdues sur T3', 'T3', 't3_lost', 5),
    BIN_FULL: ('Poubelle pleine trop longtemps', 'T5', 'bin_full', 5),
    BOX_LOOP: ('Boîtes qui tournent en boucle', 'T5', 'box_loop', 5),
    DIMENSIONS_REFUSED: ('Boîtes refusées, dimensions incohérentes', 'T5', 'dimensions_refused', 10),
}
# Une seule boîte suffit à occuper la machine lorsqu'elle revient autant de fois.
_LOOP_WARNING = 10
# Au-delà d'un passage sur dix, les boîtes en boucle freinent toute la rentrée.
_LOOP_ERROR = 50
_LOOP_KINDS = {ON_EDGE: 'probablement sur la tranche', FLAT: 'probablement tournée à plat',
               DIFFERENT: 'mesures différentes de la fiche', CLOSE: 'mesures proches de la fiche'}
_KINDS = {
    ON_EDGE: 'probablement sur la tranche, largeur et hauteur inversées',
    FLAT: 'probablement tournée à plat, longueur et largeur inversées',
    OTHER: 'autre sens possible',
    DIFFERENT: 'mesures différentes de la fiche',
    CLOSE: 'mesures proches de la fiche, à 3 mm près',
    NO_SHEET: 'fiche non relevée dans la trace',
}
_REFUSALS = {'Dinh': 'dimensions incohérentes', 'HDim': 'boîte trop large ou trop haute', 'Lz': 'boîte absente sous le laser',
             'LgMin': 'longueur trop courte', 'MqL': 'lot manquant', 'MqDP': 'péremption manquante'}
_SHOWN = 5

_DEMAND = re.compile(r'HOST dem\. autorisation \((\d+)x\s+(\S+)\s+(.*)\)\s+S[A-Z]\S*?@(.*)')
_BOXES = re.compile(r'IDboite\(s\) envoy\S+?:\s*([\d ]+)')
_STATUS = re.compile(r'REFUSEE \(statut:(\w+)')
_READER = re.compile(r'id(CB\d): Pas de r\S+ponse sur lecture version')
_STOP = re.compile(r'IdBdD:(\d+)\b.*?->\s*(\S+)\[Lz\]')
TOO_CLOSE = re.compile(r"A DETRUIRE' car trop pr\S+ \((\S*)\s.*?\bid=(\d+)\)")
_WEIGHT = re.compile(r'plus lourd que la derni\S+ fois.*?de\s+(-?\d+)(?:[.,](\d))?')


def _collect(line_states):
    """Un seul parcours. Les boîtes refusées portent l'IdA envoyé juste après le refus."""
    found = {code: [] for code in SCENARIOS}
    demand = refusal = None
    tracker, exits = LostBoxTracker(), T5BoxTracker()
    for index, (line, text, state) in enumerate(line_states):
        tracker.feed(index, line, text, state)
        exits.feed(index, line, text, state)
        if 'HOST' in text:
            if 'dem. autorisation' in text:
                demand, refusal = _DEMAND.search(text), None
            elif 'de rangement REFUSEE' in text:
                status = _STATUS.search(text)
                fields = demand[4].split('@') if demand else []
                refusal = {'reference': demand[2] if demand else '', 'label': demand[3].strip() if demand else '',
                           'order': fields[2] if len(fields) > 2 else '', 'status': status[1] if status else '',
                           'count': int(demand[1]) if demand else 1, 'ids': []}
                found[HOST_REFUSED].append((index, line, state, refusal))
                demand = None
            elif 'de rangement accept' in text:
                demand = refusal = None
            elif refusal is not None and (boxes := _BOXES.search(text)):
                refusal['ids'] = [int(value) for value in boxes[1].split()]
                refusal['count'] = len(refusal['ids']) or refusal['count']
                refusal = None
        elif 'sur lecture version' in text:
            if match := _READER.search(text):
                found[READER_SILENT].append((index, line, state, match[1]))
        elif '[Lz]' in text:
            if 'Change r' in text and (match := _STOP.search(text)):
                found[T5_STOP_MISSING].append((index, line, state, {'id': match[1], 'reference': match[2]}))
        elif 'A DETRUIRE' in text:
            if match := TOO_CLOSE.search(text):
                found[T5_TOO_CLOSE].append((index, line, state, {'id': match[2], 'reference': match[1]}))
        elif 'plus lourd que la derni' in text:
            match = _WEIGHT.search(text)
            found[T3_WEIGHT].append((index, line, state, f"{match[1]},{match[2] or 0} g" if match else ''))
        elif 'poubelle pleine activ' in text and 'depuis trop longtemps' in text:
            found[BIN_FULL].append((index, line, state, ''))
    found[T3_LOST], found[BOX_LOOP], found[DIMENSIONS_REFUSED] = tracker.rows, exits.passages, exits.refusals
    return found


def _dated(rows, clock):
    """Seules les lignes retenues demandent une date formatée."""
    result = []
    for index, line, state, value in rows:
        seconds = clock.times[index] if clock.times is not None else state.timestamp
        result.append({'line': line, 'time': seconds, 'value': value,
                       'time_str': clock.label(line, seconds, state.timestamp_str)})
    return result


def _episodes(rows):
    """Regroupe les répétitions rapprochées d'un même message."""
    result = []
    for row in rows:
        if result and 0 <= row['time'] - result[-1]['last']['time'] <= _GAP_SECONDS:
            result[-1].update(last=row, count=result[-1]['count'] + 1)
        else:
            result.append(dict(row, last=row, count=1))
    return result


def plural(count, singular, plural):
    return f'{count} {singular if count == 1 else plural}'


def host_metrics(rows):
    """Bilan commun à un fichier ou à plusieurs segments."""
    products, orders = Counter(), Counter()
    for row in rows:
        products[row['reference'], row['label']] += row['count']
        orders[row['order'] or 'non indiqué'] += row['count']
    return {'host_metrics_version': 1, 'box_count': sum(products.values()), 'refusals': rows,
            'products': [[reference, label, count] for (reference, label), count in products.most_common()],
            'orders': [[order, count] for order, count in orders.most_common()]}


def host_lines(metrics):
    orders = ', '.join(f'BL {order} ({count})' for order, count in metrics['orders'][:5])
    products = ', '.join(f'{label or reference} ({count})' for reference, label, count in metrics['products'][:5])
    more = len(metrics['products']) - 5
    return [f'Livraisons concernées : {orders}.',
            f"Produits : {products}{' et ' + plural(more, 'autre', 'autres') if more > 0 else ''}."]


def lost_metrics(rows):
    """Bilan commun à un fichier ou à plusieurs segments."""
    products = Counter((row['origin']['reference'], row['origin']['label']) for row in rows
                       if row['origin'] and row['origin']['read'])
    return {'t3_lost_version': 1, 'box_count': len(rows), 'boxes': rows,
            'read_count': sum(products.values()), 'reread_count': sum(bool(row['reread']) for row in rows),
            'products': [[reference, label, count] for (reference, label), count in products.most_common()]}


def lost_lines(metrics):
    count, read, reread = metrics['box_count'], metrics['read_count'], metrics['reread_count']
    lines = [f"{read} sur {count} {'avait' if read == 1 else 'avaient'} déjà un produit identifié avant d’être "
             f"{'perdue' if read == 1 else 'perdues'} : ce n’est pas un défaut des caméras."] if read else []
    if reread:
        lines.append(f"{plural(reread, 'boîte relue', 'boîtes relues')} ensuite par CB2.")
    if products := metrics['products']:
        shown = ', '.join(f'{label or reference} ({count})' for reference, label, count in products[:5])
        more = len(products) - 5
        lines.append(f"Produits d’origine probables : {shown}"
                     f"{' et ' + plural(more, 'autre', 'autres') if more > 0 else ''}.")
    return lines


def _millimetres(size):
    return ' × '.join(map(str, size)) + ' mm'


def _grams(weight):
    return format(weight, '.1f').replace('.', ',').removesuffix(',0') + ' g'


def lost_detail(row):
    """Origine probable d'une boîte recréée, avec les mesures qui la soutiennent."""
    origin, facts = row['origin'], []
    if row['reread']:
        facts.append(f"relue par CB2 : {row['reread']}")
    if origin is None:
        facts.append(f"origine non établie, {_grams(row['weight'])} retrouvés sur la balance")
        text = ' · '.join(facts)
        return text[0].upper() + text[1:] + '.'
    if origin['read']:
        facts.append(f"origine probable : {origin['label'] or 'produit'} {origin['reference']}")
    else:
        facts.append(f"boîte déjà sans produit identifié ({origin['reference']})")
    facts.append(f"poids {_grams(origin['weight'])} avant, {_grams(row['weight'])} retrouvés")
    if row['size'] and all(row['size']):
        facts.append(f"mesurée {_millimetres(row['size'])}" +
                     (f", fiche {_millimetres(origin['sheet'])}" if origin['sheet'] else ''))
    text = ' · '.join(facts)
    return text[0].upper() + text[1:] + '.'


def _times(count):
    return f'{count} fois'


def _duration(seconds):
    hours, minutes = divmod(max(1, round(seconds / 60)), 60)
    return f'{hours} h {minutes:02}' if hours else f'{minutes} min'


def _loop_reason(box):
    """Pourquoi la boîte revient, d'après son motif le plus fréquent."""
    if not box['reasons']:
        return 'acceptée par l’Alpha à chaque passage, puis revenue'
    refused = sum(box['reasons'].values())
    if 2 * refused < box['count']:
        return f"acceptée par l’Alpha {_times(box['count'] - refused)}, puis revenue"
    reason, count = max(box['reasons'].items(), key=lambda item: item[1])
    text = f"refusée {_times(count)} : {_REFUSALS.get(reason, f'motif [{reason}]')}"
    if box['kinds'] and (kind := max(box['kinds'], key=box['kinds'].get)) in _LOOP_KINDS:
        text += f', {_LOOP_KINDS[kind]}'
    return text


def loop_lines(metrics):
    boxes, total = metrics['boxes'], metrics['passage_total']
    lines = [f"{box['label'] or box['reference']} : {box['count']} passages en {_duration(box['seconds'])}, {_loop_reason(box)}."
             for box in boxes[:_SHOWN]]
    if (more := len(boxes) - _SHOWN) > 0:
        lines.append(f"{plural(more, 'autre boîte', 'autres boîtes')} en boucle.")
    if total:
        share = 100 * metrics['passage_count'] / total
        lines.append(f"{'Cette boîte fait' if len(boxes) == 1 else 'Ces boîtes font'} {metrics['passage_count']} des {total} passages sur T5"
                     f"{f' ({share:.0f} %)' if share >= 1 else ''}.")
    return lines


def loop_detail(box):
    facts = [f"{box['count']} passages en {_duration(box['seconds'])}", _loop_reason(box), f"n° de série {box['serial']}"]
    if box['measured']:
        facts.append(f"mesurée {_millimetres(box['measured'])}" +
                     (f", fiche {_millimetres(box['sheet'])}" if box['sheet'] else ''))
    return ' · '.join(facts) + '.'


def refusal_lines(metrics):
    count = metrics['refusal_count']
    lines = [f"{metrics['kinds'][kind]} refus sur {count} : {text}." for kind, text in _KINDS.items() if metrics['kinds'].get(kind)]
    products = metrics['products']
    if products:
        top = products[0]
        if top['boxes'] == 1 and top['count'] >= _LOOP_WARNING:
            lines.append(f"{top['count']} refus viennent d’une seule boîte : {top['label'] or top['reference']}. "
                         'Voir « Boîtes qui tournent en boucle ».')
        shown = ', '.join(f"{row['label'] or row['reference']} ({plural(row['boxes'], 'boîte', 'boîtes')}, {row['count']} refus)"
                          for row in products[:_SHOWN])
        more = len(products) - _SHOWN
        lines.append(f"Produits : {shown}{' et ' + plural(more, 'autre', 'autres') if more > 0 else ''}.")
    lines += [f"Fiche à vérifier : {row['label'] or row['reference']}, {row['boxes']} boîtes différentes mesurées "
              f"{_millimetres(row['measured'])} environ, fiche {_millimetres(row['sheet'])}." for row in metrics['sheets'][:3]]
    return lines


def refusal_detail(row):
    return (f"{row['label'] or row['reference']} · mesurée {_millimetres(row['measured'])}" +
            (f", fiche {_millimetres(row['sheet'])}" if row['sheet'] else '') + f" · {_KINDS[row['kind']]}.")


def metric_text(code, count):
    return {
        HOST_REFUSED: plural(count, 'boîte refusée', 'boîtes refusées') + ' après la prise du robot',
        READER_SILENT: plural(count, 'demande', 'demandes') + ' sans réponse du lecteur',
        T5_STOP_MISSING: plural(count, 'boîte absente', 'boîtes absentes') + ' sous le laser à la butée',
        T5_TOO_CLOSE: plural(count, 'boîte marquée', 'boîtes marquées') + ' à détruire',
        T3_WEIGHT: plural(count, 'transfert', 'transferts') + ' avec un poids à vide trop élevé',
        T3_LOST: plural(count, 'boîte perdue sur T3, puis recréée', 'boîtes perdues sur T3, puis recréées') + ' sans identité',
        BIN_FULL: plural(count, 'épisode', 'épisodes') + ' de poubelle pleine',
        BOX_LOOP: plural(count, 'boîte revenue', 'boîtes revenues') + ' au moins 5 fois de suite sur T5',
        DIMENSIONS_REFUSED: f'{count} refus pour dimensions incohérentes',
    }[code]


def message_severity(group):
    """Gravité terrain sur toute la période, plusieurs segments compris."""
    count, code = int(group['occurrence_count']), group['code']
    if code == READER_SILENT:
        return 'error' if count >= 3 else 'warning'
    if code == BOX_LOOP:
        metrics = group['metrics']
        if metrics['passage_count'] >= max(_LOOP_ERROR, metrics['passage_total'] / 10):
            return 'error'
        if any(box['count'] >= _LOOP_WARNING for box in metrics['boxes']):
            return 'warning'
    return 'warning' if count >= SCENARIOS[code][3] else 'info'


def _incident(code, rows, examples, count, metrics=None, summary=''):
    from Models.diagnostic import DiagnosticIncident
    title, belt, rule_id, _ = SCENARIOS[code]
    rule = knowledge(rule_id)
    first, last = rows[0], rows[-1]
    return DiagnosticIncident(
        severity='error' if code == READER_SILENT else 'warning', title=title, belt=belt, code=code,
        first_line=first['line'], last_line=last['line'], start_time=first['time'], end_time=last['time'],
        start_time_str=first['time_str'], end_time_str=last['time_str'],
        count=count, summary=summary or metric_text(code, count) + '.', symptom=rule['symptom'],
        probable_causes=list(rule['causes']), checks=list(rule['checks']), confidence=rule['confidence'],
        event_lines=[row['line'] for row in examples], examples=examples, metrics=metrics or {})


def _example(row, detail, box='', barcode=''):
    return {'line': row['line'], 'time_str': row['time_str'], 'display_time_str': row['time_str'],
            'box': box, 'barcode': barcode, 'detail': detail, 'sources': {'message Alpha': row['line']}}


def build_host_incident(rows):
    metrics = host_metrics([row['value'] for row in rows])
    examples = [_example(row, ' · '.join((plural(value['count'], 'boîte refusée', 'boîtes refusées'),
                                          value['label'] or 'produit non indiqué',
                                          f"BL {value['order'] or 'non indiqué'}")),
                         ' '.join(f'IdA:{box}' for box in value['ids']), value['reference'])
                for row in rows for value in (row['value'],)]
    summary = ' '.join((metric_text(HOST_REFUSED, metrics['box_count']) + '.', *host_lines(metrics)))
    return _incident(HOST_REFUSED, rows, examples, metrics['box_count'], metrics, summary)


def _lost_incident(rows):
    metrics = lost_metrics([row['value'] for row in rows])
    examples = []
    for row in rows:
        value = row['value']
        example = _example(row, lost_detail(value), f"IdA:{value['box']}" if value['box'] else '',
                           value['references'][-1])
        if value['origin']:
            example['sources']['transfert EA→T3'] = value['origin'].pop('line')
        examples.append(example)
    return _incident(T3_LOST, rows, examples, len(rows), metrics,
                     ' '.join((metric_text(T3_LOST, len(rows)) + '.', *lost_lines(metrics))))


def _loop_incident(rows, clock):
    def seconds(row):
        return clock.times[row[0]] if clock.times is not None else row[2].timestamp

    values = loop_values(rows, seconds)
    if not values:
        return None
    examples, limits = [], []
    for value, first, last in values:
        start, end = _dated((first, last), clock)
        example = _example(end, loop_detail(value), f"IdA:{value['boxes'][-1]}", value['reference'])
        example['passages'] = value['count']
        example['sources'] = {'premier passage': start['line'], 'dernier passage': end['line']}
        examples.append(example)
        limits += start, end
    limits.sort(key=lambda row: row['line'])
    metrics = loop_metrics([value for value, _, _ in values], len(rows))
    incident = _incident(BOX_LOOP, limits, examples, len(metrics['boxes']), metrics,
                         ' '.join((metric_text(BOX_LOOP, len(metrics['boxes'])) + '.', *loop_lines(metrics))))
    incident.event_lines = [example['line'] for example in examples]
    return incident


def _refusal_incident(rows):
    metrics = refusal_metrics([row['value'] for row in rows])
    examples = [_example(row, refusal_detail(row['value']), f"IdA:{row['value']['box']}" if row['value']['box'] else '',
                         row['value']['reference']) for row in rows]
    return _incident(DIMENSIONS_REFUSED, rows, examples, len(rows), metrics,
                     ' '.join((metric_text(DIMENSIONS_REFUSED, len(rows)) + '.', *refusal_lines(metrics))))


def _episode_incidents(code, rows):
    for reader in sorted({row['value'] for row in rows}):
        selected = [row for row in rows if row['value'] == reader]
        if code == READER_SILENT and len(selected) < _SILENT_MINIMUM:
            continue
        episodes = _episodes(selected)
        examples = [_example(row, (f"{reader} · {plural(row['count'], 'demande', 'demandes')} sans réponse" if reader
                                   else 'Capteur de poubelle pleine activé trop longtemps') +
                             (f", jusqu’à {row['last']['time_str']}." if row['count'] > 1 else '.'))
                    for row in episodes]
        count = len(selected) if code == READER_SILENT else len(episodes)
        yield _incident(code, selected, examples, count, {'episode_count': len(episodes)},
                        f'{reader} · {metric_text(code, count)}.' if reader else '')


def build_message_incidents(line_states, origin=None):
    found = _collect(line_states)
    if not any(found.values()):
        return []
    clock = observation_clock(line_states, origin)
    incidents = []
    for code, rows in found.items():
        if not rows:
            continue
        if code == BOX_LOOP:
            if incident := _loop_incident(rows, clock):
                incidents.append(incident)
            continue
        rows = _dated(rows, clock)
        if code == HOST_REFUSED:
            incidents.append(build_host_incident(rows))
        elif code == T3_LOST:
            incidents.append(_lost_incident(rows))
        elif code == DIMENSIONS_REFUSED:
            incidents.append(_refusal_incident(rows))
        elif code in (READER_SILENT, BIN_FULL):
            incidents.extend(_episode_incidents(code, rows))
        else:
            detail = metric_text(code, 1).capitalize()
            examples = [_example(row, detail + (f" · {row['value']}." if isinstance(row['value'], str) and row['value'] else '.'),
                                 *((f"IdA:{row['value']['id']}", row['value']['reference'])
                                   if isinstance(row['value'], dict) else ()))
                        for row in rows]
            incidents.append(_incident(code, rows, examples, len(rows)))
    return incidents
