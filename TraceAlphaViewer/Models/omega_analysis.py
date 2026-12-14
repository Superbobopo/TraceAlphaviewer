"""Rapproche les prises Alpha et le trajet journalisé par Oméga."""

from bisect import bisect_right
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
_PUT = re.compile(r'GRIPPER PUTE 1x .*?Code:(\S+) .*face:\d+ ([A-K]\d+)\s*$', re.I)
_SHELF_PUT = re.compile(r'GRIPPER PUTE (\d+)x .*?Code:(\S+) .*face:\d+ ([A-K]\d+)\s*$', re.I)
_GET = re.compile(r'GRIPPER GET(?:\s+\[[^\]]+\])?\s+(\d+)x\b', re.I)
_GRIPPER_CONTENT = 'avant op. PacksOnGripper:'
_PACK = re.compile(r'\[\d+-([^\[(]+(?:\[[^\]]+\])?)\(\d+x\d+x(\d+)\b')
_EMPTY = re.compile(r"demande au gripper de vider tous ces produits .*sortie (\d+)\b", re.I)
_ROBOT_RETURN = "vide toutes ces boites dans la 'zone de retour'"
_ACK = re.compile(r"rep\s*=\s*'OK'", re.I)
_REPLY = re.compile(r'\brep\s*=')
_PUT_READ = re.compile(r'\(PUTE\):\s*[1-9]\d*x\d+x[1-9]\d*', re.I)
_PUT_LENGTH = re.compile(r'\(PUTE\):\s*\d+x\d+x(\d+)', re.I)
_EMPTY_COMMAND = re.compile(r'\bGRIPPER EMPTY(?:-[A-Z]+)?\s+1x\b', re.I)
_EMPTY_LENGTH = re.compile(r'-->\s*[1-9]\d* mm de boite\(s\) vu', re.I)
_EMPTY_ZERO = re.compile(r'Aucune boite vue par la fonction EMPTY|-->\s*0 mm de boite\(s\) vu', re.I)
_MEASURE = re.compile(r'SAE:demande mesure boite .*?\bid=(\d+)\b', re.I)
_MEASURE_UPDATE = re.compile(r'MAJ des dimensions de la boite sur le gripper \(id:(\d+) idA:(\d+)\b', re.I)
_MEASURE_OK = re.compile(r'dimensions \(lxHxL\) correctes \(mesure-BdD\) dl=(-?\d+) dH=(-?\d+) dL=(-?\d+)', re.I)
_TURN_OK = 'fin retournement boite sur le plateau tournant (Ok)'
_TURN_ERROR = 'défaut sur le PLATEAU TOURNANT'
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
_FOLLOWUP_CODE = re.compile(r'\bCode:(\S+)', re.I)
_OTHER_COMMAND = re.compile(r'\bGRIPPER\s+([A-Z]+(?:-[A-Z]+)?)\b')
_REPASS_WINDOW = 30 * 60 * 10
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


