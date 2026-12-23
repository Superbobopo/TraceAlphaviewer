"""Fusion de la base de l'Alpha et des refus HOST dans les diagnostics tirés des traces."""
from collections import Counter
from datetime import datetime

from Models.alpha_database import T3_LOST_CODE
from Models.alpha_messages import (BOX_LOOP, DIMENSIONS_REFUSED, HOST_REFUSED, SCENARIOS, T3_LOST, build_host_incident,
                                   plural)
from Models.diagnostic_knowledge import knowledge

_DIMENSIONS = ('GLOBAL', 'T5_WIDTH', 'T4_LENGTH', 'T5_HEIGHT')
_RISE_COUNT, _RISE_RATIO, _RISE_DAYS, _RISES_SHOWN = 10, 3, 5, 3
_PRODUCTS = 3
_START_SECONDS = 120
CAMERA_MUTE = 'CAMERA_MUTE'
CAMERA_SETTING = 'CAMERA_CODE_SETTING'
_GENERIC = 'BASE-'

# Libellés d'un code VBalpha, au singulier puis au pluriel.
_LABELS = {
    '1': ('redémarrage de la carte', 'redémarrages de la carte'),
    '12': ('poids à vide trop élevé sur T3', 'poids à vide trop élevés sur T3'),
    '14': ('poids à vide de T3 non conforme', 'poids à vide de T3 non conformes'),
    '15': ('boîte absente de C6 après mesure', 'boîtes absentes de C6 après mesure'),
    '17': ('boîte coincée sur C4', 'boîtes coincées sur C4'),
    '19': ('réduction d’un lecteur à certaines caméras', 'réductions d’un lecteur à certaines caméras'),
    '23': ('demande sans réponse de CB1', 'demandes sans réponse de CB1'),
    '24': ('demande sans réponse de CB2', 'demandes sans réponse de CB2'),
    '25': ('code avec caractères interdits', 'codes avec caractères interdits'),
    '27': ('transfert T2 → EA en défaut', 'transferts T2 → EA en défaut'),
    '28': ('commande envoyée une seconde fois', 'commandes envoyées une seconde fois'),
    '29': ('commande restée sans réponse', 'commandes restées sans réponse'),
    '30': ('suivi T3 effacé, C5 libre', 'suivis T3 effacés, C5 libre'),
    '31': ('suivi T3 forcé, C5 occupé', 'suivis T3 forcés, C5 occupé'),
    '101': ('boîte trop large ou trop haute', 'boîtes trop larges ou trop hautes'),
    '103': ('boîte repassée trop de fois', 'boîtes repassées trop de fois'),
    '104': ('boîte non alphatisable', 'boîtes non alphatisables'),
    '105': ('boîte absente à la butée T5', 'boîtes absentes à la butée T5'),
    '106': ('boîte trop proche sur T5', 'boîtes trop proches sur T5'),
    '108': ('boîte retirée à l’ouverture d’une livraison', 'boîtes retirées à l’ouverture d’une livraison'),
    '109': ('boîte retirée en fin de livraison', 'boîtes retirées en fin de livraison'),
    '110': ('boîte retirée par le bouton manuel', 'boîtes retirées par le bouton manuel'),
    '111': ('boîte retirée à la demande du robot', 'boîtes retirées à la demande du robot'),
    '112': ('boîte retirée au vidage de la machine', 'boîtes retirées au vidage de la machine'),
    '115': ('boîte supprimée, largeur ou fiche invalide', 'boîtes supprimées, largeur ou fiche invalide'),
    '117': ('boîte de moins de 2 mm avec C9 actif', 'boîtes de moins de 2 mm avec C9 actif'),
    '118': ('boîte retirée, poubelle pleine', 'boîtes retirées, poubelle pleine'),
    '201': ('boîte avec plusieurs codes différents', 'boîtes avec plusieurs codes différents'),
    '203': ('boîte non lue par CB1 et CB2', 'boîtes non lues par CB1 et CB2'),
    '205': ('boîte sans date de péremption', 'boîtes sans date de péremption'),
    '206': ('boîte aux dimensions incohérentes', 'boîtes aux dimensions incohérentes'),
    '214': ('boîte de longueur trop courte', 'boîtes de longueur trop courte'),
    T3_LOST_CODE: ('boîte retrouvée sans identité sur T3 ou C5', 'boîtes retrouvées sans identité sur T3 ou C5'),
}
# Motif affiché sur une boîte. Les autres codes n'apprennent rien de plus que la trace.
_REASONS = {
    '101': 'trop large ou trop haute', '104': 'produit non alphatisable', '105': 'absente à la butée T5',
    '106': 'trop proche d’une autre boîte', '108': 'retirée à l’ouverture d’une livraison',
    '109': 'retirée en fin de livraison', '110': 'retirée par le bouton manuel', '111': 'retirée à la demande du robot',
    '112': 'retirée au vidage de la machine', '115': 'largeur ou fiche produit invalide', '117': 'largeur inférieure à 2 mm',
    '118': 'retirée, poubelle pleine', '201': 'plusieurs codes différents lus', '205': 'date de péremption manquante',
    '206': 'dimensions incohérentes', '214': 'longueur trop courte',
}
# Codes réunis par scénario, scénarios de la trace qui les portent, puis repli : code, titre, zone, fiche, seuil d'alerte.
_LINKS = (
    (('1',), ('ALPHA_CARD_RESET',), ('CARD_RESTARTED', 'Carte Alpha redémarrée', 'ALPHA', 'alpha_card_reset', 1)),
    (('12', '14'), ('T3_WEIGHT',), None),
    ((T3_LOST_CODE,), (T3_LOST,), None),
    (('15', '214'), ('C6',), ('T4_SHORT', 'T4 — longueur trop courte ou boîte non vue', 'T4', 't4_short', 10)),
    (('17',), ('T3:-43',), ('T3_BLOCKED', 'Boîte coincée sur C4', 'T3', 't3_error_minus_43_c4_stuck', 1)),
    (('19',), (), ('READER_REDUCED', 'Lecteur réduit à une partie de ses caméras', 'IDENTIF', 'reader_reduced', 1)),
    (('23', '24'), ('READER_SILENT',), None),
    (('25',), (), ('CODE_CHARACTERS', 'Codes refusés, caractères non autorisés', 'IDENTIF', 'code_characters', 10)),
    (('27',), ('T2:-87', 'T2:-88', 'T2-EA'), ('T2_TRANSFER', 'Transferts T2 → EA en défaut', 'T2', 't2_block_before_ea', 3)),
    (('28', '29'), ('MOTOR_COMM',), ('MOTOR_REPEATED', 'Commandes moteur répétées', 'MOTOR', 'motor_repeated', 50)),
    (('30', '31'), ('C5_SIGNAL_ANOMALY',), ('C5_CORRECTED', 'Suivi de T3 corrigé d’après C5', 'T3', 'c5_corrected', 10)),
    (('101',), (), ('T5_TOO_LARGE', 'Boîtes trop grandes pour l’Alpha', 'T5', 't5_too_large', 10)),
    (('203', '103'), ('UNKNOWN', 'CAM-NO-READ'), ('BOXES_UNREAD', 'Boîtes non lues par les caméras', 'IDENTIF', 'camera_unknown_rate', 10)),
    (('104',), ('REFERENCE_NON_ALPHATISABLE', 'REFERENCE_ABSENT'),
     ('PRODUCT_REFUSED', 'Produits non alphatisables', 'REFERENCES', 'product_refused', 10)),
    (('105',), ('T5_STOP_MISSING',), None),
    (('106',), ('T5_TOO_CLOSE',), None),
    (('108', '109', '110', '112'), (), ('T5_EMPTIED', 'T5 vidé hors demande du robot', 'T5', 't5_emptied', None)),
    (('111',), ('DemVidageComplet',), ('T5_EMPTIED_ROBOT', 'T5 vidé à la demande du robot', 'ROBOT', 't5_emptied', None)),
    (('115', '117'), ('T5_BOX_REMOVED_UNMEASURED', 'C9_WIDTH_INVALID', 'T5_STALE_UNMEASURED_BOX'),
     ('T5_WIDTH_NULL', 'Boîtes supprimées, largeur non mesurée', 'T5', 't5_width_null', 5)),
    (('118',), ('BIN_FULL',), None),
    (('201',), (), ('MULTIPLE_CODES', 'Plusieurs codes différents sur une boîte', 'IDENTIF', 'multiple_codes', 10)),
    (('205',), ('DP_MISSING',), ('DP_REFUSED', 'Boîtes sans date de péremption', 'IDENTIF', 'dp_missing', 5)),
    (('206',), (DIMENSIONS_REFUSED, *_DIMENSIONS), None),
)
_BASE_CODES = {link[2][0] for link in _LINKS if link[2]} | {CAMERA_MUTE, CAMERA_SETTING}
_NO_RISE = {'108', '109', '110', '111', '112'}
# Le produit d'une boîte perdue sur T3 vient de la trace, pas de sa fiche recréée.
_NO_PRODUCT = _NO_RISE | {'118', T3_LOST_CODE}


