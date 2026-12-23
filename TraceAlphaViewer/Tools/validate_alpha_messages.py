"""Contrôle les scénarios lus dans les messages de VBalpha, sur une trace fictive."""
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'TraceAlphaViewer'))
from Models.alpha_messages import (BIN_FULL, BOX_LOOP, DIMENSIONS_REFUSED, HOST_REFUSED, READER_SILENT, T3_LOST, T3_WEIGHT,
                                   T5_STOP_MISSING, T5_TOO_CLOSE, build_message_incidents)
from Models.diagnostic_parallel import read_text_projection
from Models.diagnostic_report import build_report_payload

HEADER = '* 10|09:00:00.0 ### OUVERTURE DE LA TRACE ### le 10/03/2026\n'
REFUSAL = (
    '  10|09:01:00.0 HOST dem. autorisation (2x 3400000000001 PRODUIT FICTIF) SD7@+1@code@4242@@Alpha1@\n'
    '  10|09:01:01.0 HOST --> autorisation de rangement REFUSEE (statut:01)\n'
    '  10|09:01:01.1 HOST IDboite(s) envoyée(s): 900 901\n')
ACCEPTED = (
    '  10|09:02:00.0 HOST dem. autorisation (1x 3400000000002 AUTRE) SD8@+1@code@4243@@Alpha1@\n'
    '  10|09:02:01.0 HOST --> autorisation de rangement acceptée\n'
    '  10|09:02:01.1 HOST IDboite(s) envoyée(s): 902\n')


def silent(count):
    return ''.join(f'  10|09:03:{second:02}.0 idCB1: Pas de réponse sur lecture version du lecteur (5000ms)\n'
                   for second in range(count))


def lost_box(reference='3400000000001', weight='15,6', before='-0,4', box=905, technical='ALPHA-INC-001', reread='', times=1):
    """Boîte envoyée sur T3, oubliée faute de C5, puis recréée par la balance."""
    rows = [f'Rech. infos existantes BdD pour {reference} (à écrire dans index:2) ...',
            '  --> PRODUIT FICTIF                 45x26x76 16g EAalpha:50%-60ms DPoblig:Vrai',
            f"tEA-T3: demande le transfert de EA->T3 '{reference}' PRODUIT FICTIF ...",
            'tEA-T3: WAIT-FIN-TRSF   C4:0 C5:0 IdCB1:IDENTIF-TERMINEE Pt:-1.1 Pb:0.0',
            'tEA-T3: WAIT-COND   C4:1 C5:0 IdCB1:IDENTIF-TERMINEE Pt:-1.1 Pb:16.7']
    for number in range(times):
        last = technical if number == times - 1 else 'ALPHA-INC-0FF'
        rows += ['tEA-T3: Supp. le flag boite à transferer en fin de T3 car C5=0, C6=0 pendant au moins 60s',
                 f'tEA-T3: Poids lue avant transfert= 15.2 g  dernier poids= {before} g   t=0,5 s',
                 f'tEA-T3: ajout boite virtuelle sur T3 {last}   {weight}g']
    final = reread or technical
    rows += [f"tT3/T4: demande le transfert de T3->T4 C5:1 C6:0 '{final}' -unknow ...",
             f"BdD: Création de la boite '{final}' -unknow x=5914 (0x0x76) IdA:{box}",
             f"MAJ (APRES-MESURE-LARG) bt IdA:{box} '{final}' (nvlle lxH:47x27 [x76] X:5806)(BdD:0x0x0)"]
    return ''.join(f'  10|09:30:{second:02}.0 {row}\n' for second, row in enumerate(rows))


