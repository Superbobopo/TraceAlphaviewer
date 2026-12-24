"""Rapproche les prises Alpha et le trajet journalisé par Oméga."""

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from operator import itemgetter
from pathlib import Path
import re

from Models.robot_drain import _CLEAR as _T5_CLEAR, _REMOVE as _T5_DRAIN_ROW, _REMOVED_ID as _T5_REMOVED_ID
from Models.robot_trace import (
    ALPHA_CAMERA_SERIAL, ALPHA_MEASUREMENT as _MAJ,
    ALPHA_SERIAL_HISTORY, ALPHA_VALID_BOX as _VALID,
    STAMP as _STAMP, TICKS_PER_DAY as _TICKS_PER_DAY,
    clock_label as _clock, dated_rows as _dated_rows, source_stat as _source_stat,
)
from Models.t5_list import t5_list_records as _t5_list_records


_PICK = re.compile(r'@(T\d+)@OMEGA:T5-DEL-PACK@Ok@(\d+)\b', re.I)
_ALLOW = re.compile(r'OMEGA:ALLOW-TRANSM-PACK@Ok@(\d+)\b', re.I)
_SN_CAMERA = re.compile(ALPHA_CAMERA_SERIAL.pattern + r'(?=\s|$)', ALPHA_CAMERA_SERIAL.flags)
_SN_HISTORY = re.compile(ALPHA_SERIAL_HISTORY.pattern + r'(?=\s|$)', ALPHA_SERIAL_HISTORY.flags)
_CHANNEL = re.compile(r'UDPalpha\((\d+)\):\s*msg vers ALPHA', re.I)
_ALPHA_NAME = re.compile(r'^TracAlpha(\d+)(?:[_\-.]|$)', re.I)
_CREATE = re.compile(r"Cr\S*ation de la boite .*?\bIdA:(\d+)\b", re.I)
_MAP = re.compile(r'IdA=(\d+)-(\d+) IdB=(\d+)\b')
_LOAD = re.compile(r'IDb:(\d+)\(([^)]+)\)', re.I)
_STOCK = re.compile(r'ajout d.tail boite dans goul\.:\s+([A-Z]\d+)\s+\S+\s+id:R-(\d+)\b', re.I)
_SHELF_ADDRESS = re.compile(r'\bface:\d+\s+([A-Z]\d+)\s*$', re.I)
_AUTOMATE_ADDRESS = re.compile(r'\b([A-Z]\d+-\d+)\b', re.I)
_GET = re.compile(r'GRIPPER GET(?:\s+\[[^\]]+\])?\s+(\d+)x\b', re.I)
_GRIPPER_CONTENT = 'avant op. PacksOnGripper:'
_PACK = re.compile(r'\[\d+-([^\[(]+(?:\[[^\]]+\])?)\(\d+x\d+x(\d+)\b')
_EMPTY = re.compile(r"demande au gripper de vider tous ces produits .*sortie (\d+)\b", re.I)
_ROBOT_RETURN = "vide toutes ces boites dans la 'zone de retour'"
_ACK = re.compile(r"rep\s*=\s*'OK'", re.I)
_REPLY = re.compile(r'\brep\s*=')
_PUT_LENGTH = re.compile(r'\(PUTE\):\s*(\d+)x\d+x(\d+)', re.I)
_EMPTY_LENGTH = re.compile(r'-->\s*([1-9]\d*) mm de boite\(s\) vu', re.I)
_EMPTY_ZERO = re.compile(r'Aucune boite vue par la fonction EMPTY|-->\s*0 mm de boite\(s\) vu', re.I)
_MEASURE = re.compile(r'SAE:demande mesure boite .*?\bid=(\d+)\b', re.I)
_MEASURE_UPDATE = re.compile(r'MAJ des dimensions de la boite sur le gripper \(id:(\d+) idA:(\d+)\b', re.I)
_MEASURE_OK = re.compile(r'dimensions \(lxHxL\) correctes \(mesure-BdD\) dl=(-?\d+) dH=(-?\d+) dL=(-?\d+)', re.I)
_TURN_OK = 'fin retournement boite sur le plateau tournant (Ok)'
_TURN_ERROR = 'défaut sur le PLATEAU TOURNANT'
_RETURN_REASONS = {
    'dimensions': re.compile(r'dimensions?\s*(?:\(lxHxL\))?\s*(?:incorrectes?|non conformes?|hors tol[eé]rance)', re.I),
    'measure_failed': re.compile(r'(?:re)?mesure (?:impossible|en [eé]chec|non valide\b|[eé]chou[eé]e)'
                                 r'|[eé]chec (?:de la )?(?:re)?mesure\b', re.I),
    'unreadable': re.compile(r'code[- ]?barres? (?:illisible|non lu)\b', re.I),
    'oversize': re.compile(r'trop large/haut|hors gabarit', re.I),
}
_LIMIT = re.compile(r'trop large/haut \(l=(\d+)/(\d+) h=(\d+)/(\d+)\)', re.I)
_PRIVATE_TAIL = re.compile(r'\b(?:lot|sn|dp|di):', re.I)
_PRODUCT_CODE = re.compile(r'\b\d{9,}\b')
_OMEGA_PERMANENT = re.compile(r'\bcess\d+\s+form(?:LOAD|UNLOAD)\b', re.I)
_GRIPPER_LOAD = "'ChargeBoitesDansGripperMB'"
_EXTENSIONS = {'.old', '.txt'}
_OUTCOMES = ('stored', 'returned', 'omega_return', 'ejected', 'unknown', 'unmatched')
_PICK_CLOCK_TOLERANCE = 20
_POST_PICK_WINDOW = 1200
_COMMAND_WINDOW = 450
_FOLLOWUP_COMMAND = re.compile(r'\bGRIPPER\s+(PUTE|PUTA|EMPTY(?:-[A-Z]+)?)\s+(\d+)x\b', re.I)
_FOLLOWUP_ERROR = re.compile(r'\b(?:err(?:eur)?|d[eé]faut|[eé]chec)\s+(?:(?:lors\s+)?(?:de|du)\s+)?(?:d[eé]placement|mouvement|positionnement)\b', re.I)
_PUT_ERROR = re.compile(r'\b(?:err(?:eur)?|d[eé]faut|[eé]chec|NOK)\b.*?\b(PUT[EA])\b|\b(PUT[EA])\b.*?\b(?:err(?:eur)?|d[eé]faut|[eé]chec|NOK)\b', re.I)
_FOLLOWUP_CODE = re.compile(r'\bCode:(\S+)', re.I)
_OTHER_COMMAND = re.compile(r'\bGRIPPER\s+([A-Z]+(?:-[A-Z]+)?)\b')
# Retour reconnu par ses mesures : trajet et écarts relevés sur des boîtes suivies par leur numéro de série.
_REPASS_WINDOW = 30 * 60 * 10
_REPASS_SHORTEST = 20 * 10
_SIZE_TOLERANCE = 3
_WEIGHT_TOLERANCE = 6
_PROOF_LIMIT = 10


