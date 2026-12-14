"""Instabilite C5 et cycles non mesures, sans modifier les populations camera."""
from __future__ import annotations

from array import array
from collections import deque
from functools import lru_cache, partial
import re

from Models.trace_calendar import observation_clock, TimedObservation

_C5 = re.compile(r'\btEA-T3:.*?\bC5:([01])\b')
_PROGRESS = re.compile(r'le transfert \(EA->T3\) est termin', re.I)
_RESTART = re.compile(r'version logiciel VBalpha:', re.I)
_FINISH = re.compile(r'tT3/T4: transfert T3->T4 termin.*?longueur=([\d.,]+) mm.*?idB=(\d+)', re.I)
_NO_C6 = re.compile(r"PAS DE BOITE MESURE sur C6.*?idB=(\d+)", re.I)
_CREATE = re.compile(r"BdD: Cr\S*ation de la boite .*?IdA:(\d+)", re.I)
_ADD = re.compile(r'AjoutBtT5\.idA(\d+)\.idB(\d+)', re.I)
_MEASURE = re.compile(r'MAJ \(APRES-MESURE-LARG\).*?IdA:(\d+)', re.I)
_DELETE_REASON = re.compile(r'Suppr\. dern\. boite charg\S* car largeur lue sur T5 < 2\s*mm \(et C9=0\)', re.I)
_DELETE = re.compile(r'Suppr\. derni\S* boite transf\S*.*?IdBdD:(\d+) IdT5:(\d+)', re.I)
_VIRTUAL = re.compile(r'ajout boite virtuelle sur T3\s+(\S+)\s+(\S+)', re.I)
_C6 = re.compile(r'\bC6:1\b')
_CYCLE_RELEVANT = re.compile(
    r'version logiciel VBalpha:|T3->T4|C6|BdD:|AjoutBtT5|MAJ|Suppr\.|boite virtuelle sur T3', re.I)
_TRANSFER_STATE = re.compile(r'tT3/T4:\s+(\S+)\s+eT4:(-?\d+)')
_TRANSFER_REQUEST = re.compile(r"tT3/T4: demande le transfert de T3->T4.*?'([^']*)'", re.I)
_TRANSFER_DONE = re.compile(r'tT3/T4: transfert T3->T4 termin', re.I)
_REFUSED = re.compile(r'tT3/T4:.*?\beT4:-47\b', re.I)
_IDENTITY = re.compile(r'idCB2:.*?Nboite\s*=\s*(\d+)', re.I)
_PRODUCT = re.compile(r'idCB2:.*?R.f:([^ ]+)')
_INITIALIZE = re.compile(r'InitMachine: demande initialisation de (T[34])\b|SendCde:.*?\b(T[34])I\b', re.I)
_EJECTION = re.compile(r'tEA-T3: Demande .jection', re.I)
_LOOKUP = re.compile(r'Rech\. infos existantes BdD pour (\S+)', re.I)
_PRODUCT_INFO = re.compile(r'^\s*(?:\d+\|\d{2}:\d{2}:\d{2}\.\d+\s+)?-->\s+(.+?)\s+\d+x\d+x\d+\b')

_NO_SIGNAL, _RESTART_SIGNAL, _TRANSFER_SIGNAL = 2, 3, 4
_CYCLE_UNUSED, _CYCLE_PULSE, _CYCLE_CONTEXT = 0, 1, 2


def _c5_signal(text, lower, unicode_case):
    if ('version logiciel' in lower or unicode_case) and _RESTART.search(text):
        return _RESTART_SIGNAL
    if ('ea->t3' in lower or unicode_case) and _PROGRESS.search(text):
        return _TRANSFER_SIGNAL
    match = _C5.search(text) if 'tEA-T3:' in text and 'C5:' in text else None
    return int(match[1]) if match else _NO_SIGNAL


