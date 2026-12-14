"""Vérifie les preuves [RP] et leur rattachement au cycle T5."""

from pathlib import Path
from types import SimpleNamespace
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Models.alpha_repasses import RepeatEvidence


def measured(identity):
    return (f"MAJ (APRES-MESURE-LARG) bt IdA:{identity} 'ALPHA-INC-001' "
            '(nvlle lxH:36x20 [x108] X:12175)(BdD:0x0x0)')


def renamed(identity):
    return (f'Change réf dernière boite transférer (IdBdD:{identity} IdT5:{identity}) '
            'ALPHA-INC-001 -> ALPHA-DET-00A[RP]')


class RepeatEvidenceTests(unittest.TestCase):
    def test_seuil_et_suppression_individuelle(self):
        replay = RepeatEvidence()
        active = {10: SimpleNamespace(created=(100, 0))}
        rows = [measured(10), 'boite non identifiée repasse avec même dimensions >3', renamed(10),
                "Suppr. la boite IdA:10 (Z9901) car elle était 'ALPHA-DET-00A[RP]'",
                'FlagPoubellePleine = Vrai']
        for line, text in enumerate(rows, 101):
            replay.observe(line, text, line, 1, active)
        self.assertEqual(replay.results, {100: {
            'threshold': '>3', 'proofs': [(102, 102, 'Repasses signalées par Alpha >3'),
                                           (103, 103, 'Remplacement par le code [RP]'),
                                           (104, 104, 'Suppression T5 journalisée')]}})

    def test_suppression_listee_apres_effacement_du_vidage(self):
        replay = RepeatEvidence()
        active = {10: SimpleNamespace(created=(100, 0))}
        rows = [measured(10), 'boite non identifiée repasse avec même dimensions >1', renamed(10),
                'T5v: Une demande de vidage complet', 'Suppression de toutes les boites/goul.']
        for line, text in enumerate(rows, 101):
            replay.observe(line, text, line, 1, active)
        replay.observe(106, 'supp. de T5 la boite Id:10 ref:ALPHA-DET-00A[RP]', 106, 1, {})
        self.assertEqual(replay.results[100]['threshold'], '>1')
        self.assertEqual([row[0] for row in replay.results[100]['proofs']], [102, 103, 106])

    def test_renommage_technique_intermediaire_du_meme_cycle(self):
        replay = RepeatEvidence()
        active = {10: SimpleNamespace(created=(100, 0))}
        first = renamed(10).replace('ALPHA-DET-00A[RP]', 'ALPHA-INC-001[LgMin]')
        rows = [measured(10), first, 'boite non identifiée repasse avec même dimensions >3', renamed(10)]
        for line, text in enumerate(rows, 101):
            replay.observe(line, text, line, 1, active)
        self.assertEqual(replay.results[100]['threshold'], '>3')

    def test_ref_identique_et_redemarrage_ne_partagent_pas_le_seuil(self):
        replay = RepeatEvidence()
        active = {10: SimpleNamespace(created=(100, 0)), 11: SimpleNamespace(created=(101, 0))}
        replay.observe(102, measured(10), 102, 1, active)
        replay.observe(103, 'boite non identifiée repasse avec même dimensions >3', 103, 1, active)
        replay.observe(104, renamed(11), 104, 1, active)
        self.assertIsNone(replay.results[101]['threshold'])
        replay.observe(105, measured(10), 105, 1, active)
        replay.observe(106, 'boite non identifiée repasse avec même dimensions >3', 106, 1, active)
        replay.observe(107, 'version logiciel VBalpha: FICTIF', 107, 2, {})
        replay.observe(109, renamed(10), 109, 2, {10: SimpleNamespace(created=(108, 0))})
        self.assertIsNone(replay.results[108]['threshold'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