def is_base_code(code):
    return code in _BASE_CODES or code.startswith(_GENERIC)


def _links(errors):
    """Codes présents, connus ou non, avec leur scénario."""
    known = set()
    for codes, targets, fallback in _LINKS:
        known.update(codes)
        yield codes, targets, fallback or _message_fallback(targets[0])
    for code in sorted(set(errors) - known):
        yield (code,), (), (_GENERIC + code, '', 'ALPHA', 'base_message', 10)


def _message_fallback(code):
    title, belt, rule, threshold = SCENARIOS[code]
    return code, title, belt, rule, threshold


def _events(errors, codes):
    return sorted((dict(event, code=code) for code in codes for event in errors.get(code, ())),
                  key=lambda event: event['line'])


def _message_label(event):
    text = event['message'].split("'", 1)[0].strip()
    return text[:90] or f"code {event['code']}"


def _present(targets, items):
    """Premier scénario présent, dans l'ordre de précision."""
    for target in targets:
        belt, _, code = target.rpartition(':')
        for item in items:
            if item['code'] == code and (not belt or item['belt'] == belt):
                return item
    return None


def _products(events):
    counts = Counter(event['label'] or event['reference'] for event in events
                     if event['code'] not in _NO_PRODUCT and (event['label'] or event['reference']))
    return ', '.join(f'{name} ({count})' for name, count in counts.most_common(_PRODUCTS))