def _alpha_source(source, *, replay_reads=None):
    path = Path(source['filepath'])
    match = _ALPHA_NAME.match(path.name)
    channel = int(match[1]) if match else None
    offset = source.get('line_offset', 0)
    name = source.get('name') or path.name
    picks, measurements, limits = [], [], []
    active, camera, serial_at_t5 = {}, {}, {}
    pending = history = None
    old_epoch = previous_tick = None
    segment = 0
    for line, raw, tick, epoch in _dated_rows(path):
        if epoch != old_epoch or (tick is not None and previous_tick is not None and tick // 10 < previous_tick // 10):
            active.clear()
            camera.clear()
            serial_at_t5.clear()
            pending = history = None
            segment += 1
        old_epoch, previous_tick = epoch, tick
        if 'ation de la boite' in raw and (create := _CREATE.search(raw)):
            identity = int(create[1])
            active.pop(identity, None)
            serial_at_t5.pop(identity, None)
        if _T5_CLEAR.pattern in raw or 'InitMachine: demande initialisation de T5' in raw:
            serial_at_t5.clear()
            pending = history = None
        elif 'supp' in raw.lower() and (retired := _T5_DRAIN_ROW.search(raw) or _T5_REMOVED_ID.search(raw)):
            serial_at_t5.pop(int(retired[1]), None)
        if 'T5-DEL-PACK' in raw and (pick := _PICK.search(raw)):
            identity = int(pick[2])
            reading = serial_at_t5.pop(identity, None)
            row = {'channel': channel, 'id_alpha': identity, 'transaction': pick[1].upper(),
                   'line': offset + line, 'source_line': line, 'file': name, 'tick': tick,
                   'time': _clock(tick), 'reading': reading,
                   'source': path, 'epoch': epoch, 'proof_text': _excerpt(raw)}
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
            if min(values) > 0 and _product_reference(cip):
                pending = {'id': identity, 'cip': cip, 'line': line, 'tick': tick, 'raw': raw,
                           'delta': tuple(values[i] - values[i + 3] for i in range(3))}
                measurements.append(pending)
            if history and line - history[0] <= 8 and cip == history[1][0]:
                pair = history[1]
                reading = camera.pop(pair, None)
                if reading and tick is not None and 0 <= tick - reading['tick'] <= 3000:
                    reading['id_alpha'] = identity
                    serial_at_t5[identity] = reading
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
        if _FOLLOWUP_ERROR.search(raw):
            movement.append((line, raw, tick, epoch))
        if any(part in raw for part in (
                'T5-DEL-PACK', _GRIPPER_LOAD, 'ajout d', 'GRIPPER ', 'rep =',
                'rep=', '(PUTE)', _GRIPPER_CONTENT, 'sortie ', 'Rejet-T-Alpha', _ROBOT_RETURN,
                'mm de boite(s) vu', 'Aucune boite vue par la fonction EMPTY', 'SAE:demande mesure',
                'dimensions de la boite sur le gripper', 'dimensions (lxHxL) correctes',
                _TURN_OK, _TURN_ERROR, 'OUVERTURE DE LA TRACE', 'FERMETURE DE LA TRACE')):
            events.append((line, raw, tick, epoch))
    return events, picks, inventory, pickup_positions, decisions, movement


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


def _after_command(rows, index, stop, used_for):
    start = rows[index][2]
    for l in range(index + 1, stop):
        line, raw, tick, _ = rows[l]
        if 'GRIPPER ' in raw or tick is not None and start is not None and tick - start > _COMMAND_WINDOW:
            break
        if not _REPLY.search(raw):
            continue
        if not _ACK.search(raw):
            break
        for proof in range(l + 1, stop):
            if rows[proof][0] - line > 16 or 'GRIPPER ' in rows[proof][1]:
                break
            text = rows[proof][1]
            if (used_for == 'stored' and _PUT_READ.search(text)
                    or used_for != 'stored' and _EMPTY_LENGTH.search(text)):
                return l, proof
        break
    return None


def _command_reply(rows, index, stop):
    start = rows[index][2]
    epoch = rows[index][3]
    for position in range(index + 1, stop):
        _, text, tick, region = rows[position]
        if (region != epoch or 'GRIPPER ' in text or _GRIPPER_LOAD in text
                or start is not None and tick is not None and tick - start > _COMMAND_WINDOW):
            return None
        if _REPLY.search(text):
            return position
    return None


def _packs_before_reply(rows, command, reply):
    return next((_PACK.findall(rows[index][1]) for index in range(command + 1, reply)
                 if _GRIPPER_CONTENT in rows[index][1]), None)


def _shelf_deposits(data):
    """Lie un PUT à la charge complète prédite par les GET et observée avant la commande."""
    rows, picks, *_ = data
    by_index = {pick['index']: pick for pick in picks}
    carried, anchors, deposits, pickups, followups = {}, {}, {}, {}, {}
    loaded = {}
    previous_epoch = None
    for index, (_, raw, tick, epoch) in enumerate(rows):
        if epoch != previous_epoch:
            loaded = {}
            carried.clear()
            anchors.clear()
            previous_epoch = epoch
        if _GRIPPER_LOAD in raw:
            loaded = {int(id_b): cip for id_b, cip in _LOAD.findall(raw)}
        if get := _GET.search(raw):
            reply = _command_reply(rows, index, len(rows))
            if reply is None or not _ACK.search(rows[reply][1]) or len(loaded) != int(get[1]):
                carried.clear()
                anchors.clear()
                loaded = {}
                continue
            observed = _packs_before_reply(rows, index, reply)
            if Counter(cip for cip, _ in observed or []) != Counter(cip for cip, _, _ in carried.values()):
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
        if (operation := _FOLLOWUP_COMMAND.search(raw)) and carried and anchors:
            reply = _command_reply(rows, index, len(rows))
            code = _FOLLOWUP_CODE.search(raw)
            selected = [id_b for id_b, box in carried.items() if not code or box[0] == code[1]]
            observed = _packs_before_reply(rows, index, reply) if reply is not None else None
            charge_confirmed = observed is not None and Counter(cip for cip, _ in observed) == Counter(
                box[0] for box in carried.values())
            if len(selected) == int(operation[2]) and (len(carried) == 1 or charge_confirmed):
                for id_b in selected:
                    anchor = anchors.get(id_b)
                    if anchor and tick is not None and 0 <= tick - anchor['tick'] <= _POST_PICK_WINDOW:
                        followups.setdefault(anchor['index'], (operation[1].upper().split('-')[0], index, reply))
        if 'GRIPPER ' not in raw or not any(token in raw for token in (' PUTE', ' PUTA', ' EMPTY')):
            continue
        if put := _SHELF_PUT.search(raw):
            reply = _command_reply(rows, index, len(rows))
            # Le code choisit la commande, les IdB restent ceux suivis depuis les GET.
            selected = [id_b for id_b, box in carried.items() if box[0] == put[2]]
            if reply is not None and _ACK.search(rows[reply][1]) and len(selected) == int(put[1]):
                observed = _packs_before_reply(rows, index, reply)
                confirmed = _after_command(rows, index, len(rows), 'stored')
                if (observed and confirmed
                        and Counter(cip for cip, _ in observed) == Counter(box[0] for box in carried.values())):
                    length = int(_PUT_LENGTH.search(rows[confirmed[1]][1])[1])
                    sizes = [int(size) for cip, size in observed if cip == put[2]]
                    if len(sizes) == 1 or length > sum(sizes) - min(sizes):
                        for id_b in selected:
                            pick = anchors.pop(id_b, None)
                            if pick and tick is not None and pick['tick'] is not None and 0 <= tick - pick['tick'] <= _POST_PICK_WINDOW:
                                deposits[pick['index']] = (put[3], [index, *confirmed])
                            del carried[id_b]
                        loaded = {}
                        continue
        # Une dépose intermédiaire impose une nouvelle observation du contenu au prochain GET.
        carried.clear()
        anchors.clear()
        loaded = {}
    return deposits, pickups, followups


def _outcome(name, data, order, pick, deposits=None, pickups=None, followups=None):
    rows, picks, stock, positions, _, movement = data
    i, id_b, epoch, tick = (pick[key] for key in ('index', 'id_b', 'epoch', 'tick'))
    end = picks[order+1]['index'] if order+1 < len(picks) else len(rows)
    stop = end
    category, destination, terminal = 'unknown', '', []
    attempted = []
    zero_empty = None
    put_refused = False
    alone = (id_b is not None and set(pick['loaded']) == {id_b}
             and (order == 0 or picks[order-1]['index'] < pick['load_index']))
    for j in range(i + 1, end):
        _, raw, now, context = rows[j]
        if (context != epoch or now is not None and now - tick > _POST_PICK_WINDOW
                or _GRIPPER_LOAD in raw and set(int(b) for b, _ in _LOAD.findall(raw)) != {id_b}):
            stop = j
            break
    if id_b:
        later = positions[epoch, id_b]
        j = bisect_right(later, i)
        same = later[j] if j < len(later) else len(rows)
        found = next(((j, dest) for j, t, dest in stock[epoch, id_b]
                      if i < j < same and t is not None and 0 <= t - tick <= _POST_PICK_WINDOW), None)
        if found:
            j, destination = found
            category, terminal = 'stored', [j]
    if not terminal and i in (deposits or {}):
        destination, terminal = deposits[i]
        category = 'stored'
    for j in range(i + 1, stop):
        if terminal or not alone:
            break
        raw = rows[j][1]
        put = _PUT.search(raw)
        out = _EMPTY.search(raw)
        if put and put[1] == pick['loaded'][id_b]:
            attempted.append(j)
            if confirmed := _after_command(rows, j, stop, 'stored'):
                category, destination, terminal = 'stored', put[2], [j, *confirmed]
            elif (reply := _command_reply(rows, j, stop)) is not None:
                attempted.append(reply)
                put_refused = not _ACK.search(rows[reply][1])
        elif (out or _ROBOT_RETURN in raw) and j + 1 < stop and _EMPTY_COMMAND.search(rows[j + 1][1]):
            attempted.extend([j, j + 1])
            if confirmed := _after_command(rows, j + 1, stop, 'ejected'):
                destination = out[1] if out else 'Zone de retour robot'
                category = ('returned' if destination == '99' else 'ejected') if out else 'omega_return'
                terminal = [j, j + 1, *confirmed]
                if category == 'returned' and j > i + 1 and 'Rejet-T-Alpha' in rows[j - 1][1]:
                    terminal.insert(0, j - 1)
            elif (reply := _command_reply(rows, j + 1, stop)) is not None:
                attempted.append(reply)
                zero_empty = next((position for position in range(reply + 1, stop)
                                   if rows[position][0] - rows[reply][0] <= 16
                                   and _EMPTY_ZERO.search(rows[position][1])), None)
                if zero_empty is not None:
                    attempted.append(zero_empty)
    requested = measured = correct = turned = turn_error = None
    for j in range(i + 1, min(stop, terminal[0] + 1) if terminal and terminal[0] < stop else stop):
        raw = rows[j][1]
        if (request := _MEASURE.search(raw)) and int(request[1]) == id_b:
            requested = j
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
    wanted = [*(pickups or {}).get(i, []), i, *terminal]
    if category == 'unknown':
        wanted.extend(attempted[-4:])
    if turned is not None:
        wanted.append(turned)
    if turn_error is not None:
        wanted.append(turn_error)
    if remesured:
        wanted.extend((requested, correct, measured))
    last_step = ('Vidage demandé, 0 mm détecté.' if zero_empty is not None else
                 'Dépôt refusé par le gripper.' if put_refused else
                 'Remesure validée.' if remesured else
                 'Dépôt demandé.' if attempted else
                 'Prise acquittée par le gripper.' if i in (pickups or {}) else 'Prise enregistrée.')
    next_action = None
    if category == 'unknown':
        tracked = (followups or {}).get(i)
        context_action = None
        # Le contexte seul ne rattache aucune commande à une boîte.
        single_charge = alone and i in (pickups or {})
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
            code = _FOLLOWUP_CODE.search(raw)
            attributable = (measure and int(measure[1]) == id_b or
                            single_charge and (turn or command and int(command[2]) == 1
                            and (not code or code[1] == pick['loaded'][id_b])))
            if attributable and (not tracked or j < tracked[1]):
                tracked = kind, j, reply
                break
            if context_action is None:
                context_action = kind, j, reply
            if get or (command or other_command) and not attributable:
                single_charge = False
        else:
            error_is_attributed = single_charge
        action = tracked or context_action
        if next_error and (error_is_attributed or not tracked) and (not action or next_error[0] < rows[action[1]][0]):
            line, text, stamp, _ = next_error
            next_action = dict(kind='movement_error', attributed=error_is_attributed,
                               evidence=[_observation(name, line, stamp, text)])
        elif action:
            kind, index, reply = action
            proofs = [rows[j] for j in (index, reply) if j is not None]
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
            'remesured': remesured, 'plateau': turned is not None, 'plateau_error': turn_error is not None,
            'at': time_out, 'tick': tick, 'last_step': last_step,
            'next_action': next_action,
            'proof': [_observation(name, rows[j][0], rows[j][2], rows[j][1])
                      for j in sorted(set(wanted))]}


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
            if path in manual or looks_like_omega(path):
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


