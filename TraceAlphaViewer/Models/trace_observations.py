"""Episodes de communication et modes de lecture observes, sans dependance Tk."""
import re
from bisect import bisect_left
from functools import lru_cache
from operator import itemgetter
from Models.trace_calendar import observation_clock

OBSERVATION_CODES = {'MOTOR_COMM', 'DP_MISSING', 'CAMERA_CODE_MODE', 'TURNTABLE_COMMAND'}


def observation_metric_text(code, metrics):
    if code == 'TURNTABLE_COMMAND':
        return (f"{metrics['episode_count']} commande(s) · {metrics.get('accepted_count', 0)} acquittée(s) · "
                f"{metrics.get('refused_count', 0)} refus explicite(s) · "
                f"{metrics.get('unconfirmed_count', 0)} sans réponse reconnue")
    if code=='MOTOR_COMM':
        count=metrics['critical_episode_count']
        parts=[f"{count} interruption{'s' if count!=1 else ''} avec défaut de communication"]
        for key,label in (('recovered_episode_count','avec échanges rétablis'),
                          ('reconnected_episode_count','avec socket reconnecté seulement'),
                          ('unresolved_episode_count','sans reprise observée')):
            if metrics.get(key):parts.append(f"{metrics[key]} {label}")
        return ' · '.join(parts)
    if code=='DP_MISSING':
        return (f"{metrics['confirmed_count']} boîte(s) sans DP après identification · "
                f"{metrics['recovered_count']} récupérée(s) par relecture · "
                f"{metrics['unattributed_signal_count']} signalement(s) non attribuable(s)")
    return (f"{metrics['episode_count']} période(s) en mode 123 · "
            f"{metrics['request_count']} demande(s) de décodage · DataMatrix seul attendu (mode 1)")


def observation_is_priority(group):
    return not (group['code'] in {'MOTOR_COMM','DP_MISSING','TURNTABLE_COMMAND'} and group['severity']=='info')
_RETRY = re.compile(r"envoi cde vers StepMotors pour le (\d+)\S* essai.*?cde:'([^']+)'", re.I)
_OK = re.compile(r"Comm\.\s*OK sur StepMotors.*?cde:'([^']+)'", re.I)
_COMMAND = re.compile(r"cde:'([^']+)'", re.I)
_FAULT = re.compile(r'DEFAUT de Comm\. StepMotors|Erreur winsock \(StepMotors\)|(?:port.*non ouvert.*StepMotors|Port StepMotors NON OUVERT)|028-Avt:.*communication carte moteurs', re.I)
_CONNECT = re.compile(r'Connexion socket .*?StepMotors.*?\.Ok', re.I)
_STOP = re.compile(r'version logiciel VBalpha:|ferme TCPIP\(0\) StepMotors', re.I)
_INIT = re.compile(r'InitMachine: demande initialisation de (T[0-5])\b', re.I)
_MODE = re.compile(r'idCB([12]):.*?codes autoris\S*s:(\d+)\b', re.I)
_AUX_REQUEST = re.compile(r'\bOMEGA:MOT-AUX@([^\s\x27]+)', re.I)
_AUX_REPLY = re.compile(r'\bALPHA:MOT-AUX@([\w-]+)', re.I)
_TURNTABLE_REPLY_SECONDS = 5
_TURNTABLE_PICK_SECONDS = 30
_TURNTABLE_CYCLE_SECONDS = 120
_TURNTABLE_QUARTER_TURN = 'R@12@1@20@800@'
_TURNTABLE_DRIVE = re.compile(r'\b(M[RW]),12,([^\r\n]*?)\s+-->\s*(\S+)', re.I)
_ROBOT_STORAGE = re.compile(r'\bOMEGA:ALLOW-TRANSM-PACK@([\w-]+)@(\d+)\b', re.I)


def _aux_reply_outcome(token):
    token = token.casefold()
    if token == 'ok':
        return 'accepted'
    if token.startswith(('err', 'refus')) or token in ('nok', 'ko'):
        return 'refused'
    return 'unconfirmed'