def _count_text(events):
    counts = Counter(event['code'] for event in events)
    messages = {event['code']: _message_label(event) for event in events}
    return ' · '.join((plural(count, *_LABELS[code]) if code in _LABELS else f'{count} × « {messages[code]} »') +
                      ('' if code == T3_LOST_CODE else f' (code {code})') for code, count in counts.most_common())


def _day(value):
    return f'{datetime.fromisoformat(value):%d/%m}'


def _rises(base):
    """Jours des traces où un scénario dépasse nettement ses autres jours, à volume comparable."""
    history, boxes = base['history'], {day['day']: day['boxes'] for day in base['days']}
    active = sorted({day for counts in history.values() for day in counts} | set(boxes))
    periods = [(start[:10], end[:10]) for start, end in base['periods']]
    result = {}
    for codes, _, fallback in _links(history):
        if set(codes) & _NO_RISE:
            continue
        counts = Counter()
        for code in codes:
            counts.update(history.get(code, {}))
        for day in reversed(active):
            others = [other for other in active if other != day]
            count = counts[day]
            if (len(others) < _RISE_DAYS or count < _RISE_COUNT
                    or not any(start <= day <= end for start, end in periods)):
                continue
            mean = sum(counts[other] for other in others) / len(others)
            if count < _RISE_RATIO * mean:
                continue
            usual = [other for other in others if boxes.get(other)]
            volume = sum(boxes[other] for other in usual)
            if boxes.get(day) and volume and count / boxes[day] < 2 * sum(counts[other] for other in usual) / volume:
                continue
            result.setdefault(codes, []).append({'day': day, 'count': count, 'mean': round(mean, 1)})
    recent = sorted({rise['day'] for rises in result.values() for rise in rises}, reverse=True)[:_RISES_SHOWN]
    return {codes: [rise for rise in rises if rise['day'] in recent] for codes, rises in result.items()}


