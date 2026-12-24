"""Preuves CB1 par tentative, sans modifier l'identité ni les compteurs boîte."""
import re

from Models.identification_analysis import _HIST, _RESULT


_C4 = re.compile(r'\bC4:([01])\b')
_C5 = re.compile(r'\bC5:1\b')
_LAUNCH = re.compile(r"idCB1:\s*Lance l'identification", re.I)
_MULTIPLE = re.compile(r'idCB1:.*Plusieurs r\S*f\. diff\.', re.I)


class CB1Attempts:
    """Les compteurs Hist_LectCB réutilisés ne sont jamais des identités."""
    def __init__(self):
        self.active = None
        self.attempts = []

    def _new(self, line, tick):
        self.finish('next')
        self.active = dict(start=(line, tick), reference='', result=None,
                           count=0, read=None, multiple=None, present=None,
                           absent=None, transfer=None, failure=None, arrived=False)
        self.attempts.append(self.active)

    def finish(self, boundary='end'):
        attempt = self.active
        if attempt:
            attempt['boundary'] = boundary
        self.active = None

    def feed(self, line, raw, tick):
        if 'version logiciel VBalpha:' in raw:
            self.finish('restart')
            return
        if 'T2: Transfert de T2->EA termin' in raw:
            # Cette transition sépare les lectures, mais ne prouve pas une disparition.
            self.finish('incoming')
            return
        history = _HIST.search(raw) if 'CB1:' in raw and 'Hist_LectCB' in raw else None
        reader = 'idcb1:' in raw.lower()
        if (reader and _LAUNCH.search(raw)) or (self.active is None and (
                'idCB1:' in raw or (history and history[1] == '1'))):
            self._new(line, tick)
        elif history and self.active and self.active['result']:
            # Les traces abrégées peuvent omettre le lancement de la relecture.
            self._new(line, tick)
        attempt = self.active
        if attempt is None:
            return
        transfer_start = 'EA->T3' in raw and 'demande le transfert de' in raw
        transfer_done = 'le transfert (EA->T3) est termin' in raw
        if attempt['failure'] and not (transfer_start or transfer_done):
            return
        proof = line, tick
        if 'C4:' in raw and (state := _C4.search(raw)):
            if state[1] == '1':
                attempt['present'], attempt['absent'] = proof, None
            elif attempt['present'] and attempt['absent'] is None:
                attempt['absent'] = proof
        if transfer_start:
            attempt['transfer'], attempt['failure'] = proof, None
        if attempt['transfer'] and 'tEA-T3:' in raw and _C5.search(raw):
            attempt['arrived'] = True
        if 'ERREUR transfert EA->T3' in raw:
            attempt['failure'] = proof
        if transfer_done:
            attempt['arrived'] = True
            self.finish('transferred')
        if history and history[1] == '1':
            attempt['count'], attempt['read'] = int(history[2]), proof
        if reader and _MULTIPLE.search(raw):
            attempt['multiple'] = proof
        if 'idCB1:' in raw and '-->' in raw and (result := _RESULT.search(raw)):
            if result[1] == '1':
                attempt['reference'], attempt['result'] = result[2], proof


def multiple_codes(attempt):
    """Un couple accepté ou une identification réussie n'est pas un rejet."""
    return bool(attempt and attempt['result'] and attempt['multiple']
                and attempt['reference'].upper().startswith('ALPHA-DIF')
                and (attempt['count'] > 1 or (attempt['read'] is None
                     and attempt['reference'].upper().startswith('ALPHA-DIF'))))


def c4_disappearance(attempt):
    """Constat neutre : perte de présence sans arrivée confirmée ensuite."""
    return bool(attempt['present'] and attempt['absent'] and not attempt['arrived']
                and (attempt['failure'] or (not attempt['transfer']
                     and attempt.get('boundary') in ('next', 'restart'))))


def scenarios(attempt):
    """Les observations portent sur une tentative, pas une boîte supplémentaire."""
    if multiple_codes(attempt):
        yield 'camera_multiple_cb1', attempt['multiple'], [
            (attempt['start'], 'Début de la tentative CB1'),
            (attempt['read'], f"CB1 : {attempt['count']} codes lus" if attempt['read'] else ''),
            (attempt['result'], 'Résultat de cette tentative CB1')]
    if c4_disappearance(attempt):
        yield 'camera_c4_disappearance', attempt['absent'], [
            (attempt['start'], 'Début de la tentative CB1'),
            (attempt['present'], 'Présence sur C4'),
            (attempt['transfer'], 'Demande de transfert EA vers T3'),
            (attempt['failure'], 'Transfert EA vers T3 non abouti')]