class TurntablePickEvidence:
    """Rattache une commande sans IdA à la dernière prise du robot."""

    def __init__(self):
        self.active = False
        self.identity = None
        self.results = {}

    def start(self, creation, identity, line, state):
        self.identity = identity
        self.results[creation] = ('turntable_missing', {'prise T5': line})
        if state is None:
            return
        self.active = True
        self.creation = creation
        self.pick_time = self.previous_time = state.timestamp
        self.previous_clock = state.timestamp_str
        self.request_time = None
        self.sources = {'prise T5': line}
        self.refused = self.ambiguous = False

    def finish(self):
        if self.active:
            if self.refused:
                outcome = 'turntable_refused'
            elif self.request_time is None:
                outcome = 'turntable_missing'
            elif not self.ambiguous and 'réponse Alpha' in self.sources and 'moteur du plateau' in self.sources:
                outcome = 'turntable_corrected'
            else:
                outcome = 'turntable_unconfirmed'
            self.results[self.creation] = (outcome, self.sources)
        self.active = False
        self.identity = None

    def observe(self, line, raw, state):
        if state is None:
            return
        seconds = state.timestamp
        step = seconds - self.previous_time
        same_second = -1 < step < 0 and state.timestamp_str == self.previous_clock
        from_pick = seconds - self.pick_time
        if ((step < 0 and not same_second) or from_pick > _TURNTABLE_CYCLE_SECONDS
                or (self.request_time is None and from_pick > _TURNTABLE_PICK_SECONDS)):
            self.finish()
            return
        self.previous_time, self.previous_clock = seconds, state.timestamp_str
        if 'MOT-AUX@' in raw and (request := _AUX_REQUEST.search(raw)):
            if self.request_time is not None:
                self.ambiguous = True
            elif request[1].upper().startswith(_TURNTABLE_QUARTER_TURN):
                self.request_time = seconds
                self.sources['commande du plateau'] = line
            return
        if 'ALLOW-TRANSM-PACK@' in raw and (storage := _ROBOT_STORAGE.search(raw)):
            if int(storage[2]) != self.identity:
                if self.request_time is not None:
                    self.ambiguous = True
                    self.sources['autre IdA au rangement'] = line
            else:
                outcome = _aux_reply_outcome(storage[1])
                if outcome == 'accepted':
                    self.sources['autorisation de rangement'] = line
                elif outcome == 'refused':
                    self.refused = True
                    self.sources['refus de rangement'] = line
                else:
                    self.ambiguous = True
                if self.request_time is None:
                    self.finish()
            return
        if self.request_time is None or not -1 < seconds - self.request_time <= _TURNTABLE_REPLY_SECONDS:
            return
        if 'MOT-AUX@' in raw and (reply := _AUX_REPLY.search(raw)):
            outcome = _aux_reply_outcome(reply[1])
            if outcome == 'accepted':
                self.sources['réponse Alpha'] = line
            elif outcome == 'refused':
                self.refused = True
                self.sources['refus Alpha'] = line
        elif ',12,' in raw and (drive := _TURNTABLE_DRIVE.search(raw)):
            if drive[2].strip() == '1,20,800' and drive[1].upper() == 'MR' and drive[3].casefold() == 'ok':
                if 'réponse Alpha' in self.sources:
                    self.sources['moteur du plateau'] = line
            elif drive[3].casefold() != 'ok':
                self.refused = True
                self.sources['erreur moteur'] = line


def observations(line_states, origin=None, *, wanted=None, format_if=None):
    if wanted is not None and not wanted:
        return
    clock = observation_clock(line_states, origin)
    rows = zip(line_states, clock.values(line_states))
    if wanted is not None and getattr(line_states, 'strictly_ordered', False) and len(wanted) * 20 < len(line_states):
        def wanted_rows():
            for line in sorted(wanted):
                index = bisect_left(line_states, line, key=itemgetter(0))
                if index < len(line_states) and line_states[index][0] == line:
                    row = line_states[index]
                    yield row, clock.times[index] if clock.times is not None else row[2].timestamp

        rows = wanted_rows()
    for (line, text, state), seconds in rows:
        if wanted is not None and line not in wanted:
            continue
        time_str = clock.label(line, seconds, state.timestamp_str) if (
            format_if is None or format_if(text)) else None
        yield text, {'line': line, 'time': seconds,
                     'time_str': time_str}


def _episode(first):
    return {'first_line':first['line'],'last_line':first['line'],'start_time':first['time'],
            'end_time':first['time'],'start_time_str':first['time_str'],'end_time_str':first['time_str'],
            'sources':{'début':first['line']}}


def _touch(episode, obs, label=None):
    episode.update(last_line=obs['line'],end_time=obs['time'],end_time_str=obs['time_str'])
    if label and len(episode['sources'])<10:
        episode['sources'][label]=obs['line']


