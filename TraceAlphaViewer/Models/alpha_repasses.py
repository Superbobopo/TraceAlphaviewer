"""Preuves des repasses signalées par Alpha pour un cycle T5."""

import re

from Models.robot_drain import (
    _CLEAR, _DRAIN_START, _LIST_END, _REMOVE, _T5_REFERENCE_CHANGE, _t5_suffix_reason,
)
from Models.robot_trace import ALPHA_MEASUREMENT


_REPEAT = re.compile(r'boite non identifi.e repasse avec m.me dimensions\s*(>=|>|≥)\s*(\d+)\b', re.I)
_DISCARD = re.compile(r"Suppr\. la boite IdA:(\d+)\b.*?\bcar elle .tait\s+'([^']+)'", re.I)
_REPEAT_REASON = 't5_repeat_unknown'
_MAX_MEASUREMENT_LINES = 8
_MAX_RENAME_LINES = 4
_MAX_CLEAR_TICKS = 1200


def _measurement_reference(reference):
    # Le journal du changement suivant peut omettre le suffixe technique précédent.
    if _t5_suffix_reason(reference):
        reference = reference.rsplit('[', 1)[0]
    return reference.casefold()


class RepeatEvidence:
    """Associe le seuil sans identité au renommage par la mesure T5 voisine."""

    def __init__(self):
        self.results = {}
        self._segment = None
        self._measurement = None
        self._signal = None
        self._marked = {}
        self._cleared = {}
        self._clear_tick = None

    def observe(self, line, raw, tick, segment, active):
        if segment != self._segment:
            self._segment = segment
            self._measurement = self._signal = None
            self._marked.clear()
            self._cleared.clear()

        if self._cleared and self._clear_tick is not None and tick is not None:
            if not 0 <= tick - self._clear_tick <= _MAX_CLEAR_TICKS:
                self._cleared.clear()

        clearing = _CLEAR.pattern in raw
        initializing = 'InitMachine: demande initialisation de T5' in raw
        if clearing or initializing or ('T5v:' in raw and _DRAIN_START.search(raw)):
            self._measurement = self._signal = None
            self._cleared.clear()
            if clearing:
                for identity, passage in active.items():
                    candidate = self._marked.get(identity)
                    if candidate and candidate[0] == passage.created[0]:
                        self._cleared[identity] = candidate
                self._clear_tick = tick
            if clearing or initializing:
                self._marked.clear()
            return

        if 'ation de la boite' in raw or (self._cleared and _LIST_END.search(raw)):
            self._measurement = self._signal = None
            self._cleared.clear()
            return

        if 'APRES-MESURE-LARG' in raw:
            self._signal = None
            self._measurement = None
            if match := ALPHA_MEASUREMENT.search(raw):
                passage = active.get(int(match[1]))
                if passage:
                    self._measurement = (line, tick, passage.created[0], _measurement_reference(match[2]))
        elif 'repasse avec' in raw and (match := _REPEAT.search(raw)):
            self._signal = None
            if self._measurement and 0 < line - self._measurement[0] <= _MAX_MEASUREMENT_LINES:
                self._signal = (line, tick, f'{match[1]}{match[2]}')
        elif 'Change r' in raw and (match := _T5_REFERENCE_CHANGE.search(raw)):
            self._record_rename(line, tick, match, active)
            self._signal = None
        elif 'la boite Id' in raw and (match := _REMOVE.search(raw) or _DISCARD.search(raw)):
            self._record_removal(line, tick, match, active)
            self._measurement = self._signal = None

    def _record_rename(self, line, tick, match, active):
        identity = int(match[1])
        passage = active.get(identity)
        measurement = self._measurement
        self._measurement = None
        if not passage:
            return
        creation = passage.created[0]
        same_measurement = measurement and measurement[2:] == (creation, _measurement_reference(match[2]))
        reason = _t5_suffix_reason(match[3])
        if reason != _REPEAT_REASON:
            if same_measurement and reason and 0 < line - measurement[0] <= _MAX_MEASUREMENT_LINES:
                # Certaines versions journalisent d'abord le suffixe [LgMin] du même cycle.
                self._measurement = (*measurement[:3], _measurement_reference(match[3]))
            self._marked.pop(identity, None)
            return

        self._marked[identity] = (creation, match[3].casefold())
        proofs = []
        threshold = None
        if (self._signal and same_measurement
                and 0 < line - self._signal[0] <= _MAX_RENAME_LINES):
            threshold = self._signal[2]
            proofs.append((*self._signal[:2], f'Repasses signalées par Alpha {threshold}'))
        proofs.append((line, tick, 'Remplacement par le code [RP]'))
        previous = self.results.get(creation)
        if previous is None or (previous['threshold'] is None and threshold is not None):
            self.results[creation] = dict(threshold=threshold, proofs=proofs)

    def _record_removal(self, line, tick, match, active):
        identity = int(match[1])
        code = match[2].casefold()
        passage = active.get(identity)
        if passage:
            candidate = self._marked.pop(identity, None)
            if candidate and candidate[0] != passage.created[0]:
                candidate = None
        else:
            candidate = self._cleared.pop(identity, None)
        if candidate and candidate[1] == code:
            self.results[candidate[0]]['proofs'].append((line, tick, 'Suppression T5 journalisée'))