def _c5_candidates(text, *, with_blocks):
    lower = text.lower()
    # Les autres accents ne remplacent aucune lettre ASCII dans les motifs re.I.
    unicode_case = not text.isascii() and (
        '\u0130' in text or '\u0131' in text or '\u017f' in text or '\u212a' in text)
    common = unicode_case or 'version logiciel' in lower
    ea_done = 'le transfert (ea->t3) est termin' in lower
    ea_row = 'tea-t3:' in lower
    ea = common or ea_done or ea_row
    t4 = 't3->t4' in lower
    cycle_context = (common or t4 or ('bdd:' in lower and 'ation de la boite' in lower)
                     or 'pas de boite mesure sur c6' in lower or 'ajoutbtt5' in lower or 'maj' in lower
                     or 'suppr.' in lower or 'boite virtuelle sur t3' in lower)
    cycle = _CYCLE_CONTEXT if cycle_context else _CYCLE_PULSE if 'C6:1' in text else _CYCLE_UNUSED
    signal = _c5_signal(text, lower, unicode_case) if ea else _NO_SIGNAL
    if not with_blocks:
        return signal, False, cycle, False
    transfer_state = 'tt3/t4:' in lower
    transfer_marker = transfer_state and ('demande le transfert de t3->t4' in lower
                                          or 'transfert t3->t4 termin' in lower)
    reader = 'idcb2:' in lower and ('nboite' in lower or ('R' in text and 'f:' in text))
    block_context = (common or ea_done or (ea_row and 'demande' in lower and 'jection' in lower)
                     or transfer_marker or reader or 'rech. infos existantes bdd pour' in lower
                     or ('-->' in text and _PRODUCT_INFO.search(text) is not None))
    # Un état T4 ordinaire sert seulement à fermer un blocage en cours.
    can_start_block = block_context or 'ERREUR-TRSF-T3-T4' in text or 'et4:-47' in lower
    initialization = ('initmachine: demande initialisation de' in lower
                      or ('sendcde:' in lower and ('t3i' in lower or 't4i' in lower)))
    block = can_start_block or transfer_state or initialization
    return signal, block, cycle, can_start_block


def c5_is_critical(metrics):
    return bool(metrics.get('suspect_cycle_count') or metrics.get('blocked_transfer_count'))