def _repass_chains(picks, readings, returned_count):
    """Suit les relectures univoques après un dépôt en zone de retour Alpha."""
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
        if (reading['tick'] - after > _REPASS_WINDOW or line <= pick['line']
                or reading['id_alpha'] == pick['id_alpha']
                or (position + 1 < len(rows) and rows[position + 1]['tick'] == reading['tick'])):
            continue
        candidates[line].append((pick['line'], reading))

    # Une relecture ne peut prolonger simultanément deux retours.
    successors = dict(matches[0] for matches in candidates.values() if len(matches) == 1)
    incoming = {reading.get('pick_line') for reading in successors.values()}
    stored_chains = 0
    chains = []
    for line in successors.keys() - incoming:
        first = by_line[line]
        steps = [_repass_step(first, first['reading'])]
        while reading := successors.get(line):
            line = reading.get('pick_line')
            steps.append(_repass_step(by_line.get(line), reading))
        stored_chains += steps[-1]['category'] == 'stored'
        chains.append(dict(steps=steps))
    chains.sort(key=lambda chain: chain['steps'][-1]['alpha_proof'][-1]['alpha_line'], reverse=True)

    unknown = [pick for pick in reversed(picks) if pick['category'] == 'returned' and pick['line'] not in successors]
    return dict(linked_returns=len(successors), stored_chains=stored_chains,
                unknown_returns=returned_count - len(successors), chains=chains[:_PROOF_LIMIT],
                unknown_examples=[_repass_step(pick, pick['reading']) for pick in unknown[:_PROOF_LIMIT]]), successors