def analyze_turntable(line_states, origin=None):
    """Suit les demandes de rotation du moteur auxiliaire 12 et leurs réponses."""
    clock = observation_clock(line_states, origin)
    episodes = []
    active = None
    request_clock = ''
    for (line, raw, state), seconds in zip(line_states, clock.values(line_states)):
        if active:
            delay = seconds - active['start_time']
            # Certains acquittements reviennent de .9 à .0 dans la même seconde.
            same_second = -1 < delay < 0 and state.timestamp_str == request_clock
            if (not same_second and not 0 <= delay <= _TURNTABLE_REPLY_SECONDS
                    or 'version logiciel VBalpha:' in raw):
                active = None
        if 'MOT-AUX@' not in raw:
            continue
        if request := _AUX_REQUEST.search(raw):
            active = None
            if request[1].upper().startswith('R@12@'):
                observed = {'line': line, 'time': seconds,
                            'time_str': clock.label(line, seconds, state.timestamp_str)}
                active = _episode(observed)
                request_clock = state.timestamp_str
                active.update(outcome='unconfirmed', detail='Commande de rotation sans réponse reconnue.')
                episodes.append(active)
            continue
        if active and (reply := _AUX_REPLY.search(raw)):
            observed = {'line': line, 'time': max(seconds, active['start_time']),
                        'time_str': clock.label(line, seconds, state.timestamp_str)}
            _touch(active, observed, 'réponse Alpha')
            outcome = _aux_reply_outcome(reply[1])
            if outcome == 'accepted':
                active.update(outcome='accepted', detail='Commande de rotation acquittée par Alpha.')
            elif outcome == 'refused':
                active.update(outcome='refused', detail=f'Réponse négative Alpha ({reply[1]}).')
            else:
                active['detail'] = f'Réponse Alpha non reconnue ({reply[1]}).'
            active = None
    metrics = {'observation_metrics_version': 1, 'episodes': episodes, 'episode_count': len(episodes)}
    for outcome in ('accepted', 'refused', 'unconfirmed'):
        metrics[f'{outcome}_count'] = sum(episode['outcome'] == outcome for episode in episodes)
    return metrics


def analyze_motor_communication(line_states, origin=None):
    episodes=[]
    active=recent=None
    pending={}
    last_signal=None

    def close(reason, status='unknown'):
        nonlocal active, recent, pending
        if active:
            active.update(end_reason=reason,status=status,
                          duration_seconds=max(0,active['end_time']-active['start_time']),
                          severity='error' if active['fault_count'] else 'info')
            episodes.append(active)
            recent=active
        active=None
        pending={}

    pattern = re.compile(r'StepMotors|028-Avt:|InitMachine:|version logiciel VBalpha:', re.I)
    @lru_cache(maxsize=2048)
    def relevant(text):
        lower = text.lower()
        return ('stepmotors' in lower or '028-avt:' in lower or 'initmachine:' in lower
                or 'version logiciel vbalpha:' in lower or (not text.isascii() and pattern.search(text)))
    clock = observation_clock(line_states, origin)
    for (line, text, state), seconds in zip(line_states, clock.values(line_states)):
        if active and seconds - last_signal > 120:
            close('Plus de 120 secondes sans nouveau signal ; résolution inconnue')
        if not relevant(text):
            continue
        obs = {'line': line, 'time': seconds, 'time_str': clock.label(line, seconds, state.timestamp_str)}
        if _STOP.search(text):
            close('Arrêt ou redémarrage logiciel ; récupération non attestée')
            recent=None
            continue
        init=_INIT.search(text)
        target=active or (recent if recent and recent.get('reconnection_time') is not None
                         and 0<=obs['time']-recent['reconnection_time']<=2 else None)
        if init and target:
            target['initializations'].append(dict(obs,belt=init[1].upper()))
            if len(target['sources'])<10:target['sources'][f'initialisation {init[1].upper()}']=obs['line']
        retry=_RETRY.search(text)
        fault=_FAULT.search(text)
        ok=_OK.search(text)
        if retry or fault:
            if active is None:
                active=dict(_episode(obs),retry_count=0,fault_count=0,winsock_error_count=0,
                            reconnect_count=0,recovered_commands=0,commands=[],initializations=[])
            _touch(active,obs,'dernier signal')
            last_signal=obs['time']
            command=retry[2] if retry else (_COMMAND.search(text)[1] if _COMMAND.search(text) else '')
            if command:
                pending[command]=obs
                if command not in active['commands']:active['commands'].append(command)
            if retry:active['retry_count']+=1
            if fault:
                active['fault_count']+=1
                if 'winsock' in text.lower():active['winsock_error_count']+=1
                active['sources'].setdefault('premier défaut',obs['line'])
        elif ok and active and ok[1] in pending and 0<=obs['time']-pending[ok[1]]['time']<=120:
            pending.pop(ok[1])
            _touch(active,obs,'échanges rétablis')
            last_signal=obs['time']
            active['recovered_commands']+=1
            if not pending:close('Réponse de communication explicitement rétablie','recovered')
        elif _CONNECT.search(text) and active:
            _touch(active,obs,'socket reconnecté')
            active['reconnect_count']+=1
            active['reconnection_time']=obs['time']
            close('Socket reconnecté ; échanges avec la carte à confirmer','reconnected')
    close('Fin de fichier ; résolution non observée')
    for episode in episodes:
        status=('Critique' if episode['severity']=='error' else
                'Information — réessai récupéré' if episode['status']=='recovered' else 'Information — résultat indéterminé')
        belts=sorted({match for command in episode['commands'] for match in re.findall(r'(T[0-5])(?=\D|$)',command)})
        common=[command for command in episode['commands'] if not re.search(r'T[0-5](?=\D|$)',command)]
        episode['belts']=belts
        episode['common_commands']=common
        episode['detail']=(f"{status} : la carte qui commande les tapis a signalé {episode['fault_count']} défaut(s). "
            f"Commandes concernées : {', '.join(episode['commands']) or 'non précisées'}. "
            f"Tapis identifiables : {', '.join(belts) or 'aucun tapis précis dans ces commandes'}. "
            f"{len(episode['initializations'])} demande(s) d’initialisation consécutive(s). {episode['end_reason']}.")
    return episodes