def looks_like_omega(path, *, include_permanent=False):
    """Reconnaît les en-têtes et messages Oméga, y compris sous un nom copié."""
    with Path(path).open(encoding='latin-1') as source:
        for index, text in enumerate(source):
            if index == 256:
                break
            upper = text.upper()
            if ('ANCIENNE TRACE' in upper and 'TRACOMEGA' in upper
                    or _CHANNEL.search(text) or 'GRIPPER PUT' in upper or 'GRIPPER GET' in upper):
                return True
            if include_permanent and 'omega' in Path(path).stem.casefold() and _OMEGA_PERMANENT.search(text):
                return True
    return False


def _excerpt(raw):
    body = _STAMP.sub('', raw, count=1).strip()
    return _PRODUCT_CODE.sub('[CIP]', _PRIVATE_TAIL.split(body, maxsplit=1)[0]).strip()[:230]


def _observation(name, line, tick, raw):
    return {'file': name, 'line': line, 'time': _clock(tick), 'text': _excerpt(raw)}


def _product_reference(reference):
    reference = reference.upper()
    return reference and not reference.startswith('ALPHA-') and 'UNKNOW' not in reference


def _t5_passage(identity, place, line, tick, proof):
    return dict(id_alpha=identity, place=place, line=line, tick=tick, proof=proof, reading=None, pick_line=None,
                product='', serial='', lot='', size=None, weight=0, deposit=None)


def _read_t5_card(passage, fields):
    """Poids, lot et numéro de série transmis au robot avant la prise."""
    try:
        passage['weight'] = float(fields[7].replace(',', '.'))
    except ValueError:
        passage['weight'] = 0
    passage['lot'] = fields[8].strip()
    serial = fields[9].strip()
    passage['serial'] = serial if len(set(serial)) > 2 else ''