def rise_text(rise):
    mean = format(rise['mean'], '.1f').replace('.', ',').removesuffix(',0')
    return f"En hausse le {_day(rise['day'])} : {rise['count']} contre {mean} par jour en moyenne."


def _incident(code, title, belt, rule_id, events, severity, text, metrics=None):
    from Models.diagnostic import DiagnosticIncident
    rule, first, last = knowledge(rule_id), events[0], events[-1]
    examples = [{'line': event['line'], 'time_str': event['time_str'], 'display_time_str': event['time_str'],
                 'box': f"IdA:{event['box']}" if event['box'] else '', 'barcode': event['reference'],
                 'detail': ' · '.join(filter(None, (event['message'], event['label']))) + '.',
                 'sources': {'erreur Alpha': event['line']}} for event in events]
    return DiagnosticIncident(
        severity='warning', title=title, belt=belt, code=code, first_line=first['line'], last_line=last['line'],
        start_time=first['time'], end_time=last['time'], start_time_str=first['time_str'],
        end_time_str=last['time_str'], count=len(events), summary=text, symptom=rule['symptom'],
        probable_causes=list(rule['causes']), checks=list(rule['checks']), confidence=rule['confidence'],
        event_lines=[event['line'] for event in events], examples=examples,
        metrics=dict(metrics or {}, base_text=text, field_severity=severity))


def _note_event(message, line, moment):
    """Constat sans ligne propre : il s'ouvre au moment le plus proche dans les traces."""
    return {'line': line, 'time': moment.timestamp(), 'time_str': f'{moment:%d/%m/%Y à %H:%M:%S}', 'box': '',
            'label': '', 'reference': '', 'message': message, 'code': ''}


def base_incidents(base, incidents):
    """Scénarios que la trace seule n'a pas signalés."""
    if not base or not base.get('covered'):
        return []
    present = [{'code': incident.code, 'belt': incident.belt} for incident in incidents]
    result = []
    for codes, targets, (code, title, belt, rule, threshold) in _links(base['errors']):
        events = _events(base['errors'], codes)
        if not events or _present(targets, present):
            continue
        severity = 'info' if threshold is None or len(events) < threshold else 'warning'
        if not title:
            title = f'Alpha — {_message_label(events[-1])}'
        text = _count_text(events)
        result.append(_incident(code, title, belt, rule, events, severity, text,
                                {'episode_count': len(events)}))
    end, end_line = datetime.fromisoformat(base['periods'][-1][1]), base['end_line']
    if not _present(('CAM-NO-READ',), present):
        for camera in base['cameras']:
            if camera['mute']:
                result.append(_incident(CAMERA_MUTE, f"Caméra {camera['camera']} / {camera['reader']} muette", 'IDENTIF',
                                        'camera_no_success', [_note_event(camera['mute'].rstrip('.'), camera['line'] or end_line,
                                                     datetime.fromisoformat(camera['last']) if camera['line'] else end)],
                                        'error', camera['mute'].split('. ')[0] + '.'))
    wrong = {reader: mode['value'] for reader, mode in base['modes'].items() if mode['value'] != '1'}
    if wrong and not _present(('CAMERA_CODE_MODE',), present):
        text = ' ; '.join(f'{reader} réglé sur « {value or "vide"} » au lieu de 1' for reader, value in sorted(wrong.items()))
        result.append(_incident(CAMERA_SETTING, 'Lecture de codes-barres autorisée', 'IDENTIF', 'camera_code_mode',
                                [_note_event(text, end_line, end)], 'warning', text + '.'))
    refused = base.get('host', {}).get('refused')
    if refused and not _present((HOST_REFUSED,), present):
        result.append(build_host_incident([
            {'line': row['line'], 'time': row['time'], 'time_str': row['time_str'],
             'value': {'reference': row['reference'], 'label': row['label'], 'order': row['order'], 'status': '',
                       'count': 1, 'ids': [int(row['box'])]}} for row in sorted(refused, key=lambda row: row['line'])]))
    return result