def _blocked_transfers(observations, signal_episodes):
    """L'etat logiciel porte le blocage, independamment du retour d'un eT positif."""
    blocks, active = [], None
    request = identity = product = arrival = ejection = lookup = None
    context = 0
    previous_line = -1
    last_initialization = last_error = None

    def close(reason, boundary=None, recovered=False):
        nonlocal active, last_initialization, last_error
        if active is None:
            return
        duration = max(0, active['end_time'] - active['start_time'])
        unstable = any(episode['context'] == active['context'] and any(
            start <= active['refusal_time'] <= end for start, end in episode.get('instability_windows', []))
            for episode in signal_episodes) if active['refusal_time'] is not None else False
        if duration >= 120 or unstable:
            active.update(end_time_str=last_error['time_str'],
                          duration_seconds=duration, instability_confirmed=unstable,
                          end_reason=reason, recovered=recovered)
            if boundary:
                active['sources']['reprise confirmee' if recovered else 'fin du contexte'] = boundary['line']
            active['sources']['derniere erreur observee'] = active['last_line']
            blocks.append(active)
        active = None
        last_initialization = last_error = None

    for line, text, state, obs in observations(lambda: active is not None):
        if line <= previous_line:
            continue
        previous_line = line
        lower = obs.lower
        unicode_case = not text.isascii()
        if obs.previous is not None:
            close('Interruption des observations ; reprise non confirmée', obs.previous)
            context += 1
            request = identity = product = arrival = ejection = lookup = None
        if ('version logiciel' in lower or unicode_case) and _RESTART.search(text):
            close('Redémarrage logiciel ; reprise non confirmée', obs)
            context += 1
            request = identity = product = arrival = ejection = lookup = None
            continue
        if ('tea-t3:' in lower or unicode_case) and _EJECTION.search(text):
            ejection = obs
        match = _LOOKUP.search(text) if 'rech.' in lower or unicode_case else None
        if match:
            lookup = dict(obs, barcode=match[1], name='')
        if (lookup and '-->' in text and 0 <= obs['time'] - lookup['time'] <= 2
                and (match := _PRODUCT_INFO.search(text))):
            lookup.update(name=match[1], source_line=line)
        if ('ea->t3' in lower or unicode_case) and _PROGRESS.search(text):
            # Un nouvel arrivant ne remplace pas l'identite du transfert deja bloque.
            arrival = dict(obs, ejection_line=ejection['line'] if ejection and
                           0 <= obs['time'] - ejection['time'] <= 120 else 0)
            identity = product = ejection = None
        match = _PRODUCT.search(text) if 'idcb2:' in lower or unicode_case else None
        if match:
            name = lookup.get('name', '') if lookup and lookup['barcode'] == match[1] and \
                0 <= obs['time'] - lookup['time'] <= 2 else ''
            product = dict(obs, barcode=match[1], name=name)
        match = _IDENTITY.search(text) if 'idcb2:' in lower or unicode_case else None
        if match:
            identity = dict(obs, id_b=int(match[1]), product=product)
        transfer_line = 'tt3/t4:' in lower or unicode_case
        match = (_TRANSFER_REQUEST.search(text) if transfer_line and (
            unicode_case or 'demande le transfert de t3->t4' in lower) else None)
        if match:
            request = dict(obs, reference=match[1], identity=identity, arrival=arrival)
            if active is not None:
                active['sources'].setdefault('nouvelle demande sans reprise prouvee', line)
        if transfer_line and (unicode_case or 'transfert t3->t4 termin' in lower) and _TRANSFER_DONE.search(text):
            close('Transfert T3→T4 explicitement terminé', obs, recovered=True)
            request = identity = product = arrival = None
            continue
        snapshot = _TRANSFER_STATE.search(text) if transfer_line else None
        refused = _REFUSED.search(text) if transfer_line and (unicode_case or 'et4:-47' in lower) else None
        in_error = bool(snapshot and snapshot[1].rstrip(',') == 'ERREUR-TRSF-T3-T4')
        if in_error or refused:
            if active is None:
                sources = {'premiere erreur T3 vers T4': line}
                candidate = request if request and 0 <= obs['time'] - request['time'] <= 120 else None
                linked = candidate.get('identity') if candidate else None
                linked_product = linked.get('product') if linked else None
                if (linked and not (0 <= candidate['time'] - linked['time'] <= 120 and
                        linked_product and linked['time'] - linked_product['time'] <= 120 and
                        linked_product['barcode'] == candidate['reference'])):
                    linked = None
                if candidate:
                    sources['demande T3 vers T4'] = candidate['line']
                    if candidate['arrival'] and 0 <= candidate['time'] - candidate['arrival']['time'] <= 120:
                        sources['arrivee EA vers T3'] = candidate['arrival']['line']
                        if candidate['arrival']['ejection_line']:
                            sources['demande ejection EA'] = candidate['arrival']['ejection_line']
                if linked:
                    sources.update(identification_CB2=linked_product['line'], identite_IdB=linked['line'])
                active = dict(first_line=line, last_line=line, start_time=obs['time'], end_time=obs['time'],
                    start_time_str=obs['time_str'], end_time_str=obs['time_str'], context=context,
                    refusal_time=None, refusal_count=0, initialization_count=0, sources=sources,
                    id_b=linked['id_b'] if linked else 0,
                    barcode=linked_product['barcode'] if linked else '', name=linked_product['name'] if linked else '',
                    kind='blocked_transfer',
                    transitions=0, suspect_cycle_count=0, virtual_creation_count=0, incomplete_cycle_count=0,
                    cycles=[], virtual_creations=[])
            last_error = obs
            active.update(last_line=line, end_time=obs['time'])
            if refused and active['refusal_time'] is None:
                active['refusal_time'] = obs['time']
                active['refusal_count'] = 1
                active['sources']['refus eT4 moins 47'] = line
            if snapshot and int(snapshot[2]) >= 0:
                active['sources'].setdefault('code moteur positif sans reprise', line)
        elif snapshot and active:
            close("Sortie de l'état d'erreur ; reprise non confirmée", obs)
        initialization = (_INITIALIZE.search(text) if active and (
            'initmachine:' in lower or 'sendcde:' in lower or unicode_case) else None)
        if initialization:
            belt = initialization[1] or initialization[2]
            command = bool(initialization[2])
            paired_request = (command and last_initialization and last_initialization[0] == belt
                              and not last_initialization[1] and 0 <= obs['time'] - last_initialization[2] <= 2)
            if not paired_request:
                active['initialization_count'] += 1
            last_initialization = (belt, command, obs['time'])
            active['sources'].setdefault('initialisation sans reprise prouvee', line)
    close('Fin de fichier ; reprise non confirmée')
    for block in blocks:
        block['detail'] = (
            f"Transfert T3→T4 bloqué du {block['start_time_str']} au {block['end_time_str']} : "
            f"{block['duration_seconds']:g} s observées, {block['refusal_count']} refus -47, "
            f"{block['initialization_count']} initialisation(s). "
            + ('Instabilité C5 associée. ' if block['instability_confirmed'] else 'Instabilité C5 non établie. ')
            + (f"Produit identifié CB2 : {block['name']} (IdB:{block['id_b']}). " if block['name'] else '')
            + block['end_reason'] + '. La présence prolongée de la même boîte reste une hypothèse.')
    return blocks