def _alpha_source(source, *, replay_reads=None, t5_passages=None):
    path = Path(source['filepath'])
    match = _ALPHA_NAME.match(path.name)
    channel = int(match[1]) if match else None
    offset = source.get('line_offset', 0)
    name = source.get('name') or path.name
    picks, measurements, limits = [], [], []
    active, camera, on_t5 = {}, {}, {}
    pending = history = None
    old_epoch = previous_tick = None
    segment = 0
    for line, raw, tick, epoch in _dated_rows(path):
        if epoch != old_epoch or (tick is not None and previous_tick is not None and tick // 10 < previous_tick // 10):
            active.clear()
            camera.clear()
            on_t5.clear()
            pending = history = None
            segment += 1
        old_epoch, previous_tick = epoch, tick
        if 'ation de la boite' in raw and (create := _CREATE.search(raw)):
            identity = int(create[1])
            active.pop(identity, None)
            on_t5[identity] = _t5_passage(identity, (path, offset, segment), offset + line, tick,
                                          dict(_observation(name, line, tick, raw), alpha_line=offset + line))
            if t5_passages is not None and tick is not None:
                t5_passages.append(on_t5[identity])
        if _T5_CLEAR.pattern in raw or 'InitMachine: demande initialisation de T5' in raw:
            on_t5.clear()
            pending = history = None
        elif 'supp' in raw.lower() and (retired := _T5_DRAIN_ROW.search(raw) or _T5_REMOVED_ID.search(raw)):
            on_t5.pop(int(retired[1]), None)
        elif on_t5 and 'ALPHA:T5-LIST-PACK' in raw:
            for fields in _t5_list_records(raw, minimum_fields=14):
                if passage := on_t5.get(int(fields[0])):
                    _read_t5_card(passage, fields)
                    pair = passage['product'], passage['serial']
                    if passage['reading'] is None and passage['proof'] and all(pair):
                        # Lue deux fois avant T5, la boîte n'a plus de lecture caméra : sa fiche fait foi.
                        reading = camera.pop(pair, None)
                        if reading is None:
                            reading = dict(key=(path, offset, segment, pair), tick=passage['tick'], proof=passage['proof'])
                            if replay_reads is not None:
                                replay_reads.append(reading)
                        reading['id_alpha'] = passage['id_alpha']
                        passage['reading'] = reading
        if 'T5-DEL-PACK' in raw and (pick := _PICK.search(raw)):
            identity = int(pick[2])
            passage = on_t5.pop(identity, None)
            reading = passage['reading'] if passage else None
            row = {'channel': channel, 'id_alpha': identity, 'transaction': pick[1].upper(),
                   'line': offset + line, 'source_line': line, 'file': name, 'tick': tick,
                   'time': _clock(tick), 'reading': reading, 'passage': passage,
                   'source': path, 'epoch': epoch, 'proof_text': _excerpt(raw)}
            if passage:
                passage['pick_line'] = row['line']
            if reading:
                reading['pick_line'] = row['line']
            picks.append(row)
            active[identity] = row
        elif 'ALLOW-TRANSM-PACK' in raw and (granted := _ALLOW.search(raw)):
            row = active.get(int(granted[1]))
            if (row is not None and tick is not None and row['tick'] is not None
                    and -9 <= tick - row['tick'] <= _POST_PICK_WINDOW):
                row.setdefault('authorization', _observation(name, line, tick, raw))
        if ('SN:' in raw and tick is not None and (read := _SN_CAMERA.match(_STAMP.sub('', raw, count=1).lstrip()))
                and len(set(read[2])) > 2 and _product_reference(read[1])):
            pair = read[1], read[2]
            reading = dict(key=(path, offset, segment, pair), tick=tick, id_alpha=None,
                           proof=dict(_observation(name, line, tick, raw), alpha_line=offset + line))
            camera[pair] = reading
            if replay_reads is not None:
                replay_reads.append(reading)
        if 'Historise Lot, SN' in raw and (found := _SN_HISTORY.search(raw)):
            history = (line, (found[1], found[2]))
        if 'APRES-MESURE-LARG' in raw and (measurement := _MAJ.search(raw)):
            identity, cip = int(measurement[1]), measurement[2]
            values = tuple(map(int, measurement.groups()[2:]))
            pending = None
            passage = on_t5.get(identity)
            if passage is None:
                passage = on_t5[identity] = _t5_passage(identity, (path, offset, segment), offset + line, tick, None)
            passage['product'] = cip.upper() if _product_reference(cip) else ''
            passage['size'] = sorted(values[:3]) if min(values[:3]) > 0 else None
            if min(values) > 0 and _product_reference(cip):
                pending = {'id': identity, 'cip': cip, 'line': line, 'tick': tick, 'raw': raw,
                           'delta': tuple(values[i] - values[i + 3] for i in range(3))}
                measurements.append(pending)
            if history and line - history[0] <= 8 and cip == history[1][0]:
                pair = history[1]
                reading = camera.pop(pair, None)
                # La boîte peut attendre longtemps devant T5 ; la dernière lecture de sa série reste la sienne.
                if reading and tick is not None and tick >= reading['tick']:
                    reading['id_alpha'] = identity
                    passage['reading'] = reading
        if pending is None or line - pending['line'] > 19:
            continue
        if 'aimante les dimensions' in raw:
            pending['snapped'] = _observation(name, line, tick, raw)
        elif 'liste des boites valides' in raw and (valid := _VALID.search(raw)):
            if int(valid[1]) == pending['id'] and valid[2] == pending['cip']:
                pending['valid'] = _observation(name, line, tick, raw)
        elif 'trop large/haut' in raw and (limit := _LIMIT.search(raw)):
            proof = _observation(name, line, tick, raw)
            limits.append(dict(proof, alpha_line=line + offset, id_alpha=pending['id']))
    for item in measurements:
        item['proof'] = _observation(name, item['line'], item['tick'], item['raw'])
        item['proof'].update(alpha_line=item['line'] + offset, id_alpha=item['id'])
        for marker in ('snapped', 'valid'):
            if marker in item:
                item[marker]['alpha_line'] = item[marker]['line'] + offset
    return picks, measurements, limits


def _omega_source(path, name):
    """Retient seulement les événements utiles, dans leur ordre source."""
    events, picks, decisions, movement = [], [], [], []
    inventory, pickup_positions = defaultdict(list), defaultdict(list)
    known, loaded = {}, {}
    load_index, old_epoch = -1, None
    for line, raw, tick, epoch in _dated_rows(path):
        if epoch != old_epoch:
            known.clear()
            loaded, load_index = {}, -1
            old_epoch = epoch
        if 'IdA=' in raw and (mapping := _MAP.search(raw)):
            known[(int(mapping[1]), int(mapping[2]))] = int(mapping[3])
        if _GRIPPER_LOAD in raw:
            loaded = {int(id_b): cip for id_b, cip in _LOAD.findall(raw)}
            load_index = len(events)
        if 'T5-DEL-PACK' in raw and (pickup := _PICK.search(raw)) and (channel := _CHANNEL.search(raw)):
            number, id_a = int(channel[1]), int(pickup[2])
            id_b = known.pop((number, id_a), None)
            picks.append({'index': len(events), 'channel': number, 'id_alpha': id_a, 'id_b': id_b,
                          'transaction': pickup[1].upper(), 'tick': tick, 'epoch': epoch, 'loaded': loaded,
                          'load_index': load_index})
            if id_b:
                pickup_positions[epoch, id_b].append(len(events))
        if 'ajout d' in raw and (added := _STOCK.search(raw)):
            inventory[epoch, int(added[2])].append((len(events), tick, added[1]))
        if 'dimensions (lxHxL) correctes' in raw and (decision := _MEASURE_OK.search(raw)):
            decisions.append((tuple(map(int, decision.groups())), tick, _observation(name, line, tick, raw)))
        # Un mot obligatoire en minuscules évite deux expressions coûteuses sur chaque ligne.
        lower = raw.lower()
        if ('placement' in lower or 'mouvement' in lower or 'positionnement' in lower) and _FOLLOWUP_ERROR.search(raw):
            movement.append((line, raw, tick, epoch))
        # Tests dépliés : cette condition est évaluée sur plus d'un million de lignes.
        if ('rep =' in raw or 'rep=' in raw or 'GRIPPER ' in raw or 'sortie ' in raw or 'ajout d' in raw
                or 'T5-DEL-PACK' in raw or '(PUTE)' in raw or _GRIPPER_LOAD in raw or _GRIPPER_CONTENT in raw
                or 'Rejet-T-Alpha' in raw or _ROBOT_RETURN in raw or 'mm de boite(s) vu' in raw
                or 'Aucune boite vue par la fonction EMPTY' in raw or 'SAE:demande mesure' in raw
                or 'dimensions de la boite sur le gripper' in raw or 'dimensions (lxHxL) correctes' in raw
                or _TURN_OK in raw or _TURN_ERROR in raw
                or 'OUVERTURE DE LA TRACE' in raw or 'FERMETURE DE LA TRACE' in raw
                or ('pute' in lower or 'puta' in lower) and _PUT_ERROR.search(raw)):
            events.append((line, raw, tick, epoch))
        elif picks and picks[-1]['epoch'] == epoch and ('mesure' in lower or 'dimension' in lower):
            # Ne pas intercaler ces observations entre une commande et son acquittement.
            for kind in ('dimensions', 'measure_failed'):
                if _RETURN_REASONS[kind].search(raw):
                    picks[-1].setdefault('measure_issues', []).append((len(events), kind, (line, raw, tick)))
                    break
    return events, picks, inventory, pickup_positions, decisions, movement


def read_companion(path, name):
    """Lit un fichier Oméga : état de la source, événements et suivi du gripper."""
    try:
        before = _source_stat(path)
        data = _omega_source(path, name)
        if _source_stat(path) != before:
            return 'changed', None, None
    except OSError:
        return 'unreadable', None, None
    # Sans prise, ce fichier ne peut rejoindre aucun passage Alpha.
    return ('read', data, _track_gripper(data)) if data[1] else ('read', None, None)


def _pick_key(row):
    return row['id_alpha'], row['transaction']


def _candidates(alpha_by_key, omega):
    tick = omega['tick']
    if tick is None:
        return []
    return [row for row in alpha_by_key.get(_pick_key(omega), ())
            if row['channel'] in (None, omega['channel']) and row['tick'] is not None
            and row['tick'] // _TICKS_PER_DAY == tick // _TICKS_PER_DAY
            and abs(row['tick'] - tick) <= _PICK_CLOCK_TOLERANCE]


def _command_end(rows, index, stop):
    start = rows[index][2]
    epoch = rows[index][3]
    for position in range(index + 1, stop):
        _, text, tick, region = rows[position]
        if (region != epoch or 'GRIPPER' in text and _OTHER_COMMAND.search(text) and not _PUT_ERROR.search(text)
                or _GRIPPER_LOAD in text or _ROBOT_RETURN in text or _EMPTY.search(text)
                or start is not None and tick is not None and tick - start > _COMMAND_WINDOW):
            return position
    return stop


def _command_reply(rows, index, stop):
    return next((position for position in range(index + 1, _command_end(rows, index, stop))
                 if _REPLY.search(rows[position][1])), None)


def _packs_before_reply(rows, command, reply):
    return next(((index, _PACK.findall(rows[index][1])) for index in range(command + 1, reply)
                 if _GRIPPER_CONTENT in rows[index][1]), None)


def _track_gripper(data):
    """Suit la charge par IdB jusqu’à une dépose établie ou à la perte d’attribution."""
    rows, picks, *_ = data
    by_index = {pick['index']: pick for pick in picks}
    carried, anchors, deposits, pickups, followups = {}, {}, {}, {}, {}
    failures = {}
    loaded = {}
    previous_epoch = None
    eof = len(rows)
    if rows and 'FERMETURE DE LA TRACE' in rows[-1][1]:
        eof -= 1
    for index, (_, raw, tick, epoch) in enumerate(rows):
        if index == eof:
            break
        if epoch != previous_epoch:
            loaded = {}
            carried.clear()
            anchors.clear()
            previous_epoch = epoch
        if _GRIPPER_LOAD in raw:
            loaded = {int(id_b): cip for id_b, cip in _LOAD.findall(raw)}
        lower = raw.lower()
        if 'gripper get' in lower and (get := _GET.search(raw)):
            reply = _command_reply(rows, index, len(rows))
            if reply is None or not _ACK.search(rows[reply][1]) or len(loaded) != int(get[1]):
                carried.clear()
                anchors.clear()
                loaded = {}
                continue
            snapshot = _packs_before_reply(rows, index, reply)
            observed = snapshot[1] if snapshot else []
            if Counter(cip for cip, _ in observed) != Counter(cip for cip, _, _ in carried.values()):
                carried.clear()
                anchors.clear()
            if carried.keys() & loaded.keys():
                carried.clear()
                anchors.clear()
            carried.update({id_b: (cip, index, reply) for id_b, cip in loaded.items()})
            loaded = {}
        if (pick := by_index.get(index)) and (box := carried.get(pick['id_b'])):
            if tick is not None and box[0] == pick['loaded'].get(pick['id_b']):
                anchors[pick['id_b']] = pick
                pickups[index] = [box[1], box[2]]
        if 'ajout d' in lower and (added := _STOCK.search(raw)):
            id_b = int(added[2])
            anchor = anchors.pop(id_b, None)
            if anchor and tick is not None and tick >= anchor['tick']:
                deposits[anchor['index']] = 'stored', added[1], 'stock', [index], None
            carried.pop(id_b, None)
        if 'GRIPPER' in raw and (command := _OTHER_COMMAND.search(raw)) and not _PUT_ERROR.search(raw):
            if command[1] not in ('GET', 'MT', 'IDENTIFYPACK') and not _FOLLOWUP_COMMAND.search(raw):
                carried.clear()
                anchors.clear()
                loaded = {}
        if not carried or not (operation := _FOLLOWUP_COMMAND.search(raw)):
            continue
        kind = operation[1].upper().split('-')[0]
        stop = _command_end(rows, index, eof)
        reply = next((j for j in range(index + 1, stop) if _REPLY.search(rows[j][1])), None)
        snapshot = _packs_before_reply(rows, index, reply if reply is not None else stop)
        observed = snapshot[1] if snapshot else None
        charge_confirmed = (observed is not None and Counter(cip for cip, _ in observed)
                            == Counter(box[0] for box in carried.values()))
        # Le code sélectionne dans la charge déjà identifiée par IdB.
        code = _FOLLOWUP_CODE.search(raw)
        selected = [id_b for id_b, box in carried.items() if not code or box[0] == code[1]]
        out = _EMPTY.search(rows[index - 1][1]) if index else None
        robot_return = index > 0 and _ROBOT_RETURN in rows[index - 1][1]
        full_empty = kind == 'EMPTY' and rows[index - 1][3] == epoch and (out or robot_return)
        if full_empty:
            selected = list(carried)
        quantity_matches = full_empty or len(selected) == int(operation[2])
        if not quantity_matches or not (charge_confirmed or observed is None and len(carried) == 1):
            carried.clear()
            anchors.clear()
            loaded = {}
            continue

        linked = [anchors[id_b]['index'] for id_b in selected if id_b in anchors
                  and tick is not None and tick >= anchors[id_b]['tick']]
        proofs = [index]
        if snapshot:
            proofs.append(snapshot[0])
        if reply is not None:
            proofs.append(reply)
        error = next((j for j in range(index + 1, stop)
                      if (match := _PUT_ERROR.search(rows[j][1]))
                      and (match[1] or match[2]).upper() == kind), None)
        ok = reply is not None and bool(_ACK.search(rows[reply][1]))
        if kind in ('PUTE', 'PUTA') and (error is not None or reply is not None and not ok):
            if error is not None:
                proofs.append(error)
            for pick_index in linked:
                failures[pick_index] = kind, tick, proofs
            continue

        for pick_index in linked:
            followups[pick_index] = kind, index, reply
        category, destination, subtype = 'stored', '', kind
        if kind == 'PUTE':
            address = _SHELF_ADDRESS.search(raw)
            destination = address[1] if address else 'Étagère du robot'
        elif kind == 'PUTA':
            address = _AUTOMATE_ADDRESS.search(raw)
            destination = address[1] if address else 'Automate'
        elif full_empty:
            proofs.insert(0, index - 1)
            destination = out[1] if out else 'Zone de retour robot'
            category = ('returned' if destination == '99' else 'ejected') if out else 'omega_return'
            if category == 'returned' and len(carried) > 1:
                subtype = 'undetermined'
            if category == 'returned' and index > 1 and 'Rejet-T-Alpha' in rows[index - 2][1]:
                proofs.insert(0, index - 2)

        read_pattern = {'PUTE': _PUT_LENGTH, 'EMPTY': _EMPTY_LENGTH}.get(kind)
        reading = None
        if ok and read_pattern:
            for j in range(reply + 1, stop):
                if match := read_pattern.search(rows[j][1]):
                    length = int(match[1])
                    if kind == 'PUTE' and length:
                        length = int(match[2])
                    reading = j, length
                    break
        zero_empty = kind == 'EMPTY' and ok and next((j for j in range(reply + 1, stop)
                                                     if _EMPTY_ZERO.search(rows[j][1])), None)
        sizes = [int(size) for cip, size in observed or [] if full_empty or not code or cip == code[1]]
        if reading:
            proofs.append(reading[0])
        consistent = not reading or reading[1] > (sum(sizes) - min(sizes) if sizes else 0)
        if ok and destination and consistent and (kind != 'EMPTY' or reading and not zero_empty):
            for pick_index in linked:
                prior = failures.get(pick_index)
                reason = f'{prior[0]}_failed' if category == 'omega_return' and prior else subtype
                history = prior[2] if prior else []
                deposits[pick_index] = category, destination, reason, [*history, *proofs], (kind, tick)
            for id_b in selected:
                anchors.pop(id_b, None)
                del carried[id_b]
            loaded = {}
            continue
        if zero_empty:
            for pick_index in linked:
                followups[pick_index] = 'EMPTY', index, reply, zero_empty
        if reply is None and stop == eof:
            break
        # La charge après une dépose indéterminée ne peut plus être attribuée.
        carried.clear()
        anchors.clear()
        loaded = {}
    return deposits, pickups, followups, failures, {pick['index'] for pick in anchors.values()}


def _outcome(name, data, order, pick, tracked_gripper):
    deposits, pickups, followups, failures, open_picks = tracked_gripper
    rows, picks, stock, positions, _, movement = data
    i, id_b, epoch, tick = (pick[key] for key in ('index', 'id_b', 'epoch', 'tick'))
    end = picks[order+1]['index'] if order+1 < len(picks) else len(rows)
    stop = end
    category, destination, terminal = 'unknown', '', []
    subtype = command_key = None
    failure = failures.get(i)
    tracked = followups.get(i)
    zero_empty = tracked[3] if tracked and len(tracked) > 3 else None
    alone = (id_b is not None and set(pick['loaded']) == {id_b}
             and (order == 0 or picks[order-1]['index'] < pick['load_index']))
    for j in range(i + 1, end):
        _, raw, now, context = rows[j]
        if (context != epoch or now is not None and now - tick > _POST_PICK_WINDOW
                or _GRIPPER_LOAD in raw and set(int(b) for b, _ in _LOAD.findall(raw)) != {id_b}):
            stop = j
            break
    if i in deposits:
        category, destination, subtype, terminal, command_key = deposits[i]
    elif id_b:
        later = positions[epoch, id_b]
        j = bisect_right(later, i)
        same = later[j] if j < len(later) else len(rows)
        found = next(((j, dest) for j, t, dest in stock[epoch, id_b]
                      if i < j < same and t is not None and 0 <= t - tick <= _POST_PICK_WINDOW), None)
        if found:
            j, destination = found
            category, subtype, terminal = 'stored', 'stock', [j]
    requested = measured = correct = turned = turn_error = None
    reasons = []
    observations = []
    for j in range(i + 1, min(stop, terminal[-1] + 1) if terminal else stop):
        raw = rows[j][1]
        if category == 'returned' and alone and 'Rejet-T-Alpha' in raw:
            for kind, pattern in _RETURN_REASONS.items():
                if pattern.search(raw):
                    reasons.append((j, kind))
                    break
        if request := _MEASURE.search(raw):
            if int(request[1]) == id_b:
                requested = j
            elif category == 'returned':
                subtype = 'undetermined'
        if (update := _MEASURE_UPDATE.search(raw)) and (int(update[1]), int(update[2])) == (id_b, pick['id_alpha']):
            measured = j
        if requested is not None and 'dimensions (lxHxL) correctes' in raw:
            correct = j
        if alone:
            if _TURN_ERROR in raw:
                turn_error = j
                turned = None
            elif _TURN_OK in raw:
                turned = j
    remesured = requested is not None and measured is not None and correct is not None and requested < correct <= measured
    time_out = rows[terminal[-1]][2] if terminal else None
    wanted = [*pickups.get(i, []), i, *terminal]
    if category == 'returned':
        # La sortie 99 établit le dépôt. Le motif exige une preuve distincte.
        wanted.extend(j for j in (requested, correct, measured) if j is not None)
        wanted.extend(j for j, _ in reasons)
        if alone and requested is not None:
            for position, kind, event in pick.get('measure_issues', []):
                if requested < position <= min(stop, terminal[-1]) and event[2] is not None and (
                        0 <= event[2] - tick <= _POST_PICK_WINDOW):
                    observations.append(event)
                    if not remesured or position > measured:
                        reasons.append((position, kind))
        if failure:
            subtype = 'atypical'
        elif subtype == 'undetermined' or not alone or terminal[0] >= stop:
            subtype = 'undetermined'
        elif reasons:
            subtype = max(reasons, key=itemgetter(0))[1]
        elif turn_error is not None:
            subtype = 'turn_error'
        elif remesured:
            subtype = 'measured_turn' if turned is not None else 'measured'
        elif requested is not None or measured is not None:
            subtype = 'measure_unconfirmed'
        elif turned is not None:
            subtype = 'turned'
        elif i in pickups:
            subtype = 'no_operation'
        else:
            subtype = 'undetermined'
    if zero_empty is not None:
        wanted.append(zero_empty)
    if turned is not None:
        wanted.append(turned)
    if turn_error is not None:
        wanted.append(turn_error)
    if remesured:
        wanted.extend((requested, correct, measured))
    last_step = ('Vidage demandé, 0 mm détecté.' if zero_empty is not None else
                 'Dépôt refusé par le gripper.' if failure else
                 'Remesure validée.' if remesured else
                 'Prise acquittée par le gripper.' if i in pickups else 'Prise enregistrée.')
    next_action = None
    if category == 'unknown':
        context_action = None
        # Le contexte seul ne rattache aucune commande à une boîte.
        single_charge = alone and i in pickups
        first_error = bisect_right(movement, rows[i][0], key=lambda row: row[0])
        next_error = movement[first_error] if first_error < len(movement) else None
        if next_error and (next_error[3] != epoch or next_error[2] is None
                or not 0 <= next_error[2] - tick <= _POST_PICK_WINDOW
                or stop < len(rows) and next_error[0] >= rows[stop][0]):
            next_error = None
        error_is_attributed = False
        for j in range(i + 1, stop):
            raw = rows[j][1]
            command = _FOLLOWUP_COMMAND.search(raw)
            measure = _MEASURE.search(raw)
            get = _GET.search(raw)
            other_command = _OTHER_COMMAND.search(raw)
            turn = _TURN_OK in raw or _TURN_ERROR in raw
            if next_error and next_error[0] < rows[j][0]:
                error_is_attributed = single_charge
                break
            if not (command or other_command or measure or turn):
                continue
            kind = command[1].upper().split('-')[0] if command else 'other'
            reply = _command_reply(rows, j, stop) if command or other_command else None
            attributable = measure and int(measure[1]) == id_b or single_charge and turn
            if attributable and not tracked:
                tracked = kind, j, reply
                break
            if context_action is None:
                context_action = kind, j, reply
            if get or (command or other_command) and not attributable:
                single_charge = False
        else:
            error_is_attributed = single_charge
        action = tracked or context_action
        if failure:
            kind, _, indices = failure
            proofs = [rows[j] for j in sorted(set(indices))]
            if next_error and proofs[0][0] < next_error[0] < proofs[-1][0]:
                proofs.insert(1, next_error)
            next_action = dict(kind=f'{kind}_failed', attributed=True,
                               evidence=[_observation(name, line, stamp, text) for line, text, stamp, _ in proofs])
        elif next_error and (error_is_attributed or not tracked) and (not action or next_error[0] < rows[action[1]][0]):
            line, text, stamp, _ = next_error
            next_action = dict(kind='movement_error', attributed=error_is_attributed,
                               evidence=[_observation(name, line, stamp, text)])
        elif i in open_picks and (not tracked or tracked[2] is None or tracked[0] == 'other'):
            indices = sorted({tracked[1], len(rows)-1}) if tracked else [len(rows)-1]
            next_action = dict(kind='end_of_trace', attributed=True,
                               evidence=[_observation(name, line, stamp, raw)
                                         for line, raw, stamp, _ in (rows[j] for j in indices)])
        elif action:
            kind, index, reply, *extra = action
            proofs = [rows[j] for j in (index, reply, *extra) if j is not None]
            if reply is not None and next_error and rows[index][0] < next_error[0] < rows[reply][0]:
                proofs.insert(1, next_error)
            elif reply is None and next_error and rows[index][0] < next_error[0]:
                start = rows[index][2]
                if start is not None and next_error[2] - start <= _COMMAND_WINDOW and all(
                        not _OTHER_COMMAND.search(rows[j][1]) for j in range(index + 1, stop)
                        if rows[j][0] < next_error[0]):
                    proofs.append(next_error)
            next_action = dict(kind=kind, attributed=tracked is not None,
                               evidence=[_observation(name, line, stamp, text) for line, text, stamp, _ in proofs])
    return {'category': category, 'destination': destination, 'id_b': id_b,
            'subtype': subtype, 'command_key': command_key, 'failure_key': failure[:2] if failure else None,
            'remesured': remesured, 'plateau': turned is not None, 'plateau_error': turn_error is not None,
            'at': time_out, 'tick': tick, 'last_step': last_step,
            'next_action': next_action,
            'proof': [_observation(name, line, stamp, text) for line, text, stamp in
                      sorted([rows[j][:3] for j in set(wanted)] + observations, key=itemgetter(0))]}


def _summarize_thresholds(measurements, limits, decisions):
    snapped = [row for row in measurements if 'snapped' in row]
    result = {}
    if snapped:
        maxima = [max(abs(row['delta'][axis]) for row in snapped) for axis in range(3)]
        outside = [row for row in measurements if 'valid' in row and 'snapped' not in row
                   and any(abs(value) > limit for value, limit in zip(row['delta'], maxima))]
        extremes = [max(snapped, key=lambda row: (abs(row['delta'][axis]), row['proof']['alpha_line']))
                    for axis in range(3)]
        proofs = {row['proof']['alpha_line']: row for row in extremes}
        result['alpha'] = {'count': len(snapped), 'limits': maxima, 'outside_valid': len(outside),
                           'proofs': [dict(row['proof'], text=f"{row['proof']['text']} · {row['snapped']['text']}")
                                      for row in sorted(proofs.values(), key=lambda row: -row['proof']['alpha_line'])],
                           'valid_proofs': [dict(row['proof'], text=f"{row['proof']['text']} · {row['valid']['text']}")
                                            for row in reversed(outside[-3:])]}
    if limits:
        result['gabarit'] = {'count': len(limits), 'proofs': limits[-3:][::-1]}
    if decisions:
        result['omega'] = {'count': len(decisions),
                           'limits': [max(abs(deltas[axis]) for deltas, _, _ in decisions) for axis in range(3)],
                           'proofs': [proof for _, _, proof in sorted(decisions, key=lambda item: item[1] or 0,
                                                                  reverse=True)[:3]]}
    return result


def _companion_files(sources, manual_paths):
    from Models.trace_archive import archive_root

    manual = {Path(item).resolve() for item in manual_paths}
    source_paths = {Path(source['filepath']).resolve() for source in sources}
    paths = set(manual)
    roots = {archive_root(path) for path in source_paths} - {None}
    directories = {path.parent for path in source_paths if not any(path.is_relative_to(root) for root in roots)}
    for directory in directories | roots:
        try:
            children = directory.rglob('*') if directory in roots else directory.iterdir()
            paths.update(child.resolve() for child in children if child.suffix.casefold() in _EXTENSIONS
                         and child.is_file())
        except OSError:
            continue
    for path in sorted(paths - source_paths, key=lambda path: str(path).casefold()):
        try:
            # Les lots SAV séparent les deux familles même sans en-tête Oméga.
            sav_omega = (path.name.casefold().startswith('tracomega')
                         and not path.name.casefold().startswith('tracomegaperm')
                         and path.parent.name == 'Omega' and path.parent.parent in roots
                         and any(src.parent == path.parent.parent / 'Alpha' for src in source_paths))
            if path in manual or sav_omega or looks_like_omega(path):
                yield path, path in manual
        except OSError:
            continue


def _repass_step(pick, reading):
    alpha_proof = [reading['proof']] if reading else []
    if pick is None:
        return dict(category='read', id_alpha=reading['id_alpha'], time=reading['proof']['time'],
                    alpha_proof=alpha_proof, proof=[])
    alpha_proof.append(dict(file=pick['file'], line=pick['source_line'], alpha_line=pick['line'],
                            time=pick['time'], text=pick['proof_text']))
    outcome = pick['outcome'] or {}
    return dict(category=pick['category'], id_alpha=pick['id_alpha'],
                time=_clock(outcome.get('at')) or pick['time'],
                destination=outcome.get('destination', ''), last_step=outcome.get('last_step', ''),
                alpha_proof=alpha_proof, proof=outcome.get('proof', []))


def _same_measures(first, second):
    """Mêmes dimensions, poids, produit et lot, aux écarts de mesure près ; une information absente n'oppose rien."""
    if any(abs(a - b) > _SIZE_TOLERANCE for a, b in zip(first['size'], second['size'])):
        return False
    if first['weight'] and second['weight'] and abs(first['weight'] - second['weight']) > _WEIGHT_TOLERANCE:
        return False
    if any(first[key] and second[key] and first[key] != second[key] for key in ('product', 'lot', 'serial')):
        return False
    # Le lot vient du même code que la série : lu sur les deux boîtes, il donne aussi leur série ou son absence.
    return not (first['lot'] and second['lot']) or first['serial'] == second['serial']


def _measured_returns(deposits, passages, taken):
    """Cherche le retour des boîtes sans suite par numéro de série ; à défaut, dit pourquoi il manque."""
    arrivals, last, seen = defaultdict(list), {}, set()
    for passage in passages:
        place, serial = passage['place'], passage['serial']
        last[place] = passage['tick']
        # Une série déjà vue désigne une autre boîte, suivie de son côté.
        known = serial and (place, serial) in seen
        if serial:
            seen.add((place, serial))
        if passage['size'] and not known and id(passage['reading']) not in taken:
            arrivals[place].append(passage)
    candidates, claims = {}, Counter()
    for pick in deposits:
        passage = pick['passage']
        if passage and passage['size']:
            rows = arrivals[passage['place']]
            start = bisect_left(rows, passage['deposit'] + _REPASS_SHORTEST, key=itemgetter('tick'))
            stop = bisect_right(rows, passage['deposit'] + _REPASS_WINDOW, key=itemgetter('tick'))
            # Une boîte lue par la caméra avant le dépôt était déjà dans l'Alpha : ce n'est pas celle-ci.
            found = candidates[pick['line']] = [
                row for row in rows[start:stop] if _same_measures(passage, row)
                and not (row['reading'] and row['reading']['tick'] <= passage['deposit'])]
            if found:
                claims[id(found[0])] += 1
    links, reasons = {}, {}
    for pick in deposits:
        passage, line = pick['passage'], pick['line']
        end = last.get(passage['place']) if passage else None
        if found := candidates.get(line):
            # Une même boîte peut revenir plusieurs fois, si chaque passage finit lui aussi en zone de retour.
            single = all(before['deposit'] is not None and before['deposit'] < after['tick']
                         for before, after in zip(found, found[1:]))
            if single and claims[id(found[0])] == 1:
                links[line] = found[0]
            else:
                reasons[line] = 'similar'
        elif end is not None and end < passage['deposit'] + _REPASS_WINDOW:
            reasons[line] = 'ended'
        elif pick['reading'] or passage and passage['serial']:
            reasons[line] = 'serial_unseen'
        elif line in candidates and end is not None:
            reasons[line] = 'not_seen'
    return links, reasons


def _repass_chains(picks, readings, passages, returned_count):
    """Suit chaque boîte après un dépôt en zone de retour Alpha, par sa série puis par ses mesures."""
    by_serial, candidates = defaultdict(list), defaultdict(list)
    by_line = {pick['line']: pick for pick in picks}
    for reading in readings:
        by_serial[reading['key']].append(reading)
    for rows in by_serial.values():
        rows.sort(key=itemgetter('tick'))
    for pick in picks:
        if pick['category'] != 'returned' or not pick['reading'] or pick['outcome']['at'] is None:
            continue
        after = pick['outcome']['at']
        rows = by_serial[pick['reading']['key']]
        position = bisect_right(rows, after, key=itemgetter('tick'))
        if position == len(rows):
            continue
        reading = rows[position]
        line = reading['proof']['alpha_line']
        if (line <= pick['line'] or reading['id_alpha'] == pick['id_alpha']
                or (position + 1 < len(rows) and rows[position + 1]['tick'] == reading['tick'])):
            continue
        candidates[line].append((pick['line'], reading))

    # Une relecture ne peut prolonger simultanément deux retours.
    successors = dict(matches[0] for matches in candidates.values() if len(matches) == 1)
    certain = len(successors)
    deposits = []
    for pick in picks:
        if pick['category'] == 'returned' and pick['outcome']['at'] is not None:
            if pick['passage']:
                pick['passage']['deposit'] = pick['outcome']['at']
            if pick['line'] not in successors:
                deposits.append(pick)
    probable, reasons = _measured_returns(deposits, passages, {id(reading) for reading in successors.values()})
    successors.update(probable)
    incoming = {reading.get('pick_line') for reading in successors.values()}
    stored_chains = stored_probable = 0
    chains = []
    for line in successors.keys() - incoming:
        first = by_line[line]
        steps = [_repass_step(first, first['reading'])]
        measured = False
        while reading := successors.get(line):
            step = _repass_step(by_line.get(reading.get('pick_line')), reading)
            if line in probable:
                step['probable'] = measured = True
            line = reading.get('pick_line')
            steps.append(step)
        if steps[-1]['category'] == 'stored':
            stored_probable += measured
            stored_chains += not measured
        chains.append(dict(steps=steps))
    chains.sort(key=lambda chain: chain['steps'][-1]['alpha_proof'][-1]['alpha_line'], reverse=True)

    unknown = [pick for pick in reversed(picks) if pick['category'] == 'returned' and pick['line'] not in successors]
    return dict(linked_returns=certain, probable_returns=len(probable), stored_chains=stored_chains,
                probable_stored_chains=stored_probable,
                unknown_returns=returned_count - len(successors), chains=chains[:_PROOF_LIMIT],
                unknown_examples=[_repass_step(pick, pick['reading']) for pick in unknown[:_PROOF_LIMIT]]
                ), successors, probable, reasons


def analyze_rangements(sources, manual_paths=(), *, include_alpha_only=True, reading=None):
    from Models.trace_archive import archive_root
    """Conserve tous les retours Alpha et des exemples bornés pour les autres issues."""
    companions = list(_companion_files(sources, manual_paths))
    if not companions and not include_alpha_only:
        return None
    companion_names = Counter(path.name.casefold() for path, _ in companions)
    named = []
    for path, _ in companions:
        root = archive_root(path) if companion_names[path.name.casefold()] > 1 else None
        named.append((path, path.relative_to(root).as_posix() if root else path.name))
    if reading is not None:
        # Les auxiliaires avancent pendant la lecture de la trace Alpha.
        reading.start(named)
    picks, measurements, limits, decisions, readings, passages = [], [], [], [], [], []
    pick_sources = []
    issues = []
    for source in sources:
        path = Path(source['filepath'])
        name = source.get('name') or path.name
        try:
            before = _source_stat(path)
            if source.get('source_stat', before) != before:
                issues.append(f'Source Alpha modifiée depuis le chargement : {name}')
                continue
            source_reads, source_passages = [], []
            rows, observed, gabarit = _alpha_source(source, replay_reads=source_reads, t5_passages=source_passages)
            if _source_stat(path) != before:
                issues.append(f'Source Alpha modifiée pendant la lecture : {name}')
                continue
        except OSError:
            issues.append(f'Source Alpha illisible : {name}')
            continue
        picks.extend(rows)
        measurements.extend(observed)
        limits.extend(gabarit)
        readings.extend(source_reads)
        passages.extend(source_passages)
        pick_sources.append({'filepath': str(path.resolve()), 'line_offset': source.get('line_offset', 0),
                             'source_stat': before,
                             'lines': [(row['source_line'], row['id_alpha']) for row in rows]})
    alpha_by_key = defaultdict(list)
    for pick in picks:
        alpha_by_key[_pick_key(pick)].append(pick)
    matches, files = defaultdict(list), []
    contents = (reading.results() if reading is not None else
                (read_companion(path, name) for path, name in named))
    for (path, manual), (_, name), (state, data, tracked_gripper) in zip(companions, named, contents):
        if state == 'changed':
            issues.append(f'Source Oméga modifiée pendant la lecture : {path.name}')
            continue
        if state == 'unreadable':
            issues.append(f'Source Oméga illisible : {path.name}')
            continue
        pairings = []
        for order, pick in enumerate(data[1] if data else ()):
            candidates = _candidates(alpha_by_key, pick)
            if len(candidates) == 1:
                pairings.append((order, pick, candidates[0]))
        anchored = {alpha['line'] for _, _, alpha in pairings}
        known_channel = any(alpha['channel'] is not None for _, _, alpha in pairings)
        if len(anchored) < (1 if manual or known_channel else 2):
            if manual:
                issues.append(f'Aucune prise Alpha retrouvée dans {path.name}')
            continue
        for order, pick, alpha in pairings:
            if alpha['channel'] is None:
                alpha.setdefault('observed_channels', set()).add(pick['channel'])
            matches[alpha['line']].append(_outcome(name, data, order, pick, tracked_gripper))
        files.append(name)
        decisions.extend(data[4])

    counts, examples = dict.fromkeys(_OUTCOMES, 0), defaultdict(list)
    remeasure_count = plateau_count = remesure_alone = 0
    covered = 0
    channels = defaultdict(set)
    for pick in picks:
        channels[pick['source']].update(pick.get('observed_channels', ()))
    for alpha in reversed(picks):
        choices = matches.get(alpha['line'], [])
        category = 'unmatched'
        proof = None
        if choices:
            covered += 1
            category = 'unknown'
            # Des copies cohérentes peuvent fournir des preuves différentes de la même prise.
            compatible = {(p['id_b'], p['tick']) for p in choices}
            proven = [p for p in choices if p['category'] != 'unknown']
            specific = {(p['category'], p['destination']) for p in proven}
            failed_commands = {p['failure_key'] for p in choices if p['failure_key']}
            contradictory = any(p['command_key'] in failed_commands for p in proven)
            if (len(channels[alpha['source']]) <= 1 and len(compatible) == 1
                    and len(specific) <= 1 and not contradictory):
                proof = max(proven or choices, key=lambda p: len(p['proof']))
                category = proof['category']
        counts[category] += 1
        alpha.update(category=category, outcome=proof)
        if category == 'unknown' and proof:
            actions = [choice['next_action'] for choice in choices if choice['next_action']]
            linked = [action for action in actions if action['attributed'] and action['kind'] != 'end_of_trace']
            if len({action['kind'] for action in linked}) > 1:
                alpha['next_action'] = dict(max(linked, key=lambda action: len(action['evidence'])), attributed=False)
            elif actions:
                alpha['next_action'] = max(linked or actions, key=lambda action: len(action['evidence']))
        if category == 'stored' and proof:
            remeasure_count += int(proof['remesured'])
            plateau_count += int(proof['plateau'])
            remesure_alone += int(proof['remesured'] and not proof['plateau'])
    repasses, successors, probable, reasons = _repass_chains(picks, readings, passages, counts['returned'])
    picks_by_line = {pick['line']: pick for pick in picks}
    unknown_followups = {}
    destination_breakdowns = {}
    for alpha in reversed(picks):
        category, proof = alpha['category'], alpha['outcome']
        action = alpha.get('next_action')
        family = None
        if category == 'unknown':
            kind = action['kind'] if action and action['attributed'] else 'unattributed'
            family = unknown_followups.setdefault(kind, dict(count=0, examples=[]))
        elif category in ('stored', 'omega_return', 'returned'):
            groups = destination_breakdowns.setdefault(category, {})
            family = groups.setdefault(proof['subtype'], dict(count=0, examples=[]))
        if family is not None:
            family['count'] += 1
        if category != 'returned' and len(examples[category]) >= _PROOF_LIMIT and (
                family is None or len(family['examples']) >= _PROOF_LIMIT):
            continue
        sample = {key: alpha[key] for key in ('line', 'source_line', 'file', 'time', 'id_alpha')}
        if category in ('returned', 'unknown'):
            sample['alpha_proof'] = [{'file': alpha['file'], 'line': alpha['source_line'],
                                      'time': alpha['time'], 'text': alpha['proof_text']}]
        if proof:
            sample.update((key, proof[key]) for key in ('destination', 'id_b', 'remesured', 'plateau',
                                                        'plateau_error', 'proof', 'last_step'))
            if category == 'returned':
                reading = successors.get(alpha['line'])
                later = picks_by_line.get(reading.get('pick_line')) if reading else None
                sample['after_return'] = (later['category'] if later else 'read' if reading else
                                          reasons.get(alpha['line'], 'unlinked'))
                if later:
                    sample['repass'] = {key: later[key] for key in ('id_alpha', 'time', 'line')}
                elif reading:
                    sample['repass'] = dict(id_alpha=reading['id_alpha'], time=reading['proof']['time'],
                                            line=reading['proof']['alpha_line'])
                if alpha['line'] in probable:
                    sample['after_probable'] = True
                    sample['repass']['measures'] = [[*row['size'], row['weight']] for row in (alpha['passage'], reading)]
        if category == 'unknown':
            if action:
                sample['next_action'] = action
            if 'authorization' in alpha:
                sample['alpha_proof'].append(alpha['authorization'])
            if not proof and (choices := matches.get(alpha['line'])):
                sample['last_step'] = 'Attribution Oméga ambiguë.'
                sample['proof'] = max(choices, key=lambda choice: len(choice['proof']))['proof'][:3]
        if len(examples[category]) < _PROOF_LIMIT:
            examples[category].append(sample)
        if family is not None and (category == 'returned' or len(family['examples']) < _PROOF_LIMIT):
            family['examples'].append(sample)
    for family in destination_breakdowns.get('returned', {}).values():
        family['examples'].sort(key=lambda row: picks_by_line[row['line']]['tick'], reverse=True)
    permissions = [dict(proof, id_alpha=alpha['id_alpha'],
                        alpha_line=alpha['line'] - alpha['source_line'] + proof['line'])
                   for alpha in picks if (proof := alpha.get('authorization'))]
    permissions.sort(key=lambda proof: -proof['alpha_line'])
    return {'picks': len(picks), 'covered': covered, 'counts': counts, 'files': files,
            'unknown_followups': unknown_followups, 'destination_breakdowns': destination_breakdowns,
            'issues': issues, 'examples': dict(examples) if covered else {},
            '_alpha_pick_sources': pick_sources,
            '_alpha_destinations': [(alpha['id_alpha'], alpha['category']) for alpha in picks],
            'stored_remeasured': remeasure_count, 'stored_plateau': plateau_count,
            'stored_remeasured_without_plateau': remesure_alone, 'repass_count': repasses['linked_returns'],
            'repasses': repasses,
            'authorization_count': len(permissions),
            'authorization_examples': permissions[:_PROOF_LIMIT],
            'thresholds': _summarize_thresholds(measurements, limits, decisions)}
