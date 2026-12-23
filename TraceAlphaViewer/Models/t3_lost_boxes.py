"""Boîtes perdues sur T3 : identité effacée faute de C5, puis boîte virtuelle recréée par la balance."""
import re

_BALANCE_EMPTY_G = 5
_WEIGHT_GAP_G, _WEIGHT_GAP_RATIO = 2, .05

_TO_T3 = re.compile(r"demande le transfert de EA->T3 '([^']*)'\s*(.*?)\s*\.\.\.")
_TO_T4 = re.compile(r"demande le transfert de T3->T4 .*?'([^']*)'")
_BOX_WEIGHT = re.compile(r'\bPb:(-?\d+(?:[.,]\d+)?)')
_BALANCE = re.compile(r'dernier poids=\s*(-?\d+(?:[.,]\d+)?)')
_VIRTUAL = re.compile(r'ajout boite virtuelle sur T3\s+(\S+)\s+([+-]?\d+(?:[.,]\d+)?)\s*g\b')
_SHEET = re.compile(r'infos existantes BdD pour (\d+)')
_SIZE = re.compile(r'\s(\d+)x(\d+)x(\d+)\s')
_CREATED = re.compile(r"ation de la boite '([^']*)'.*?IdA:(\d+)")
_MEASURED = re.compile(r"\(APRES-MESURE-LARG\) bt IdA:(\d+) .*?lxH:(\d+)x(\d+) \[x(\d+)\]")


def _number(text):
    return float(text.replace(',', '.'))


def is_product(reference):
    """Vrai code produit, par opposition à une référence technique ALPHA-…"""
    return reference.isdigit()


class LostBoxTracker:
    """Suit la seule boîte présente sur T3, dans l'ordre des lignes, sans rattachement par CIP."""

    def __init__(self):
        self.rows = []
        self._sheets = {}
        self._reset()

    def _reset(self):
        self._origin = self._lost = self._balance = self._sheet = None
        self._weight_line = ''
        self._expected, self._boxes = {}, {}

    def feed(self, index, line, text, state):
        if self._sheet is not None:
            # Les dimensions de la fiche suivent la recherche, sur la ligne « --> ».
            reference, self._sheet = self._sheet, None
            if '-->' in text and (match := _SIZE.search(text)) and '0' not in match.groups():
                self._sheets[reference] = [int(value) for value in match.groups()]
        if 'tEA-T3:' in text:
            self._transfer(index, line, text, state)
        elif 'T3->T4' in text:
            if match := _TO_T4.search(text):
                self._leave(match[1])
        elif 'infos existantes BdD pour' in text:
            match = _SHEET.search(text)
            self._sheet = match[1] if match else None
        elif 'ation de la boite' in text:
            if self._expected and (match := _CREATED.search(text)) and (row := self._expected.pop(match[1], None)):
                row['box'] = int(match[2])
                self._boxes[row['box']] = row
        elif 'APRES-MESURE-LARG' in text:
            if self._boxes and (match := _MEASURED.search(text)) and (row := self._boxes.pop(int(match[1]), None)):
                row['size'] = [int(value) for value in match.groups()[1:]]
        elif 'OUVERTURE DE LA TRACE' in text or 'version logiciel VBalpha' in text:
            self._reset()

    def _transfer(self, index, line, text, state):
        if ' Pb:' in text:
            if 'Pb:0.0' not in text:
                self._weight_line = text
        elif 'demande le transfert de EA->T3' in text:
            match = _TO_T3.search(text)
            self._origin = dict(reference=match[1], label=match[2], line=line, released=False) if match else None
            self._lost, self._weight_line = None, ''
        elif 'Supp. le flag boite' in text:
            if self._origin:
                self._origin['released'] = True
        elif 'dernier poids=' in text:
            match = _BALANCE.search(text)
            self._balance = _number(match[1]) if match else None
        elif 'ajout boite virtuelle sur T3' in text and (match := _VIRTUAL.search(text)):
            if self._lost:
                # Perdue une seconde fois avant T4 : même boîte, nouvelle référence technique.
                self._lost['references'].append(match[1])
                return
            weight = _number(match[2])
            self._lost = dict(references=[match[1]], weight=weight, box=0, size=None, reread='',
                              origin=self._known_origin(weight))
            self.rows.append((index, line, state, self._lost))

    def _known_origin(self, weight):
        """Dernière boîte envoyée sur T3, si la balance était vide avant elle et retrouve son poids."""
        origin, match = self._origin, _BOX_WEIGHT.search(self._weight_line)
        if not origin or not origin['released'] or not match or self._balance is None:
            return None
        before = _number(match[1])
        if (abs(self._balance) > _BALANCE_EMPTY_G
                or abs(before - weight) > max(_WEIGHT_GAP_G, before * _WEIGHT_GAP_RATIO)):
            return None
        read = is_product(origin['reference'])
        return dict(reference=origin['reference'], label=origin['label'] if read else '', line=origin['line'],
                    read=read, weight=before, sheet=self._sheets.get(origin['reference']) if read else None)

    def _leave(self, reference):
        row, self._lost, self._origin = self._lost, None, None
        if row is None:
            return
        if is_product(reference):
            row['reread'] = reference
            if row['origin'] and row['origin']['read'] and row['origin']['reference'] != reference:
                row['origin'] = None
        elif reference != row['references'][-1]:
            return
        self._expected[reference] = row