def analyze_code_modes(line_states, origin=None):
    periods=[]
    active={}
    previous=None

    def close(reader,reason,boundary=None):
        item=active.pop(reader,None)
        if item:
            item.update(end_reason=reason,duration_seconds=max(0,item['end_time']-item['start_time']))
            if boundary:item['sources']['fin du contexte']=boundary['line']
            item['detail']=(f"{reader} : mode 123 observé, DataMatrix et codes-barres autorisés ; "
                f"{item['request_count']} demande(s) de décodage. Vérifier le réglage DataMatrix seul (mode 1). {reason}.")
            periods.append(item)

    relevant = re.compile(r'idCB[12]:|StepMotors|version logiciel VBalpha:', re.I)
    @lru_cache(maxsize=2048)
    def facts(text):
        lower = text.lower()
        unicode_case = not text.isascii()
        stop = 'stepmotors' in lower or 'version logiciel vbalpha:' in lower
        mode = 'idcb1:' in lower or 'idcb2:' in lower
        if unicode_case and relevant.search(text):
            return _STOP.search(text) is not None, _MODE.search(text)
        return (_STOP.search(text) is not None if stop else False,
                _MODE.search(text) if mode and 'codes autoris' in lower else None)
    clock = observation_clock(line_states, origin)
    for (line, text, state), seconds in zip(line_states, clock.values(line_states)):
        if previous is not None and seconds - previous > 120:
            for reader in list(active):close(reader,'Observations interrompues plus de 120 secondes')
        previous = seconds
        stop, match = facts(text)
        if not match and not (stop and active):
            continue
        obs = {'line': line, 'time': seconds, 'time_str': clock.label(line, seconds, state.timestamp_str)}
        if stop:
            for reader in list(active):close(reader,'Arrêt ou redémarrage logiciel',obs)
        if not match:continue
        reader='CB'+match[1]
        if match[2]!='123':
            close(reader,'Mode 1 DataMatrix seul observé' if match[2]=='1' else f'Mode {match[2]} non interprété observé',obs)
            continue
        if reader not in active:active[reader]=dict(_episode(obs),reader=reader,mode='123',request_count=0)
        active[reader]['request_count']+=1
        _touch(active[reader],obs,'dernière demande en mode 123')
    for reader in list(active):close(reader,'Fin de fichier ; changement de mode non observé')
    return sorted(periods,key=lambda row:row['first_line'])