def refused_boxes(grouped):
    return {box for group in grouped if group['code'] == HOST_REFUSED
            for row in group['metrics'].get('refusals', ()) for box in row['ids']}


def _host_lines(host, refused):
    found = {int(row['box']) for row in host['refused']}
    lines = []
    if found and refused:
        missing = len(found - refused)
        lines.append(f"{plural(len(found), 'refus enregistré', 'refus enregistrés')} pour "
                     f"{plural(host['accepted'], 'boîte acceptée', 'boîtes acceptées')}, " +
                     (f'dont {missing} sans ligne de refus dans la trace.' if missing else
                      'les mêmes boîtes que dans la trace.' if found == refused else 'tous retrouvés dans la trace.'))
    return lines


def enrich_groups(grouped, base):
    """Ajoute à chaque scénario ce que la base confirme ou précise, et ses hausses."""
    if not base or not base.get('covered'):
        return []
    rises, shown = _rises(base), []
    for codes, targets, fallback in _links(base['errors']):
        events = _events(base['errors'], codes)
        if not events:
            continue
        group = _present(targets, grouped) or _present((fallback[0],), grouped)
        if group is None:
            continue
        lines = [] if is_base_code(group['code']) else [_count_text(events) + _start_text(group, events, base) + '.']
        # Les refus lus dans la trace donnent déjà leurs produits, avec le nombre de boîtes.
        if not group['metrics'].get('products') and (products := _products(events)):
            lines.append(f'Produits concernés : {products}.')
        for rise in rises.get(codes, ()):
            lines.append(rise_text(rise))
            shown.append({'group': group, **rise})
        group.setdefault('base_lines', []).extend(lines)
    if (group := _present((HOST_REFUSED,), grouped)) and base.get('host'):
        group.setdefault('base_lines', []).extend(_host_lines(base['host'], refused_boxes(grouped)))
    if (group := _present((BOX_LOOP,), grouped)) and (text := _loop_text(base['days'])):
        group.setdefault('base_lines', []).append(text)
    mute = [f"Caméra {camera['camera']} / {camera['reader']} : {camera['mute'][0].lower()}{camera['mute'][1:]}"
            for camera in base['cameras'] if camera['mute']]
    for group in grouped:
        if mute and group['code'] in ('UNKNOWN', 'BOXES_UNREAD', 'CAM-NO-READ', CAMERA_MUTE):
            group.setdefault('base_lines', []).extend(mute)
    if group := _present(('CAMERA_CODE_MODE',), grouped):
        group.setdefault('base_lines', []).append(mode_text(base['modes']))
    shown.sort(key=lambda rise: (rise['day'], rise['count'] / max(rise['mean'], .1)), reverse=True)
    return shown


def _loop_text(days):
    """Le phénomène est-il habituel sur cette machine ?"""
    counts = [day['loops'] for day in days]
    total = sum(counts)
    if not total:
        return ''
    peak = max(days, key=lambda day: day['loops'])
    return (f"{plural(total, 'boîte refusée en boucle', 'boîtes refusées en boucle')} sur les {len(days)} jours de la base, "
            f"{peak['loops']} au plus le {_day(peak['day'])}.")


def _start_text(group, events, base):
    """La trace ne compte pas le démarrage de l'Alpha comme un incident : le préciser."""
    if group['occurrence_count']:
        return ''
    starts = [datetime.fromisoformat(start).timestamp() for start, _ in base['periods']]
    at_start = all(any(0 <= event['time'] - start <= _START_SECONDS for start in starts) for event in events)
    return ', au démarrage de la trace' if at_start else f", dernier le {events[-1]['time_str']}"