def analyze_rangements(sources, manual_paths=(), *, include_alpha_only=True):
    from Models.trace_archive import archive_root
    """Produit uniquement les totaux et les preuves bornées destinés au rapport."""
    companions = list(_companion_files(sources, manual_paths))
    if not companions and not include_alpha_only:
        return None
    picks, measurements, limits, decisions, readings = [], [], [], [], []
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
            source_reads = []
            rows, observed, gabarit = _alpha_source(source, replay_reads=source_reads)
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
        pick_sources.append({'filepath': str(path.resolve()), 'line_offset': source.get('line_offset', 0),
                             'source_stat': before,
                             'lines': [(row['source_line'], row['id_alpha']) for row in rows]})
    alpha_by_key = defaultdict(list)
    for pick in picks:
        alpha_by_key[_pick_key(pick)].append(pick)
    matches, files = defaultdict(list), []
    companion_names = Counter(path.name.casefold() for path, _ in companions)
    for path, manual in companions:
        root = archive_root(path) if companion_names[path.name.casefold()] > 1 else None
        name = path.relative_to(root).as_posix() if root else path.name
        try:
            before = _source_stat(path)
            data = _omega_source(path, name)
            if _source_stat(path) != before:
                issues.append(f'Source Oméga modifiée pendant la lecture : {path.name}')
                continue
        except OSError:
            issues.append(f'Source Oméga illisible : {path.name}')
            continue
        pairings = []
        for order, pick in enumerate(data[1]):
            candidates = _candidates(alpha_by_key, pick)
            if len(candidates) == 1:
                pairings.append((order, pick, candidates[0]))
        anchored = {alpha['line'] for _, _, alpha in pairings}
        known_channel = any(alpha['channel'] is not None for _, _, alpha in pairings)
        if len(anchored) < (1 if manual or known_channel else 2):
            if manual:
                issues.append(f'Aucune prise Alpha retrouvée dans {path.name}')
            continue
        deposits, pickups, followups = _shelf_deposits(data)
        for order, pick, alpha in pairings:
            if alpha['channel'] is None:
                alpha.setdefault('observed_channels', set()).add(pick['channel'])
            matches[alpha['line']].append(_outcome(name, data, order, pick, deposits, pickups, followups))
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
            if (len(channels[alpha['source']]) <= 1 and len(compatible) == 1 and len(specific) <= 1):
                proof = max(proven or choices, key=lambda p: len(p['proof']))
                category = proof['category']
        counts[category] += 1
        alpha.update(category=category, outcome=proof)
        if category == 'unknown' and proof:
            actions = [choice['next_action'] for choice in choices if choice['next_action']]
            linked = [action for action in actions if action['attributed']]
            if len({action['kind'] for action in linked}) > 1:
                alpha['next_action'] = dict(max(linked, key=lambda action: len(action['evidence'])), attributed=False)
            elif actions:
                alpha['next_action'] = max(linked or actions, key=lambda action: len(action['evidence']))
        if category == 'stored' and proof:
            remeasure_count += int(proof['remesured'])
            plateau_count += int(proof['plateau'])
            remesure_alone += int(proof['remesured'] and not proof['plateau'])
    repasses, successors = _repass_chains(picks, readings, counts['returned'])
    picks_by_line = {pick['line']: pick for pick in picks}
    unknown_followups = {}
    for alpha in reversed(picks):
        category, proof = alpha['category'], alpha['outcome']
        action = alpha.get('next_action')
        family = None
        if category == 'unknown':
            kind = action['kind'] if action and action['attributed'] else 'unattributed'
            family = unknown_followups.setdefault(kind, dict(count=0, examples=[]))
            family['count'] += 1
        if len(examples[category]) >= _PROOF_LIMIT and (family is None or len(family['examples']) >= _PROOF_LIMIT):
            continue
        sample = {key: alpha[key] for key in ('line', 'source_line', 'file', 'time', 'id_alpha')}
        if proof:
            sample.update((key, proof[key]) for key in ('destination', 'id_b', 'remesured', 'plateau',
                                                        'plateau_error', 'proof', 'last_step'))
            if (reading := successors.get(alpha['line'])) and (later := picks_by_line.get(reading.get('pick_line'))):
                sample['repass'] = {key: later[key] for key in ('id_alpha', 'time', 'line')}
        if category == 'unknown':
            if action:
                sample['next_action'] = action
            sample['alpha_proof'] = [{'file': alpha['file'], 'line': alpha['source_line'],
                                      'time': alpha['time'], 'text': alpha['proof_text']}]
            if 'authorization' in alpha:
                sample['alpha_proof'].append(alpha['authorization'])
            if not proof and (choices := matches.get(alpha['line'])):
                sample['last_step'] = 'Attribution Oméga ambiguë.'
                sample['proof'] = max(choices, key=lambda choice: len(choice['proof']))['proof'][:3]
        if len(examples[category]) < _PROOF_LIMIT:
            examples[category].append(sample)
        if family is not None and len(family['examples']) < _PROOF_LIMIT:
            family['examples'].append(sample)
    permissions = [dict(proof, id_alpha=alpha['id_alpha'],
                        alpha_line=alpha['line'] - alpha['source_line'] + proof['line'])
                   for alpha in picks if (proof := alpha.get('authorization'))]
    permissions.sort(key=lambda proof: -proof['alpha_line'])
    return {'picks': len(picks), 'covered': covered, 'counts': counts, 'files': files,
            'unknown_followups': unknown_followups,
            'issues': issues, 'examples': dict(examples) if covered else {},
            '_alpha_pick_sources': pick_sources,
            'stored_remeasured': remeasure_count, 'stored_plateau': plateau_count,
            'stored_remeasured_without_plateau': remesure_alone, 'repass_count': repasses['linked_returns'],
            'repasses': repasses,
            'authorization_count': len(permissions),
            'authorization_examples': permissions[:_PROOF_LIMIT],
            'thresholds': _summarize_thresholds(measurements, limits, decisions)}