def c5_metric_text(metrics):
    if metrics.get('blocked_transfer_count'):
        count = metrics['blocked_transfer_count']
        minutes = int(metrics.get('blocked_duration_seconds', 0) // 60)
        blocks = [row for row in metrics.get('episodes', []) if row.get('kind') == 'blocked_transfer']
        recovered = blocks and all(row.get('recovered') for row in blocks)
        return (f"{count} transfert{'s' if count > 1 else ''} T3→T4 bloqué{'s' if count > 1 else ''} · "
                f"{minutes // 60} h {minutes % 60:02d} observées · "
                + ('reprise confirmée' if recovered else 'reprise non confirmée'))
    legacy = (' · Blocages T3→T4 non évalués : rechargez la trace et régénérez le rapport'
              if metrics.get('c5_metrics_version', 1) < 2 else '')
    return (f"{metrics.get('signal_episode_count', metrics['episode_count'])} épisode(s) de signal · {metrics['transitions']} bascule(s) C5 · "
            f"{metrics['suspect_cycle_count']} boîte(s) fantôme(s) probable(s) · "
            f"{metrics['virtual_creation_count']} création(s) virtuelle(s) explicite(s) · "
            f"{metrics['incomplete_cycle_count']} association(s) incomplète(s)") + legacy


def merge_c5_metrics(rows):
    keys = ('episode_count', 'transitions', 'suspect_cycle_count',
            'virtual_creation_count', 'incomplete_cycle_count', 'blocked_transfer_count',
            'blocked_duration_seconds', 'refusal_count', 'initialization_count', 'affected_cycle_count')
    return {'c5_metrics_version': min(row.get('c5_metrics_version', 1) for row in rows),
            'signal_episode_count': sum(row.get('signal_episode_count', row['episode_count']) for row in rows),
            **{key: sum(row.get(key, 0) for row in rows) for key in keys},
            'episodes': [episode for row in rows for episode in row.get('episodes', [])]}


def analyze_c5(line_states, trace_origin=None):
    clock = observation_clock(line_states, trace_origin)
    times = clock.times if clock.times is not None else array('d', clock.values(line_states))
    signal_rows, blocked_rows, cycle_rows = array('Q'), array('Q'), array('Q')
    signal_values, cycle_kinds = bytearray(), bytearray()
    previous_time, blocked_time = None, None
    blocked_line = None
    blocked_boundary = {}
    # Seuls ces marqueurs peuvent ouvrir un blocage, quelle que soit la chronologie.
    with_blocks = any('ERREUR-TRSF-T3-T4' in text or ('-47' in text and 'et4:-47' in text.lower())
                      for _, text, _ in line_states)
    candidates = lru_cache(maxsize=2048)(partial(_c5_candidates, with_blocks=with_blocks))
    strictly_ordered = getattr(line_states, 'strictly_ordered', False)
    # Indexer les faits ensemble. Les ruptures utilisent les lignes originales.
    for index, (line, text, _) in enumerate(line_states):
        seconds = times[index]
        gap = previous_time is not None and seconds - previous_time > 120
        previous_time = seconds
        signal, is_blocked, cycle_kind, _ = candidates(text)
        if gap or signal != _NO_SIGNAL:
            signal_rows.append(index)
            signal_values.append(signal)
        if gap or cycle_kind != _CYCLE_UNUSED:
            cycle_rows.append(index)
            cycle_kinds.append(_CYCLE_CONTEXT if gap else cycle_kind)
        if not with_blocks:
            continue
        if strictly_ordered:
            if gap or is_blocked:
                blocked_rows.append(index)
        elif blocked_line is None or line > blocked_line:
            if blocked_time is not None and seconds - blocked_time > 120:
                blocked_boundary[index] = blocked_index
                blocked_rows.append(index)
            elif is_blocked:
                blocked_rows.append(index)
            blocked_index, blocked_line, blocked_time = index, line, seconds

    def observe(index, boundary_index):
        line, text, state = line_states[index]
        obs = TimedObservation(clock, line, times[index], state.timestamp_str, text)
        obs.lower = text.lower()
        if boundary_index is not None:
            old_line, old_text, old_state = line_states[boundary_index]
            obs.previous = TimedObservation(clock, old_line, times[boundary_index], old_state.timestamp_str, old_text)
        return line, text, state, obs

    def blocked_observations(block_open):
        for index in blocked_rows:
            if strictly_ordered:
                boundary_index = index - 1 if index and times[index] - times[index - 1] > 120 else None
            else:
                boundary_index = blocked_boundary.get(index)
            if boundary_index is None and not block_open() and not candidates(line_states[index][1])[3]:
                continue
            yield observe(index, boundary_index)

    episodes, window = [], deque()
    current = previous_index = previous_value = last_change = None
    context = 0

    def signal_observation(index, value):
        line, text, state = line_states[index]
        proof = TimedObservation(clock, line, times[index], state.timestamp_str, text)
        proof.value = value
        return proof

    def close(reason, boundary_index=None):
        nonlocal current, previous_index, previous_value, last_change
        if current:
            current['end_reason'] = reason
            current['last'] = signal_observation(previous_index, previous_value)
            if boundary_index is not None:
                current['boundary_line'] = line_states[boundary_index][0]
            episodes.append(current)
        current = previous_index = previous_value = last_change = None
        window.clear()

    # Les relevés identiques ne créent une preuve qu'à la fermeture de l'épisode.
    for index, value in zip(signal_rows, signal_values):
        seconds = times[index]
        if index and seconds - times[index - 1] > 120:
            close('Interruption des observations supérieure à deux minutes', index - 1)
            context += 1
        if value == _RESTART_SIGNAL:
            close('Redémarrage logiciel', index)
            context += 1
            continue
        if value == _TRANSFER_SIGNAL:
            close('Transfert EA→T3 confirmé ; état de C5 à contrôler', index)
            continue
        if value == _NO_SIGNAL:
            continue
        if current and last_change is not None and seconds - last_change >= 300:
            close('Cinq minutes observées sans bascule ; réparation non attestée', index)
        if previous_index is not None and previous_value != value:
            before, after = signal_observation(previous_index, previous_value), signal_observation(index, value)
            window.append((before, after))
            last_change = seconds
            while window and seconds - window[0][1].time > 300 + 1e-6:
                window.popleft()
            if current:
                current['transitions'] += 1
            elif len(window) >= 10:
                current = {'first': window[0][0], 'context': context,
                           'transitions': len(window), 'alternations': list(window)[:2], 'instability_windows': []}
            if current and len(window) >= 10:
                spans = current['instability_windows']
                start, end = seconds - 120, seconds + 120
                if spans and start <= spans[-1][1]:
                    spans[-1][1] = end
                else:
                    spans.append([start, end])
        previous_index, previous_value = index, value
    close('Fin de trace ; résolution non observée')
    blocked = _blocked_transfers(blocked_observations, episodes) if with_blocks else []
    if not episodes and not blocked:
        return None

    # Les identites explicites lient les etapes ; le CIP ne sert jamais de cle.
    cycles, virtuals = [], []
    by_idb, by_ida = {}, {}
    creation = reason = t4_cycle = None
    last_created_id = 0
    context = 0
    pulse_key = 'impulsion C6 observée'
    for index, kind in zip(cycle_rows, cycle_kinds):
        if kind == _CYCLE_PULSE:
            if t4_cycle and not t4_cycle['id_alpha'] and pulse_key not in t4_cycle['sources']:
                line, text, _ = line_states[index]
                if _C6.search(text):
                    t4_cycle['sources'][pulse_key] = line
            continue
        boundary_index = index - 1 if index and times[index] - times[index - 1] > 120 else None
        line, text, state, obs = observe(index, boundary_index)
        if obs.previous is not None:
            by_idb.clear()
            by_ida.clear()
            creation = reason = t4_cycle = None
            last_created_id = 0
            context += 1
        if not _CYCLE_RELEVANT.search(text):
            continue
        lower = obs.lower
        unicode_case = not text.isascii()
        if ('version logiciel' in lower or unicode_case) and _RESTART.search(text):
            by_idb.clear()
            by_ida.clear()
            creation = reason = t4_cycle = None
            last_created_id = 0
            context += 1
        match = _VIRTUAL.search(text) if 'boite virtuelle sur t3' in lower or unicode_case else None
        if match:
            virtuals.append(dict(obs, reference=match[1], weight=match[2], context=context))
        match = _FINISH.search(text) if 't3->t4' in lower else None
        if match:
            id_b = int(match[2])
            old_cycle = by_idb.get(id_b)
            reused_pending = bool(old_cycle and not old_cycle['id_alpha'] and not old_cycle.get('end_line'))
            if reused_pending:
                old_cycle['ambiguous'] = True
            t4_cycle = dict(obs, id_b=id_b, id_alpha=0, context=context,
                            length=float(match[1].replace(',', '.')), missing_c6=False,
                            ambiguous=reused_pending, measured=False, complete=False,
                            sources={'transfert T3→T4': line})
            by_idb[id_b] = t4_cycle
            cycles.append(t4_cycle)
        match = _NO_C6.search(text) if 'c6' in lower and (
            unicode_case or 'pas de boite mesure sur c6' in lower) else None
        if match:
            cycle = by_idb.get(int(match[1]))
            if cycle and obs['time'] - cycle['time'] <= 120:
                cycle['missing_c6'] = True
                cycle['sources']['absence signalée sur C6'] = line
        if t4_cycle and not t4_cycle['id_alpha'] and 'C6:1' in text and _C6.search(text):
            t4_cycle['sources'].setdefault(pulse_key, line)
        match = _CREATE.search(text) if 'bdd:' in lower else None
        if match:
            id_a = int(match[1])
            old_cycle = by_ida.pop(id_a, None)
            if old_cycle:
                old_cycle['ambiguous'] = True
            creation = dict(obs, id_alpha=id_a)
            last_created_id = id_a
        match = _ADD.search(text) if 'ajoutbtt5.' in lower else None
        if match:
            id_a, id_b = map(int, match.groups())
            cycle = by_idb.get(id_b)
            if cycle and id_a in by_ida:
                cycle['ambiguous'] = True
                by_ida[id_a]['ambiguous'] = True
            if (cycle and creation and creation['id_alpha'] == id_a
                    and 0 <= obs['time'] - creation['time'] <= 2 and obs['time'] - cycle['time'] <= 120):
                if cycle['id_alpha'] or id_a in by_ida:
                    cycle['ambiguous'] = True
                else:
                    cycle['id_alpha'] = id_a
                    cycle['sources'].update({'création BdD': creation['line'], 'liaison IdA/IdB': line})
                    by_ida[id_a] = cycle
            creation = None
        match = _MEASURE.search(text) if 'maj (' in lower else None
        if match and int(match[1]) in by_ida:
            by_ida[int(match[1])]['measured'] = True
        if ('suppr.' in lower or unicode_case) and _DELETE_REASON.search(text):
            reason = dict(obs, id_alpha=creation['id_alpha'] if creation else last_created_id)
        match = _DELETE.search(text) if 'suppr.' in lower or unicode_case else None
        if match:
            id_a, id_t5 = map(int, match.groups())
            cycle = by_ida.pop(id_a, None)
            if cycle:
                cycle['sources']['suppression IdA'] = line
                cycle['end_line'], cycle['end_time'] = line, obs['time']
                if (reason and reason['id_alpha'] == id_a and 0 <= line - reason['line'] <= 10
                        and 0 <= obs['time'] - reason['time'] <= 2):
                    cycle['sources']['largeur < 2 mm et C9=0'] = reason['line']
                    cycle['complete'] = bool(id_a == id_t5 and cycle['length'] == 0
                        and cycle['missing_c6'] and not cycle['ambiguous'] and not cycle['measured'])
            reason = None

    metrics = {'c5_metrics_version': 2, 'episode_count': len(episodes) + len(blocked),
               'signal_episode_count': len(episodes), 'transitions': 0,
               'blocked_transfer_count': len(blocked),
               'blocked_duration_seconds': sum(item['duration_seconds'] for item in blocked),
               'refusal_count': sum(item['refusal_count'] for item in blocked),
               'initialization_count': sum(item['initialization_count'] for item in blocked),
               'suspect_cycle_count': 0, 'virtual_creation_count': 0, 'incomplete_cycle_count': 0,
               'episodes': []}
    examples = []
    for index, episode in enumerate(episodes, 1):
        first, last = episode['first'], episode['last']
        boundary_line = episode.get('boundary_line')
        # Une borne de contexte n'est pas une preuve de reprise ni une boite du nouvel episode.
        selected = [cycle for cycle in cycles if cycle['context'] == episode['context']
                    and first['line'] <= cycle['line'] <= last['line'] and cycle['length'] == 0]
        virtual = [item for item in virtuals if item['context'] == episode['context']
                   and first['line'] <= item['line'] <= last['line']]
        complete = sum(cycle['complete'] for cycle in selected)
        incomplete = len(selected) - complete
        sources = {'début': first['line'], 'dernière observation C5': last['line']}
        for number, (before, after) in enumerate(episode['alternations'], 1):
            sources[f'bascule {number} avant'] = before['line']
            sources[f'bascule {number} après'] = after['line']
        if boundary_line is not None:
            sources['fin du contexte'] = boundary_line
        detail = (f"Épisode {index} du {first['time_str']} au {last['time_str']} : "
                  f"{episode['transitions']} bascule(s) C5, {complete} boîte(s) fantôme(s) probable(s), "
                  f"{len(virtual)} création(s) virtuelle(s) explicite(s), {incomplete} association(s) incomplète(s). "
                  f"{episode['end_reason']}. L'absence physique et une panne de C5 ne sont pas prouvées seules.")
        item = {'first_line': first['line'], 'last_line': last['line'], 'start_time': first['time'],
                'end_time': last['time'], 'start_time_str': first['time_str'], 'end_time_str': last['time_str'],
                'duration_seconds': max(0, last['time'] - first['time']), 'transitions': episode['transitions'],
                'suspect_cycle_count': complete, 'virtual_creation_count': len(virtual),
                'incomplete_cycle_count': incomplete, 'cycles': selected, 'virtual_creations': virtual,
                'sources': sources, 'detail': detail, 'end_reason': episode['end_reason']}
        metrics['episodes'].append(item)
        for key in ('transitions', 'suspect_cycle_count', 'virtual_creation_count', 'incomplete_cycle_count'):
            metrics[key] += item[key]
        proofs = [{'line': first['line'], 'time_str': first['time_str'], 'box': '', 'barcode': '',
                   'detail': detail, 'sources': sources, 'episode': index}]
        for cycle in sorted(selected, key=lambda row: (not row['complete'], row['line'])):
            label = 'Boîte fantôme probable' if cycle['complete'] else 'Cycle non mesuré : association incomplète'
            proofs.append({'line': cycle['line'], 'time_str': cycle['time_str'],
                           'box': f"IdB:{cycle['id_b']} · IdA:{cycle['id_alpha'] or '?'}", 'barcode': '',
                           'detail': label + ' ; longueur nulle, voir les observations C6/T5.',
                           'sources': cycle['sources'], 'episode': index})
        for virtual_box in virtual:
            proofs.append({'line': virtual_box['line'], 'time_str': virtual_box['time_str'],
                           'box': '', 'barcode': virtual_box['reference'],
                           'detail': f"Création virtuelle explicite après pesée : {virtual_box['weight']}. Cause distincte à contrôler.",
                           'sources': {'création virtuelle': virtual_box['line']}, 'episode': index})
        for proof in proofs:
            proof['display_time_str'] = proof['time_str']
        examples.extend(sorted(proofs, key=lambda row: row['line'], reverse=True)[:10])
    offset = len(metrics['episodes'])
    for index, block in enumerate(blocked, offset + 1):
        metrics['episodes'].append(block)
        examples.append(dict(line=block['first_line'], time_str=block['start_time_str'],
            display_time_str=block['start_time_str'], box=f"IdB:{block['id_b']}" if block['id_b'] else '',
            barcode=block['barcode'], detail=block['detail'], sources=block['sources'], episode=index))
    selected_cycles = [cycle for episode in metrics['episodes'] for cycle in episode['cycles'] if cycle['complete']]
    affected = {(cycle['context'], 'C', cycle['line']) for cycle in selected_cycles}
    for block in blocked:
        resumed = next((cycle for cycle in selected_cycles if cycle['context'] == block['context']
                        and cycle['id_b'] == block['id_b'] and cycle['line'] ==
                        block['sources'].get('reprise confirmee')), None)
        affected.add((block['context'], 'C', resumed['line']) if resumed else
                     (block['context'], 'L', block['first_line']))
    metrics['affected_cycle_count'] = len(affected)
    ordered = sorted(enumerate(metrics['episodes'], 1), key=lambda item: item[1]['first_line'])
    numbers = {old: new for new, (old, _) in enumerate(ordered, 1)}
    metrics['episodes'] = [item for _, item in ordered]
    for sample in examples:
        sample['episode'] = numbers[sample['episode']]
    return metrics, examples