def t5_exit(minute, box, serial='SERIE00001', reference='3400000000001', measured=(48, 58, 112), sheet=(57, 49, 114),
            refused=True, hour=10):
    """Un passage complet sur T5 : mesure, refus éventuel, puis sortie avec le numéro de série."""
    width, height, length = measured
    rows = [f"MAJ (APRES-MESURE-LARG) bt IdA:{box} '{reference}' (nvlle lxH:{width}x{height} [x{length}] X:4756)"
            f"(BdD:{sheet[0]}x{sheet[1]}x{sheet[2]})"]
    if refused:
        rows.append(f'boite n°{box} Dim. incohérentes (l={width} L={length} h={height}) {reference} PRODUIT FICTIF')
    final, label = ('ALPHA-INC-001[Dinh]', 'PRODUIT FICTIF [Dinh]') if refused else (reference, 'PRODUIT FICTIF')
    rows.append(f' -suppression de la boite ID:{box} Z9901 {final} {label} lot:L1 sn:{serial} dp:31/07/28')
    return ''.join(f'  10|{hour + minute // 60:02}:{minute % 60:02}:{second:02}.0 {row}\n' for second, row in enumerate(rows))


def looping(count, box=700, step=2, **options):
    return ''.join(t5_exit(number * step, box + number, **options) for number in range(count))


class MessageTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.trace = Path(temporary.name) / 'TracAlpha1.txt'

    def incidents(self, text):
        self.trace.write_text(HEADER + text, encoding='latin-1')
        return {incident.code: incident for incident in build_message_incidents(read_text_projection(str(self.trace)))}

    def test_host_refusal_carries_its_own_boxes(self):
        found = self.incidents(REFUSAL + ACCEPTED)
        self.assertEqual(set(found), {HOST_REFUSED})
        refused = found[HOST_REFUSED]
        self.assertEqual((refused.count, refused.metrics['refusals'][0]['ids']), (2, [900, 901]))
        self.assertIn('BL 4242 (2)', refused.summary)
        self.assertNotIn('4243', refused.summary)
        self.assertEqual(refused.event_lines, [3])

    def test_short_silence_is_not_a_failure(self):
        self.assertEqual(self.incidents(silent(2)), {})
        self.assertEqual(self.incidents(silent(3))[READER_SILENT].count, 3)

    def test_repeated_bin_message_is_one_episode(self):
        message = '  10|{}.0 Capteur poubelle pleine activé depuis trop longtemps\n'
        found = self.incidents(''.join(message.format(time) for time in ('09:10:00', '09:10:30', '09:11:00', '09:40:00')))
        self.assertEqual(found[BIN_FULL].count, 2)

    def test_t5_and_t3_messages(self):
        found = self.incidents(
            "  10|09:20:00.0 marque boite T5 'A DETRUIRE' car trop près (3400000000001 x=10 larg=30 id=905)\n"
            '  10|09:21:00.0 Change réf. boite IdBdD:906 3400000000001 -> ALPHA-DET-001[Lz]\n'
            '  10|09:22:00.0 T3 plus lourd que la dernière fois : écart de 12,5g\n')
        self.assertEqual(found[T5_TOO_CLOSE].examples[0]['box'], 'IdA:905')
        self.assertEqual(found[T5_STOP_MISSING].examples[0]['box'], 'IdA:906')
        self.assertIn('12,5 g', found[T3_WEIGHT].examples[0]['detail'])

    def lost(self, text):
        found = self.incidents(text)[T3_LOST]
        return found, found.metrics['boxes']

    def test_lost_box_recovers_its_probable_product(self):
        found, (box,) = self.lost(lost_box())
        self.assertEqual((found.count, box['box'], box['origin']['reference'], box['size']),
                         (1, 905, '3400000000001', [47, 27, 76]))
        self.assertEqual(found.metrics['read_count'], 1)
        example = found.examples[0]
        self.assertEqual((example['box'], example['barcode']), ('IdA:905', 'ALPHA-INC-001'))
        self.assertIn('Origine probable : PRODUIT FICTIF 3400000000001 · poids 16,7 g avant, 15,6 g retrouvés · '
                      'mesurée 47 × 27 × 76 mm, fiche 45 × 26 × 76 mm.', example['detail'])
        self.assertEqual(example['sources']['transfert EA→T3'], 4)

    def test_lost_box_origin_needs_an_empty_balance_and_the_same_weight(self):
        for label, text in {'autre boîte sur la balance': lost_box(before='29,5'), 'autre poids': lost_box(weight='28,5'),
                            'autre produit relu': lost_box(reread='3400000000002')}.items():
            with self.subTest(label):
                found, (box,) = self.lost(text)
                self.assertIsNone(box['origin'])
                self.assertIn('rigine non établie', found.examples[0]['detail'])
        _, (box,) = self.lost(lost_box(reread='3400000000001'))
        self.assertEqual((box['reread'], box['origin']['reference'], box['box']), ('3400000000001', '3400000000001', 905))
        found, (box,) = self.lost(lost_box(reference='ALPHA-INC-007'))
        self.assertEqual((box['origin']['read'], found.metrics['read_count']), (False, 0))

    def test_box_lost_twice_is_counted_once(self):
        found, (box,) = self.lost(lost_box(times=2))
        self.assertEqual((found.count, box['references'], box['box']), (1, ['ALPHA-INC-0FF', 'ALPHA-INC-001'], 905))

    def test_normal_transfer_and_restart_lose_nothing(self):
        normal = lost_box().splitlines(keepends=True)
        self.assertNotIn(T3_LOST, self.incidents(''.join(row for row in normal if 'Supp.' not in row and 'virtuelle' not in row)))
        cut = ''.join(normal[:5]) + '  10|09:30:05.0 version logiciel VBalpha: v1\n' + ''.join(normal[5:])
        self.assertIsNone(self.lost(cut)[1][0]['origin'])

    def test_box_coming_back_is_one_loop(self):
        found = self.incidents(looping(12))
        loop, = found[BOX_LOOP].metrics['boxes']
        self.assertEqual((found[BOX_LOOP].count, loop['count'], loop['serial'], loop['kinds'], loop['boxes'][-1]),
                         (1, 12, 'SERIE00001', {'on_edge': 12}, 711))
        example, = found[BOX_LOOP].examples
        self.assertIn('12 passages en 22 min · refusée 12 fois : dimensions incohérentes, probablement sur la tranche · '
                      'n° de série SERIE00001 · mesurée 48 × 58 × 112 mm, fiche 57 × 49 × 114 mm.', example['detail'])
        self.assertEqual((example['box'], example['sources']), ('IdA:711', {'premier passage': 4, 'dernier passage': 37}))

    def test_loop_needs_the_same_box_five_times_without_a_long_pause(self):
        self.assertNotIn(BOX_LOOP, self.incidents(looping(4)))
        self.assertNotIn(BOX_LOOP, self.incidents(looping(6, step=31)))
        others = ''.join(t5_exit(number, 700 + number, serial=f'SERIE{number:05}') for number in range(8))
        self.assertNotIn(BOX_LOOP, self.incidents(others))
        # Une boîte coincée puis relue par CB1 ne passe pas sur T5.
        stuck = ''.join(f'  10|10:{minute:02}:00.0 idCB1: --> Réf:3400000000001 lot:L1 SN:SERIE00001 DP:07/2028\n' for minute in range(9))
        self.assertNotIn(BOX_LOOP, self.incidents(stuck))

    def test_accepted_box_coming_back_is_not_called_refused(self):
        found = self.incidents(looping(6, refused=False))
        self.assertNotIn(DIMENSIONS_REFUSED, found)
        self.assertIn('acceptée par l’Alpha à chaque passage, puis revenue', found[BOX_LOOP].examples[0]['detail'])

    def test_dimension_refusals_are_split_by_probable_cause(self):
        text = looping(10) + ''.join(
            t5_exit(40 + number, 800 + number, serial=f'AUTRE{number:05}', reference='3400000000002', measured=(37, 46, 68),
                    sheet=(46, 46, 75)) for number in range(3))
        refused = self.incidents(text)[DIMENSIONS_REFUSED]
        self.assertEqual((refused.count, refused.metrics['kinds']), (13, {'on_edge': 10, 'different': 3}))
        self.assertEqual([(row['count'], row['boxes']) for row in refused.metrics['products']], [(10, 1), (3, 3)])
        self.assertEqual([(row['reference'], row['measured']) for row in refused.metrics['sheets']],
                         [('3400000000002', [37, 46, 68])])
        self.assertIn('10 refus viennent d’une seule boîte', refused.summary)
        self.assertIn('Fiche à vérifier : PRODUIT FICTIF, 3 boîtes différentes', refused.summary)
        # Sans mesure rattachée à la même boîte, aucune fiche n'est supposée.
        alone = self.incidents('  10|10:00:00.0 boite n°5 Dim. incohérentes (l=48 L=112 h=58) 3400000000001 PRODUIT FICTIF\n')
        self.assertEqual(alone[DIMENSIONS_REFUSED].metrics['kinds'], {'no_sheet': 1})

    def test_report_merges_a_loop_seen_in_several_segments(self):
        parts = [self.incidents(looping(6)), self.incidents(looping(30, box=750))]
        payload = build_report_payload([found[code] for found in parts for code in (BOX_LOOP, DIMENSIONS_REFUSED)])
        groups = {group['code']: group for group in payload['groups']}
        loop = groups[BOX_LOOP]
        self.assertEqual((loop['occurrence_count'], loop['metrics']['boxes'][0]['count'], loop['field_severity']), (1, 36, 'warning'))
        self.assertIn('Cette boîte fait 36 des 36 passages sur T5 (100 %).', loop['business_lines'])
        self.assertIn('Boîte en boucle, 36 passages sur T5 au total', loop['examples'][0]['note'])
        self.assertEqual(loop['examples'][0]['passages'], 30)
        self.assertEqual((groups[DIMENSIONS_REFUSED]['occurrence_count'], groups[DIMENSIONS_REFUSED]['family']), (36, 't5'))
        self.assertNotIn('refusals', groups[DIMENSIONS_REFUSED]['metrics'])
        heavy = build_report_payload([self.incidents(looping(55))[BOX_LOOP]])['groups'][0]
        self.assertEqual(heavy['field_severity'], 'error')

    def test_report_sums_lost_boxes_of_several_segments(self):
        incidents = [self.incidents(lost_box())[T3_LOST], self.incidents(lost_box(box=906, before='29,5'))[T3_LOST]]
        group, = build_report_payload(incidents)['groups']
        self.assertEqual((group['occurrence_count'], group['field_severity']), (2, 'info'))
        self.assertIn('1 sur 2 avait déjà un produit identifié', group['business_lines'][0])
        self.assertEqual([sample.get('note') for sample in group['examples'] if sample['box'] == 'IdA:905'],
                         ['Perdue sur T3, origine probable : PRODUIT FICTIF 3400000000001'])

    def test_report_marks_the_refused_picks(self):
        incidents = list(self.incidents(REFUSAL).values())
        outcomes = {'picks': 3, 'covered': 3, 'counts': {'stored': 2, 'unknown': 1, 'unmatched': 0}, 'files': [],
                    'issues': [], 'examples': {'stored': [{'line': 4, 'id_alpha': 900, 'proof': []}]},
                    'authorization_examples': [], 'thresholds': {},
                    '_alpha_destinations': [(900, 'stored'), (901, 'unknown'), (902, 'stored')]}
        payload = build_report_payload(incidents, robot_outcomes=outcomes)
        self.assertEqual(payload['host_refused']['destinations'], {'stored': 1, 'unknown': 1})
        self.assertIn('1 rangée par le robot malgré le refus', payload['groups'][0]['business_lines'][-1])
        self.assertEqual(payload['robot_outcomes']['examples']['stored'][0]['note'], 'Refusée ensuite par le HOST')
        self.assertNotIn('_alpha_destinations', payload['robot_outcomes'])


if __name__ == '__main__':
    unittest.main()