def mode_text(modes):
    if not modes:
        return ''
    if all(mode['value'] == '1' for mode in modes.values()):
        return f"DataMatrix seul sur {' et '.join(sorted(modes))} (TypeCodeLuAutorise = 1)."
    return ' ; '.join(f"{reader} : TypeCodeLuAutorise = {mode['value'] or 'vide'}" +
                      ('' if mode['value'] == '1' else ', attendu 1 (DataMatrix seul)')
                      for reader, mode in sorted(modes.items())) + '.'


def lost_origins(grouped):
    """Produit d'origine probable des boîtes perdues sur T3, par IdA."""
    return {row['box']: ' '.join(filter(None, (row['origin']['label'], row['origin']['reference'])))
            for group in grouped if group['code'] == T3_LOST
            for row in group['metrics'].get('boxes', ()) if row['box'] and row['origin'] and row['origin']['read']}


def looping_boxes(grouped):
    """Nombre de passages de la même boîte, par IdA."""
    return {box: loop['count'] for group in grouped if group['code'] == BOX_LOOP
            for loop in group['metrics'].get('boxes', ()) for box in loop['boxes']}


def box_notes(base, refused=(), lost=None, loops=None):
    """Précision par IdA : motif Alpha et produit d'origine, puis réponse du HOST."""
    notes, ambiguous = {}, set()
    for code, events in ((base or {}).get('errors') or {}).items():
        for event in events:
            if not event['box'] or code not in _REASONS:
                continue
            box = int(event['box'])
            product = ' '.join(filter(None, (event['label'], event['reference'])))
            note = 'Base : ' + ' · '.join(filter(None, (_REASONS[code], product)))
            if notes.setdefault(box, note) != note:
                ambiguous.add(box)
    for box in ambiguous:
        del notes[box]
    for box, product in (lost or {}).items():
        notes[box] = ' · '.join(filter(None, (f'Perdue sur T3, origine probable : {product}', notes.get(box))))
    for box, count in (loops or {}).items():
        notes[box] = ' · '.join(filter(None, (f'Boîte en boucle, {count} passages sur T5 au total', notes.get(box))))
    for box in refused:
        notes[box] = ' · '.join(filter(None, ('Refusée ensuite par le HOST', notes.get(box))))
    return notes


def annotate(samples, notes):
    from Models.box_navigation import explicit_box_ids
    for sample in samples:
        box = sample.get('id_alpha') or explicit_box_ids(sample.get('box')).get('id_alpha')
        if box and (note := notes.get(int(box))):
            sample['note'] = note


def enrich_cameras(camera_stats, base):
    """Appuie la carte des caméras ; les compteurs de la trace restent inchangés."""
    found = {(camera['reader'], camera['camera']): camera for camera in base['cameras']}
    chart = []
    for row in camera_stats.get('chart', ()):
        camera = found.get((row.get('reader'), str(row.get('camera'))))
        chart.append(dict(row, base={key: camera[key] for key in ('count', 'last', 'mute')}) if camera else row)
    return dict(camera_stats, chart=chart)


def public_base(base, rises):
    """Part de la base utile au rapport : ni lignes brutes ni historique par code."""
    result = {key: base[key] for key in ('name', 'modified', 'error', 'covered', 'last_activity', 'periods') if key in base}
    if base.get('covered'):
        result.update({key: base[key] for key in ('read', 'unread', 'lost_unread', 'modes', 'days')},
                      mode_text=mode_text(base['modes']), mode_ok=all(m['value'] == '1' for m in base['modes'].values()),
                      cameras=[{key: camera[key] for key in ('reader', 'camera', 'mute')} for camera in base['cameras']],
                      rises=[{'group_id': rise['group']['id'], 'title': rise['group']['title'], 'day': rise['day'],
                              'count': rise['count'], 'mean': rise['mean']} for rise in rises])
    return result
