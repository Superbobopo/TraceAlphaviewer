"""Vérifie le rapprochement Alpha/Oméga et la présentation de ses preuves."""

from collections import defaultdict
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'TraceAlphaViewer'))

from Models.alpha_storage import _segmented_rows, estimate_alpha_storage, qualify_alpha_picks
from Models.diagnostic_report import (build_report_payload, build_diagnostic_report_html, write_diagnostic_report,
                                      _confirmed_storage_metric, _prepare_alpha_passages, _prepare_robot_outcomes)
from Models.folder_catalog import catalog_folder
from Models.health_radar import build_health_radar
from Models.omega_analysis import analyze_rangements
from Models.report_bridge import ReportBridge
from Models.robot_trace import source_stat


def log(path, rows):
    with path.open('w', encoding='latin-1') as output:
        output.write('OUVERTURE DE LA TRACE le 26/10/2026\n')
        for seconds, message in rows:
            minutes, sec = divmod(seconds, 60)
            hours, minute = divmod(26 + minutes, 60)
            output.write(f' 26|{15+hours:02}:{minute:02}:{sec:02}.0 {message}\n')
    return path


def alpha_files(root):
    rows = [
        (1, "MAJ (APRES-MESURE-LARG) bt IdA:100 'FICTIF' (nvlle lxH:103x17 [x85] X:2)(BdD:100x20x80)"),
        (2, '=> aimante les dimensions de la boite à la BdD <='),
        (3, 'ajoute cette boite (id:100 FICTIF) à la liste des boites valides'),
        (5, '@T1@OMEGA:T5-DEL-PACK@Ok@100'),
        (6, 'OMEGA:ALLOW-TRANSM-PACK@Ok@100'),
        (61, "MAJ (APRES-MESURE-LARG) bt IdA:101 'FICTIF' (nvlle lxH:104x20 [x87] X:2)(BdD:100x20x80)"),
        (62, 'ajoute cette boite (id:101 FICTIF) à la liste des boites valides'),
        (63, 'trop large/haut (l=155/136 h=35/140)'),
        (65, '@T2@OMEGA:T5-DEL-PACK@Ok@101'),
        (125, '@T3@OMEGA:T5-DEL-PACK@Ok@102'),
        (185, '@T4@OMEGA:T5-DEL-PACK@Ok@103'),
        (245, '@T5@OMEGA:T5-DEL-PACK@Ok@104'),
    ]
    path = log(root / 'TracAlpha1_001.old', rows)
    return [{'filepath': path, 'identity': {'alpha_number': '018'}, 'line_offset': 100}]


def omega_log(path, sequences):
    rows = []
    for duration, id_alpha, transaction, outcome in sequences:
        id_b = id_alpha + 500
        rows.extend((duration + i, text) for i, text in enumerate([
            f'IdA=1-{id_alpha} IdB={id_b}',
            f"'ChargeBoitesDansGripperMB' 1 boite(s) (IDb:{id_b}(FICTIF)) en T0551 100/200",
            'GRIPPER GET 1x boîte(s): Code:FICTIF',
            "r [Tgripper = 2,5s  rep ='OK']",
            f"UDPalpha(1): msg vers ALPHA -> '@T{transaction}@OMEGA:T5-DEL-PACK@Ok@{id_alpha}'",
            *outcome,
        ]))
    return log(path, rows)


def omega_files(root):
    put = 'GRIPPER PUTE 1x boîte(s): Code:FICTIF l:100 h:20 L:80mm 3g dL:25 dW:50 face:2 G17'
    ok = "r [Tgripper = 2,5s  rep ='OK']"
    empty = 'GRIPPER EMPTY-NW 1x boîte(s): Code: l:0 h:0 L:0mm 0g dL:-845 dW:89 face:1'
    first = omega_log(root / 'TracOmega001.old', [
        (3, 100, 1, ['SAE:demande mesure boite FICTIF id=600',
                     'dimensions (lxHxL) correctes (mesure-BdD) dl=2 dH=-2 dL=3',
                     'MAJ des dimensions de la boite sur le gripper (id:600 idA:100 )',
                     put, ok, 'Dim. lues (lxhxL)(PUTE): 100x0x80']),
        (63, 101, 2, ["demande au gripper de vider tous ces produits (par 'EMPTY') sortie 99 ...",
                      empty, ok, '--> 120 mm de boite(s) vue(s) par la fonction EMPTY']),
        (123, 102, 3, [put, "r [Tgripper = 2,0s  rep ='Err NOK (-25)']",
                       'GRIPPER IDENTIFYPACK 1x boîte(s)', ok,
                       'Dim. lues (lxhxL)(PUTE): 100x0x80']),
        (183, 103, 77, ['ajout détail boite dans goul.: B1210 FICTIF id:R-603']),
    ])
    second = omega_log(root / 'copie.txt', [
        (183, 103, 4, ["vide toutes ces boites dans la 'zone de retour' ...", empty, ok,
                      '--> 125 mm de boite(s) vue(s) par la fonction EMPTY']),
        (243, 104, 5, ["'ChargeBoitesDansGripperMB' 1 boite(s) (IDb:604(FICTIF)) en Z-PLTR-01 100/200",
                      'fin retournement boite sur le plateau tournant (Ok)',
                      'ajout détail boite dans goul.: B1210 FICTIF id:R-604']),
    ])
    return first, second


def alpha_creation(identity):
    return f"Création de la boite 'FICTIF' PRODUIT FICTIF x=900 (40x31x100) IdA:{identity}"


def alpha_measure(identity, width=40, height=31, length=100):
    return (f"MAJ (APRES-MESURE-LARG) bt IdA:{identity} 'FICTIF' "
            f"(nvlle lxH:{width}x{height} [x{length}] X:900)(BdD:40x31x100)")


def alpha_valid(identity):
    return f'ajoute cette boite (id:{identity} FICTIF) à la liste des boites valides'


def alpha_withdrawal(identity):
    return f'-suppression de la boite ID:{identity} X900 FICTIF'


def alpha_cycle(start, identity, *, cip='FICTIF', serial=''):
    rows = [(start, f'idCB1: --> Réf:{cip} PRODUIT FICTIF SN:{serial}'),
            (start, f"tEA-T3: demande le transfert de EA->T3 '{cip}' PRODUIT FICTIF"),
            (start, 'tEA-T3: le transfert (EA->T3) est terminé'),
            (start, f"tT3-T4: demande le transfert de T3->T4 '{cip}' PRODUIT FICTIF"),
            (start, f"tT4-T5: Demande le transfert (physique) de T4 vers T5 '{cip}' PRODUIT FICTIF"),
            (start + 1, alpha_creation(identity))]
    if serial:
        rows.append((start + 1, f'Historise Lot, SN et DP pour FICTIF produit sn:{serial}'))
    return rows


class AlphaStorageTests(unittest.TestCase):
    def setUp(self):
        (ROOT / 'build').mkdir(exist_ok=True)
        directory = TemporaryDirectory(dir=ROOT / 'build')
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def estimate(self, rows, total, offset=0):
        path = log(self.root / 'TracAlpha1.old', rows)
        return estimate_alpha_storage([{'filepath': path, 'line_offset': offset}], total)

    def qualify(self, rows, total):
        path = log(self.root / 'TracAlpha1.old', rows)
        return qualify_alpha_picks([{'filepath': path}], total)

    def test_unknown_cb1_cb2_reste_groupe_avec_le_controle_t5_sur_la_meme_ligne(self):
        rows = []
        for start, identity, suffix in ((1, 10, ''), (15, 11, 'Lz'), (30, 12, 'HDim')):
            reference = f'ALPHA-INC-{identity}'
            rows.extend([(start, f'idCB1: --> Réf:{reference}'),
                         (start + 1, f"tEA-T3: demande le transfert de EA->T3 '{reference}' -unknow"),
                         (start + 2, 'tEA-T3: le transfert (EA->T3) est terminé'),
                         (start + 3, f'idCB2: --> Réf:{reference}'),
                         (start + 4, f"Création de la boite '{reference}' -unknow x=900 (40x31x100) IdA:{identity}")])
            if suffix:
                rows.extend([(start + 5, f'Change réf dernière boite transférer (IdBdD:{identity} IdT5:{identity}) '
                             f'{reference} -> {reference}[{suffix}]'),
                             (start + 6, f"Suppr. la boite IdA:{identity} car elle était '{reference}[{suffix}]'")])
            else:
                rows.append((start + 5, f'-suppression de la boite ID:{identity} X900 {reference}'))
        result = self.qualify(rows, 3)
        self.assertEqual(result['reasons'], {'unknown_cb1_cb2': 3})
        self.assertEqual(result['withdrawn_outside'], 1)
        group = result['details']['unknown_cb1_cb2']
        self.assertEqual(group['unknown_withdrawn']['count'], 1)
        self.assertTrue(group['unknown_withdrawn']['occurrences'][0]['withdrawal_confirmed'])
        self.assertEqual(group['unknown_withdrawal_unseen']['count'], 2)
        self.assertEqual([row['t5_reason'] for row in group['unknown_withdrawal_unseen']['occurrences']],
                         ['dimension_rejection', 'laser_check'])
        before = result['before_robot_pick']['details']['individual']
        self.assertEqual({group['occurrences'][0]['qualification_reason'] for group in before.values()},
                         {'unknown_cb1_cb2'})

    def test_qualification_seuils_identite_validation_et_retrait(self):
        rows = alpha_cycle(0, 1) + [(2, alpha_measure(1, 43, 34, 105)), (3, alpha_valid(1)),
                                    (4, alpha_withdrawal(1))]
        rows += alpha_cycle(10, 2) + [(12, alpha_measure(2, length=106)), (13, alpha_valid(2)),
                                      (14, alpha_withdrawal(2))]
        rows += alpha_cycle(20, 3, cip='AUTRE') + [(22, alpha_measure(3)), (23, alpha_valid(3)),
                                                  (24, alpha_withdrawal(3))]
        rows += alpha_cycle(30, 4) + [(32, alpha_valid(4)), (33, alpha_measure(4)),
                                      (34, alpha_withdrawal(4))]
        rows += alpha_cycle(40, 5) + [(42, alpha_measure(5)), (43, alpha_valid(5)),
                                      (44, 'UDP trame ' + alpha_withdrawal(5)),
                                      (45, '@T9@OMEGA:T5-DEL-PACK@Ok@5')]
        rows += alpha_cycle(50, 6) + [(52, alpha_measure(6)), (53, alpha_valid(6)),
                                      (54, '-suppression de la boite ID:6 X900 AUTRE')]
        result = self.qualify(rows, 6)
        self.assertEqual((result['count'], result['ready']), (1, 3))
        self.assertEqual(result['reasons'], {'t5_validated': 1, 'dimensions_outside': 1,
                                            'camera_unconfirmed': 1, 'validation_unseen': 1, 'ready_without_pick': 2})

    def test_plateau_qualifie_seulement_si_quart_de_tour_attribue_et_reussi(self):
        motor = 'SendCde: envoi cde machine(4): MR,12,1,20,800    --> Ok'
        rows = []
        for start, identity in ((0, 1), (40, 2), (80, 3), (120, 4)):
            rows += alpha_cycle(start, identity) + [(start + 2, alpha_measure(identity, 105, 31, 43)),
                                                    (start + 3, alpha_valid(identity)),
                                                    (start + 4, alpha_withdrawal(identity))]
            if identity != 4:
                rows.append((start + 5, motor if identity != 2 else motor.replace('Ok', 'Erreur')))
            if identity == 3:
                rows.append((start + 6, 'SendCde: envoi cde machine(4): MW,12,42    --> Erreur'))
        result = self.qualify(rows, 4)
        self.assertEqual((result['count'], result['ready'], result['quarter_turn_count']), (1, 0, 1))
        self.assertEqual(result['reasons'], {'quarter_turn': 1, 'turntable_unconfirmed': 3})

    def test_vidage_documente_et_effacement_generique(self):
        rows = []
        for index in range(5):
            identity, start = index + 1, index * 10
            rows += alpha_cycle(start, identity) + [
                (start + 2, alpha_measure(identity, length=140 if identity == 4 else 100)),
                (start + 3, alpha_valid(identity))]
            if identity == 4:
                rows += [(34, alpha_withdrawal(identity)), (35, 'T5v: Une demande de vidage complet'),
                         (36, 'Suppression de toutes les boites')]
                rows += [(37, f'- supp. de T5 la boite Id:{n} ref:FICTIF lot:FICTIF') for n in range(1, 4)]
                rows.append((38, 'envoi en UDP la liste des boites valides sur T5. 0 boite(s)'))
        rows.append((45, 'Suppression de toutes les boites'))
        result = self.qualify(rows, 5)
        self.assertEqual((result['count'], result['ready'], result['ready_evacuated'], result['ready_cleared']),
                         (0, 4, 3, 1))
        group = result['details']['ready_without_pick']['ready_evacuated']
        self.assertEqual([row['id_alpha'] for row in group['occurrences']], [3, 2, 1])
        self.assertIn('Début du vidage', [row['label'] for row in group['occurrences'][0]['proofs']])
        before = result['before_robot_pick']
        self.assertEqual((before['count'], before['reasons']), (4, {'drain': 3, 'uncertain': 1}))
        self.assertEqual(before['details']['uncertain']['t5_clear_logged']['count'], 1)
        ready = before['details']['drain']['ready_at_drain']
        self.assertEqual([row['id_alpha'] for row in ready['occurrences']], [3, 2, 1])

    def test_refus_et_suppressions_individuelles_avant_la_prise(self):
        rows = alpha_cycle(1, 1) + [
            (3, 'Change réf dernière boite transférer (IdBdD:1 IdT5:1) FICTIF -> ALPHA-INC-1[Lz]'),
            (4, "Suppr. la boite IdA:1 car elle était 'ALPHA-INC-1[Lz]'")]
        rows += alpha_cycle(10, 2) + [
            (12, 'T5: Suppr. dern. boite chargée car largeur lue sur T5 < 2mm (et C9=0) ...'),
            (13, 'Suppr. dernière boite transférer (IdBdD:2 IdT5:2 Ref:FICTIF)')]
        rows += [(20, "idCB1: la réf. 3400000000016 n'est pas dans les tables, elle est donc 'A DETRUIRE' "
                      '(pas dans BdD, refus de création dans param)')]
        before = self.qualify(rows, 3)['before_robot_pick']
        self.assertEqual((before['count'], before['reasons']), (3, {'individual': 3}))
        individual = before['details']['individual']
        self.assertEqual(set(individual), {'laser_check', 'width_under_2_removal', 'creation_refused'})
        width, = individual['width_under_2_removal']['occurrences']
        self.assertEqual(width['id_alpha'], 2)
        self.assertIn('Largeur inférieure à 2 mm et C9 inactif', [row['label'] for row in width['proofs']])

    def test_prise_rapprochee_exclue_sur_le_bon_cycle(self):
        rows = alpha_cycle(1, 1) + [(3, '@T1@OMEGA:T5-DEL-PACK@Ok@1'),
                                     (4, "Suppr. la boite IdA:1 car elle était 'FICTIF'")]
        rows += alpha_cycle(10, 1) + [(12, "Suppr. la boite IdA:1 car elle était 'FICTIF'")]
        path = log(self.root / 'TracAlpha1.old', rows)
        sources = [{'filepath': path, 'line_offset': 100}]
        picks = [{'filepath': str(path.resolve()), 'line_offset': 100,
                  'source_stat': source_stat(path), 'lines': [(8, 1)]}]
        self.assertEqual(qualify_alpha_picks(sources, 2)['before_robot_pick']['count'], 2)
        before = qualify_alpha_picks(sources, 2, pick_sources=picks)['before_robot_pick']
        self.assertEqual((before['count'], before['reasons']), (1, {'individual': 1}))
        remaining, = before['details']['individual']['removal_reason_unknown']['occurrences']
        self.assertEqual((remaining['source_line'], remaining['line']), (16, 116))

    def test_qualification_compte_les_deux_passages_de_la_meme_serie(self):
        rows = []
        for start, identity in ((0, 1), (20, 2)):
            rows += alpha_cycle(start, identity, serial='ABCD1234') + [
                (start + 2, alpha_measure(identity)), (start + 3, alpha_valid(identity)),
                (start + 4, alpha_withdrawal(identity))]
        result = self.qualify(rows, 2)
        self.assertEqual((result['count'], result['ready']), (2, 2))
        self.assertEqual(result['reasons'], {'t5_validated': 2})
        self.assertNotIn('ABCD1234', json.dumps(result))

    def test_validation_locale_independante_des_messages_robot(self):
        rows = [(1, alpha_creation(1)), (2, alpha_measure(1, length=130)), (3, alpha_valid(1)),
                (4, alpha_withdrawal(1)), (6, alpha_creation(2)), (8, alpha_measure(2)),
                (9, alpha_valid(2)), (10, 'Change réf dernière boite transférer (IdBdD:2 IdT5:2) FICTIF -> ALPHA-INC-2[Dinh]'),
                (11, alpha_withdrawal(2)), (12, alpha_creation(3)), (13, alpha_valid(3))]
        noise = [(4, 'UDP trame ' + alpha_valid(2)), (13, 'UDP: ' + alpha_withdrawal(3)),
                 (14, '@T9@OMEGA:T5-DEL-PACK@Ok@3')]
        plain = self.estimate(rows, 4, offset=100)
        noisy = self.estimate(sorted(rows + noise), 4, offset=100)
        expected = {'t5_validated': 1, 'reference_unconfirmed': 1,
                    'withdrawal_unseen': 1, 'passage_unlinked': 1}
        self.assertEqual(plain['reasons'], expected)
        self.assertEqual(noisy['reasons'], expected)
        self.assertEqual(noisy['count'], plain['count'])
        group = plain['details']['reference_unconfirmed']['t5_inconsistent_dimensions']
        self.assertEqual(group['occurrences'][0]['line'], 109)
        self.assertNotIn('t5_validated', plain['details'])
        self.assertEqual(plain['details']['passage_unlinked']['unlinked_unattributed']['count'], 1)

    def test_repassage_rattache_au_numero_de_serie_du_cycle(self):
        def passage(start, identity, serial):
            return [(start, f'idCB1: --> Réf:FICTIF PRODUIT SN:{serial}'),
                    (start + 1, alpha_creation(identity)),
                    (start + 2, f'Historise Lot, SN et DP pour FICTIF produit sn:{serial}'),
                    (start + 3, alpha_measure(identity)), (start + 4, alpha_valid(identity)),
                    (start + 5, alpha_withdrawal(identity))]

        rows = passage(0, 7, 'ABCD1234') + passage(30, 7, 'ABCD1234')
        rows += passage(45, 8, 'ZYXW4321')
        rows += [(65, 'version logiciel VBalpha: FICTIF')] + passage(70, 9, 'ZYXW4321')
        result = self.estimate(rows, 4)
        self.assertEqual(result['reasons'], {'replayed': 1, 't5_validated': 3})
        replay = result['details']['replayed']['replay_after_validation']['occurrences'][0]
        self.assertEqual(replay['source_line'], 7)
        self.assertEqual(replay['proofs'][0]['source_line'], 9)
        self.assertNotIn('ABCD1234', json.dumps(result))

    def test_repli_dimensionnel_et_quart_de_tour(self):
        success = 'SendCde: envoi cde machine(4): MR,12,1,20,800    --> Ok'
        failure = success.replace('Ok', 'Erreur')
        rows = [(1, alpha_creation(1)), (2, alpha_measure(1, 43, 34, 105)), (3, alpha_withdrawal(1)),
                (4, alpha_creation(2)), (5, alpha_measure(2, 44, 34, 105)), (6, alpha_withdrawal(2)),
                (50, alpha_creation(3)), (51, alpha_measure(3, 105, 31, 43)), (52, alpha_withdrawal(3)),
                (82, success),
                (90, alpha_creation(4)), (91, alpha_measure(4, 105, 31, 43)), (92, alpha_withdrawal(4)),
                (93, failure),
                (105, alpha_creation(5)), (106, alpha_measure(5, 105, 31, 43)), (107, alpha_withdrawal(5)),
                (110, alpha_creation(6)), (112, alpha_measure(6, 0, 31, 43)), (113, alpha_withdrawal(6)),
                (115, success)]
        result = self.estimate(rows, 6)
        self.assertEqual(result['count'], 2)
        self.assertEqual(result['fallback_passages'], 6)
        self.assertEqual(result['reasons'], {'fallback_dimensions': 1, 'dimensions_outside': 3,
                                           'quarter_turn': 1, 'measurement_unavailable': 1})

    def test_source_perimee_est_indisponible(self):
        path = log(self.root / 'TracAlpha1.old', [(1, alpha_creation(1)), (4, alpha_withdrawal(1))])
        result = estimate_alpha_storage([{'filepath': path, 'source_stat': (0, 0)}], 1)
        self.assertFalse(result['available'])
        self.assertEqual(result['unavailable_sources'], [path.name])

    def test_compteurs_alpha_sur_couverture_partielle(self):
        rows = alpha_cycle(0, 1) + [(3, alpha_measure(1)), (4, alpha_valid(1)), (5, alpha_withdrawal(1))]
        rows += alpha_cycle(8, 2)
        trace = log(self.root / 'TracAlpha1.old', rows)
        missing = {'filepath': self.root / 'TracAlpha1_001.old'}
        radar = {'axes': [{'id': 'robot'}, {'id': 'good_picks'}]}
        result, _ = _prepare_alpha_passages({'sources': [{'filepath': trace}, missing]}, 4, None, None, radar, None)
        self.assertEqual(result['pick_summary'], {'total': 4, 'confirmed': 1, 'without': 1, 'uncovered': 2})
        self.assertEqual(radar['axes'], [{'id': 'robot'}])
        result, _ = _prepare_alpha_passages({'sources': [missing]}, 4, None, None, radar, None)
        self.assertEqual(result['pick_summary'], {'total': 4, 'confirmed': None, 'without': None, 'uncovered': 4})

    def test_parcours_t5_incomplet_detaille_si_identites_concordantes(self):
        rows = [(1, alpha_creation(1)), (2, alpha_valid(1)), (3, alpha_withdrawal(1)),
                (5, 'idCB1: --> Réf:FICTIF PRODUIT FICTIF')]
        result = self.estimate(rows, 2, offset=50)
        details = result['details']['passage_unlinked']
        self.assertEqual(list(details), ['read_without_t5'])
        self.assertEqual(details['read_without_t5']['occurrences'][0]['line'], 55)
        insufficient = self.estimate(rows, 3)['details']['passage_unlinked']
        self.assertEqual(insufficient['unlinked_unattributed'], {'count': 2, 'occurrences': []})

    def test_petits_reculs_mesures_depuis_le_plus_haut_horodatage(self):
        stamps = [100, 83, 80, 81, 79, None, 78, 100]
        epochs = [0, 0, 0, 0, 0, 0, 0, 1]
        rows = [(line, '', tick, epoch) for line, (tick, epoch) in enumerate(zip(stamps, epochs), 1)]
        result = list(_segmented_rows(rows))
        self.assertEqual([row[3] for row in result], [1, 1, 1, 1, 2, 2, 2, 3])
        self.assertEqual([row[:3] for row in result], [row[:3] for row in rows])

    def test_recul_bref_preserve_la_lecture_et_les_motifs_amont(self):
        from Tools.validate_cb1_scenarios import identify

        rows = alpha_cycle(4, 1)
        rows = rows[:1] + [(3, rows[1][1])] + rows[2:]
        rows += [(7, alpha_measure(1)), (8, alpha_valid(1)), (9, alpha_withdrawal(1))]
        rows += list(enumerate(identify(), 11))
        rows += [(20, 'T2: Transfert de T2->EA terminé'), (21, 'idCB1: --> Réf:ALPHA-INC-A'),
                 (22, 'T2: Transfert de T2->EA terminé'), (23, 'idCB1: --> Réf:AUTRE')]
        result = self.qualify(rows, 4)
        self.assertEqual((result['count'], result['observed']), (1, 1))
        uncertain = result['before_robot_pick']['details']['uncertain']
        self.assertEqual({key: group['count'] for key, group in uncertain.items()},
                         {'camera_multiple_cb1': 1, 'camera_unknown_cb1': 1, 'read_without_t5': 1})
        self.assertTrue(any('2 codes' in row['label']
                            for row in uncertain['camera_multiple_cb1']['occurrences'][0]['proofs']))

        # Un fichier distinct ne peut pas fournir une lecture à une création.
        first = log(self.root / 'lecture.old', [alpha_cycle(1, 1)[0]])
        second = log(self.root / 'creation.old', [(2, alpha_creation(1)), (3, alpha_measure(1)),
                     (4, alpha_valid(1)), (5, alpha_withdrawal(1))])
        separated = qualify_alpha_picks([{'filepath': first}, {'filepath': second, 'line_offset': 100}], 2)
        self.assertEqual(separated['reasons'], {'camera_unconfirmed': 1, 'passage_unlinked': 1})

    def test_rapport_suite_a_verifier_lignes_paginees_et_pdf(self):
        import pypdfium2 as pdfium
        from playwright.sync_api import sync_playwright
        from Models.loading_worker import run

        rows = alpha_cycle(1, 1) + [(3, alpha_measure(1)), (4, alpha_valid(1)), (5, alpha_withdrawal(1))]
        for index in range(21):
            rows.extend([(10+2*index, 'T2: Transfert de T2->EA terminé'),
                         (11+2*index, f'idCB1: --> Réf:PRODUIT{index}')])
        path = log(self.root / 'TracAlpha1.old', rows)
        output = self.root / 'reports'
        output.mkdir()
        messages = defaultdict(list)
        run({'mode': 'file', 'path': str(path), 'session': str(self.root)},
            lambda key, value: messages[key].append(value))
        from Models.frame_store import FrameStore
        with FrameStore(messages['entry'][0]['store']) as frames:
            report = write_diagnostic_report([], output, frames)
        payload = json.loads(next(output.glob('report_data_*.json')).read_text(encoding='utf8'))
        group = payload['before_robot_pick']['details']['uncertain']['read_without_t5']
        self.assertEqual(group['count'], 21)
        bridge = ReportBridge()
        self.addCleanup(bridge.close)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel='msedge', headless=True)
            page = browser.new_page()
            page.goto(bridge.register(report))
            page.wait_for_selector('[data-connected=true]')
            page.locator('button[data-pick-slice=without]').click()
            subgroup = page.locator('.pick-distribution [data-alpha-detail=read_without_t5]')
            subgroup.locator('summary').click()
            subgroup.get_by_role('button', name='Suivantes').click()
            self.assertEqual(subgroup.locator('.alpha-page-range').inner_text(), '21 à 21 sur 21')
            subgroup.locator('button.robot-occurrence').click()
            target, done, response = bridge.commands.get(timeout=5)
            response.update(ok=True, line=target['line'])
            done.set()
            self.assertEqual((target['line'], target['source_line']), (group['occurrences'][-1]['line'], True))
            with page.expect_download() as downloaded:
                page.locator('[data-pdf]').click()
            with pdfium.PdfDocument(downloaded.value.path()) as document:
                pdf_text = '\n'.join(item.get_textpage().get_text_range() for item in document)
            self.assertIn('Code produit lu, création T5 non retrouvée', pdf_text)
            browser.close()

    def test_rapport_alpha_navigation_et_pdf(self):
        import pypdfium2 as pdfium
        from playwright.sync_api import sync_playwright
        from Models.loading_worker import run

        rows = alpha_cycle(0, 10) + [(3, alpha_measure(10)), (4, alpha_valid(10)), (8, alpha_withdrawal(10))]
        for index in range(21):
            identity, start = 100 + index, 15 + 5 * index
            rows += alpha_cycle(start, identity) + [(start + 1, alpha_measure(identity, 31, 40)),
                (start + 2, f'Change réf dernière boite transférer (IdBdD:{identity} IdT5:{identity}) '
                            f'FICTIF -> ALPHA-INC-{identity}[Dinh]'),
                (start + 3, alpha_withdrawal(identity))]
        rows += alpha_cycle(130, 121) + [
            (132, 'Change réf dernière boite transférer (IdBdD:121 IdT5:121) FICTIF -> ALPHA-INC-121[Lz]'),
            (133, "Suppr. la boite IdA:121 car elle était 'ALPHA-INC-121[Lz]'")]
        rows += alpha_cycle(140, 122) + [(142, alpha_measure(122)), (143, alpha_valid(122)),
            (144, 'T5v: Une demande de vidage complet'), (145, 'Suppression de toutes les boites'),
            (146, '- supp. de T5 la boite Id:122 ref:FICTIF lot:FICTIF'),
            (147, 'envoi en UDP la liste des boites valides sur T5. 0 boite(s)')]
        rows += alpha_cycle(150, 11) + [(152, alpha_measure(11))]
        source = log(self.root / 'TracAlpha1.old', rows)
        states = defaultdict(list)
        run({'mode': 'file', 'path': str(source), 'session': str(self.root)},
            lambda kind, data: states[kind].append(data))
        output = self.root / 'rapport'
        run({'mode': 'report', 'store': states['entry'][0]['store'], 'incidents': [],
             'output_dir': str(output), 'source_name': 'FICTIF'},
            lambda kind, data: states[kind].append(data))
        report = Path(states['result'][-1])
        payload = json.loads(next(output.glob('report_data_*.json')).read_text(encoding='utf-8'))
        estimate = payload['alpha_qualified_picks']
        self.assertEqual((estimate['count'], estimate['total']), (1, 25))
        self.assertEqual(estimate['withdrawn_outside'], 21)
        self.assertEqual(estimate['pick_summary'], {'total': 25, 'confirmed': 22, 'without': 3, 'uncovered': 0})
        self.assertNotIn('good_picks', [row['id'] for row in payload['health_radar']['axes']])
        before = payload['before_robot_pick']
        self.assertEqual(before['reasons'], {'individual': 1, 'drain': 1, 'uncertain': 1})
        before_example, = before['details']['uncertain']['cycle_end_unseen']['occurrences']
        subgroups = estimate['details']['reference_unconfirmed']
        self.assertEqual(list(subgroups), ['on_edge'])
        self.assertEqual(subgroups['on_edge']['count'], 21)
        occurrences = subgroups['on_edge']['occurrences']
        self.assertEqual([row['id_alpha'] for row in occurrences], list(range(120, 99, -1)))
        evidence = occurrences[-1]
        self.assertTrue(evidence['box_navigation']['spans'])
        self.assertTrue(evidence['final_reference'].endswith('[Dinh]'))
        bridge = ReportBridge()
        self.addCleanup(bridge.close)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel='msedge', headless=True)
            page = browser.new_page(viewport={'width': 390, 'height': 900})
            page.goto(bridge.register(report))
            page.wait_for_selector('[data-connected=true]')
            counter = page.locator('a.good-box-counter')
            self.assertEqual(counter.locator('.unknown-caption').inner_text(), 'Prise')
            self.assertEqual(counter.locator('.unknown-values').inner_text(), '22')
            self.assertEqual(page.locator('.counter-population').inner_text(), '25 passages')
            self.assertEqual(page.locator('.counter-grid .unknown-caption').all_text_contents(), ['Unknown', 'Prise', 'Rejet'])
            self.assertEqual(page.locator('.box-counters .counter-grid > *').count(), 3)
            chart = page.locator('.pick-chart')
            bilan = page.locator('#bilan-prises-robot')
            self.assertFalse(bilan.is_visible())
            self.assertEqual(chart.locator('button[data-pick-slice] b').all_text_contents(), ['1', '21', '3'])
            yellow = chart.locator('button[data-pick-slice=withdrawn]')
            yellow.hover()
            self.assertTrue(chart.locator('[data-pick-detail=withdrawn]').is_visible())
            self.assertIn('Référence produit incertaine', chart.locator('[data-pick-detail=withdrawn]').inner_text())
            red = chart.locator('button[data-pick-slice=without]')
            red.focus()
            self.assertIn('Prêtes sur T5 lors du vidage', chart.locator('[data-pick-detail=without]').inner_text())
            red.press('Escape')
            self.assertFalse(chart.locator('[data-pick-detail=without]').is_visible())
            distribution = bilan.locator('.pick-distribution')
            sections = distribution.locator('[data-pick-section]')
            for key, count in (('qualified', '1'), ('withdrawn', '21'), ('without', '3')):
                chart.locator(f'button[data-pick-slice={key}]').press('Enter')
                self.assertEqual(bilan.get_attribute('data-pick-view'), key)
                self.assertEqual(sections.locator('b').all_text_contents(), [count])
                self.assertEqual(sections.get_attribute('data-pick-section'), key)
                self.assertTrue(distribution.locator('.pick-distribution-strip').is_visible())
                bilan.locator('[data-pick-bilan-close]').click()
                self.assertFalse(bilan.is_visible())
            counter.click()
            self.assertFalse(page.get_by_text('Boîtes retenues', exact=True).count())
            self.assertEqual(sections.locator('b').all_text_contents(), ['1', '21'])
            self.assertEqual(distribution.locator('.pick-distribution-detail h3').inner_text(), 'Prises directes')
            self.assertEqual(bilan.locator('.robot-picks-heading button').all_text_contents(), ['Fermer'])
            sections.filter(has_text='hors qualification').click()
            subgroup = distribution.locator('[data-alpha-detail=on_edge]')
            subgroup.locator('summary').click()
            subgroup.get_by_role('button', name='Suivantes').click()
            self.assertEqual(subgroup.locator('.alpha-page-range').inner_text(), '21 à 21 sur 21')
            subgroup.locator('button.robot-occurrence').click(no_wait_after=True)
            target, complete, response = bridge.commands.get(timeout=5)
            response.update(ok=True)
            complete.set()
            self.assertEqual(target['box_navigation'], evidence['box_navigation'])
            no_pick = page.locator('a.no-pick-counter')
            self.assertEqual(no_pick.locator('.unknown-values').inner_text(), '3')
            no_pick.click()
            self.assertEqual(page.evaluate('location.hash'), '#bilan-prises-robot')
            self.assertEqual(sections.locator('b').all_text_contents(), ['3'])
            self.assertEqual(distribution.locator('[data-pick-reason] b').all_text_contents(), ['1', '1', '1'])
            for reason, detail, identity in (('individual', 'laser_check', 121), ('drain', 'ready_at_drain', 122)):
                distribution.locator(f'[data-pick-reason={reason}]').click()
                proof = distribution.locator(f'[data-alpha-detail={detail}]')
                proof.locator('summary').click()
                self.assertIn(f'IdA {identity}', proof.locator('button.robot-occurrence').inner_text())
            distribution.locator('[data-pick-reason=uncertain]').click()
            uncertain = distribution.locator('[data-alpha-detail=cycle_end_unseen]')
            uncertain.locator('summary').click()
            uncertain.locator('button.robot-occurrence').click(no_wait_after=True)
            target, complete, response = bridge.commands.get(timeout=5)
            response.update(ok=True)
            complete.set()
            self.assertEqual(target['box_navigation'], before_example['box_navigation'])
            self.assertTrue(page.evaluate('document.documentElement.scrollWidth<=innerWidth'))
            with page.expect_download() as download:
                page.locator('[data-pdf]').click()
            with pdfium.PdfDocument(download.value.path()) as document:
                text = '\n'.join(p.get_textpage().get_text_range() for p in document)
            self.assertIn('Prises qualifiées', text)
            self.assertIn('Prises · 22 / 25 passages', text)
            self.assertIn('Sans prise confirmée · 3 / 25 passages', text)
            self.assertIn('Prises confirmées 22 / 25', text)
            self.assertIn('Prises confirmées hors qualification 21', text)
            self.assertIn('Sans prise confirmée 3', text)
            self.assertNotIn('Passages hors compteur', text)
            self.assertNotIn('Prêtes sur T5 avant correction', text)
            self.assertIn('Refus et suppressions (sous-total)', text)
            self.assertIn("· Boîtes évacuées lors d'un vidage collectif 1", text)
            self.assertIn('Prêtes sur T5 lors du vidage · 1', text)
            chart.locator('[data-pick-open]').click()
            self.assertEqual(sections.locator('b').all_text_contents(), ['1', '21', '3'])
            self.assertEqual(subgroup.locator('.alpha-page-range').inner_text(), '21 à 21 sur 21')
            sections.filter(has_text='Sans prise confirmée').click()
            self.assertIn('IdA 11', uncertain.locator('button.robot-occurrence').inner_text())
            page.goto(report.as_uri())
            page.locator('[data-pick-open]').click()
            self.assertEqual(bilan.get_attribute('data-pick-view'), 'full')
            subgroup.locator('summary').click()
            self.assertIn('IdA 120', subgroup.locator('.robot-occurrence').first.inner_text())
            self.assertTrue(subgroup.locator('.robot-occurrence').first.is_disabled())
            browser.close()


class OmegaAnalysisTests(unittest.TestCase):
    def setUp(self):
        (ROOT / 'build').mkdir(exist_ok=True)
        directory = TemporaryDirectory(dir=ROOT / 'build')
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.sources = alpha_files(self.root)
        self.attachments = self.root / 'liaison'
        self.attachments.mkdir()

    def replay_passage(self, start, identity, transaction, serial):
        return [
            (start, f'idCB1: --> Réf:FICTIF PRODUIT SN:{serial}'),
            (start + 1, alpha_creation(identity)),
            (start + 2, f'Historise Lot, SN et DP pour FICTIF produit sn:{serial}'),
            (start + 3, alpha_measure(identity)),
            (start + 4, f'@T{transaction}@OMEGA:T5-DEL-PACK@Ok@{identity}'),
        ]

    def test_followups_distinguish_actions_replies_and_unattributable_context(self):
        error = "r rep ='Err NOK (-25)'"
        path = omega_log(self.attachments / 'TracOmega001.old', [
            (3, 100, 1, ['GRIPPER PUTE 1x boîte(s): Code:FICTIF face:2 G17', error]),
            (63, 101, 2, ['GRIPPER PUTA 1x boîte(s): Code:FICTIF', 'Erreur de déplacement', error]),
            (123, 102, 3, ['GRIPPER EMPTY-NW 1x boîte(s)', error]),
            (183, 103, 4, ['Erreur de déplacement']),
            (243, 104, 5, ['GRIPPER PUTA 1x boîte(s): Code:AUTRE', error]),
        ])
        result = analyze_rangements(self.sources, [path])
        families = result['unknown_followups']
        self.assertEqual({key: value['count'] for key, value in families.items()},
                         {'PUTE_failed': 1, 'PUTA_failed': 1, 'EMPTY': 1, 'movement_error': 1, 'unattributed': 1})
        self.assertEqual(result['counts']['unknown'], 5)
        puta = families['PUTA_failed']['examples'][0]['next_action']
        self.assertTrue(puta['attributed'])
        self.assertEqual(len(puta['evidence']), 3)
        self.assertIn('Erreur de déplacement', puta['evidence'][1]['text'])
        contextual = families['unattributed']['examples'][0]['next_action']
        self.assertEqual((contextual['kind'], contextual['attributed']), ('PUTA', False))
        self.assertTrue(all(result['counts'][key] == 0 for key in ('stored', 'returned', 'ejected')))
        copy = omega_log(self.attachments / 'copie.old', [
            (3, 100, 1, ['GRIPPER PUTA 1x boîte(s): Code:FICTIF', error]),
        ])
        result = analyze_rangements(self.sources, [path, copy])
        families = result['unknown_followups']
        self.assertNotIn('PUTE_failed', families)
        self.assertEqual(families['unattributed']['count'], 2)
        self.assertFalse(next(case['next_action']['attributed'] for case in families['unattributed']['examples']
                              if case['id_alpha'] == 100))

    def test_followups_distinguish_end_of_file_and_a_late_put_without_reply(self):
        path = omega_log(self.attachments / 'TracOmega001.old', [(3, 100, 1, [])])
        result = analyze_rangements(self.sources, [path])
        case, = result['unknown_followups']['end_of_trace']['examples']
        self.assertTrue(case['next_action']['attributed'])
        with path.open('a', encoding='latin-1') as stream:
            stream.write('26|15:29:00.0 GRIPPER PUTA 1x boîte(s): Code:FICTIF\n')
        result = analyze_rangements(self.sources, [path])
        self.assertEqual(result['counts']['stored'], 0)
        case, = result['unknown_followups']['end_of_trace']['examples']
        self.assertIn('GRIPPER PUTA', case['next_action']['evidence'][0]['text'])
        with path.open('a', encoding='latin-1') as stream:
            stream.write('FERMETURE DE LA TRACE\n')
        result = analyze_rangements(self.sources, [path])
        self.assertEqual(result['unknown_followups']['end_of_trace']['count'], 1)
        with path.open('a', encoding='latin-1') as stream:
            stream.write("OUVERTURE DE LA TRACE le 26/10/2026\n26|15:29:01.0 r rep ='OK'\n")
        result = analyze_rangements(self.sources, [path])
        self.assertEqual(result['counts']['stored'], 0)
        self.assertNotIn('end_of_trace', result['unknown_followups'])

    def test_put_success_retry_and_confirmed_returns(self):
        shelf = 'GRIPPER PUTE 1x boîte(s): Code:FICTIF face:2 G17'
        chute = 'GRIPPER PUTA 1x boîte(s): Code:FICTIF P02-01'
        ok, error = "r rep ='OK'", "r rep ='Err NOK (-25)'"
        returned = ["vide toutes ces boites dans la 'zone de retour'",
                    'GRIPPER EMPTY 1x boîte(s)', ok, '--> 80 mm de boite(s) vue(s)']
        path = omega_log(self.attachments / 'TracOmega001.old', [
            (3, 100, 1, [shelf, ok]),
            (63, 101, 2, [chute, ok]),
            (123, 102, 3, [shelf, ok, 'Erreur PUTE', *returned]),
            (183, 103, 4, [chute, error, *returned]),
            (243, 104, 5, [chute, error, shelf, ok]),
        ])
        result = analyze_rangements(self.sources, [path])
        self.assertEqual((result['counts']['stored'], result['counts']['omega_return']), (3, 2))
        groups = result['destination_breakdowns']
        self.assertEqual(groups['stored']['PUTA']['examples'][0]['destination'], 'P02-01')
        self.assertEqual(groups['stored']['PUTE']['count'], 2)
        for kind in ('PUTE_failed', 'PUTA_failed'):
            case, = groups['omega_return'][kind]['examples']
            self.assertTrue(any(kind[:4] in row['text'] for row in case['proof']))
            self.assertTrue(any('80 mm' in row['text'] for row in case['proof']))

        copy = omega_log(self.attachments / 'copie.old', [(3, 100, 1, [shelf, error])])
        result = analyze_rangements(self.sources, [path, copy])
        self.assertEqual(result['counts']['stored'], 2)
        self.assertEqual(result['unknown_followups']['unattributed']['examples'][0]['id_alpha'], 100)

        omega_log(path, [(3, 100, 1, [shelf, error, *returned[:-1],
                                       '--> 0 mm de boite(s) vue(s)'])])
        result = analyze_rangements(self.sources, [path])
        self.assertEqual(result['counts']['omega_return'], 0)
        self.assertEqual(result['unknown_followups']['PUTE_failed']['count'], 1)

    def test_three_same_reference_gets_over_two_minutes(self):
        path = omega_log(self.attachments / 'groupement.old', [
            (3, 100, 1, []), (63, 101, 2, []), (123, 102, 3, [
                'GRIPPER MT 1x boîte(s)', "r rep ='OK'",
                'GRIPPER PUTA 3x boîte(s): Code:FICTIF P02-01',
                '--> avant op. PacksOnGripper: [1-FICTIF(100x20x80 3g y=80)] '
                '[2-FICTIF(100x20x80 3g y=160)] [3-FICTIF(100x20x80 3g y=240)]',
                "r rep ='OK'",
            ]),
        ])
        lines = path.read_text(encoding='latin-1').splitlines()
        pack = '--> avant op. PacksOnGripper: [1-FICTIF(100x20x80 3g y=80)]'
        for time, content in [('15:28:05', pack + ' [2-FICTIF(100x20x80 3g y=160)]'),
                              ('15:27:05', pack)]:
            position = next(i for i, line in enumerate(lines) if time in line)
            lines.insert(position + 1, lines[position].split(' GRIPPER')[0] + ' ' + content)
        trace = '\n'.join(lines)
        path.write_text(trace, encoding='latin-1')
        result = analyze_rangements(self.sources, [path])
        group = result['destination_breakdowns']['stored']['PUTA']
        self.assertEqual([row['id_alpha'] for row in group['examples']], [102, 101, 100])
        path.write_text(trace.replace('PUTA 3x', 'PUTA 2x'), encoding='latin-1')
        self.assertEqual(analyze_rangements(self.sources, [path])['counts']['stored'], 0)

    def test_replay_rewind_stays_in_current_segment(self):
        from unittest.mock import Mock
        from Models.frame_store import FrameStore, write_frame_store
        from Models.state import MachineState
        from Views.traceView import TraceView

        matrix = [MachineState(line_num=i + 1, timestamp=t) for i, t in enumerate([0, 1, 2, 4, 5, 6, 8])]
        path = self.root / 'replay-frames'
        write_frame_store(matrix, path, source_metadata={'segments': [{'first_frame': 0}, {'first_frame': 3}]})
        with FrameStore(path) as frames:
            owner = Mock()
            owner._frames = frames
            owner._frame_for_file_line.side_effect = frames.frame_index_for_line
            TraceView._rewind_for_report(owner, 5, 2)
            owner._go_to.assert_called_once_with(3)
            owner._go_to.reset_mock()
            TraceView._rewind_for_report(owner, 7, 2)
            owner._go_to.assert_called_once_with(5)

    def retours_alpha(self, scenarios):
        returned = ["demande au gripper de vider tous ces produits (par 'EMPTY') sortie 99 ...",
                    'GRIPPER EMPTY-NW 1x boîte(s)', "r rep ='OK'", '--> 80 mm de boite(s) vue(s)']
        cases = [(20*i, 100+i, 1+i, [*scenario, *returned]) for i, scenario in enumerate(scenarios)]
        log(self.sources[0]['filepath'], [(t+4, f'@T{txn}@OMEGA:T5-DEL-PACK@Ok@{ida}')
                                        for t, ida, txn, _ in cases])
        path = omega_log(self.attachments / 'TracOmega001.old', cases)
        return analyze_rangements(self.sources, [path])

    def test_scenarios_retour_alpha(self):
        turn = 'fin retournement boite sur le plateau tournant (Ok)'
        request = 'SAE:demande mesure boite FICTIF id='
        correct = 'dimensions (lxHxL) correctes (mesure-BdD) dl=2 dH=-2 dL=3'
        update = 'MAJ des dimensions de la boite sur le gripper '
        scenarios = {
            'no_operation': [],
            'turned': [turn],
            'turn_error': ['défaut sur le PLATEAU TOURNANT'],
            'measure_unconfirmed': [request+'603'],
            'dimensions': [request+'604', 'dimensions (lxHxL) non conformes'],
            'measure_failed': [request+'605', 'mesure impossible'],
            'measured': [request+'606', correct, update+'(id:606 idA:106 )'],
            'measured_turn': [request+'607', correct, update+'(id:607 idA:107 )', turn],
            'unreadable': ['Rejet-T-Alpha code-barres illisible'],
            'atypical': ['GRIPPER PUTE 1x boîte(s): Code:FICTIF', "r rep ='Err NOK (-25)'"],
        }
        result = self.retours_alpha(scenarios.values())
        families = result['destination_breakdowns']['returned']
        self.assertEqual(result['counts']['returned'], len(scenarios))
        self.assertEqual(set(families), set(scenarios))
        for i, key in enumerate(scenarios):
            self.assertEqual(families[key]['count'], 1)
            sample, = families[key]['examples']
            self.assertEqual(sample['id_alpha'], 100+i)
            self.assertEqual(sample['after_return'], 'unlinked')
            self.assertTrue(all(any(text in row['text'] for row in sample['proof']) for text in scenarios[key]))

    def test_retour_charge_multiple_sans_motif_individuel(self):
        path = omega_log(self.attachments / 'groupement.old', [
            (3, 100, 1, []), (63, 101, 2, [
                'Rejet-T-Alpha hors gabarit',
                "demande au gripper de vider tous ces produits (par 'EMPTY') sortie 99 ...",
                'GRIPPER EMPTY-NW 2x boîte(s)',
                '--> avant op. PacksOnGripper: [1-FICTIF(100x20x80 3g y=80)] [2-FICTIF(100x20x80 3g y=160)]',
                "r rep ='OK'", '--> 160 mm de boite(s) vue(s)',
            ]),
        ])
        lines = path.read_text(encoding='latin-1').splitlines()
        index = next(i for i, line in enumerate(lines) if '15:27:05' in line)
        lines.insert(index+1, lines[index].split(' GRIPPER')[0] +
                     ' --> avant op. PacksOnGripper: [1-FICTIF(100x20x80 3g y=80)]')
        path.write_text('\n'.join(lines)+'\n', encoding='latin-1')
        result = analyze_rangements(self.sources, [path])
        self.assertEqual(result['counts']['returned'], 2)
        self.assertEqual(result['destination_breakdowns']['returned']['undetermined']['count'], 2)

    def test_616_retours_pagination_et_relecture(self):
        from playwright.sync_api import sync_playwright

        result = self.retours_alpha([[] for _ in range(616)])
        family = result['destination_breakdowns']['returned']['no_operation']
        self.assertEqual(family['count'], 616)
        self.assertEqual([row['id_alpha'] for row in family['examples']], list(range(715, 99, -1)))
        recent = family['examples'][0]
        recent['note'] = 'Base : dimensions incohérentes · PRODUIT FICTIF 3400000000000'
        load = next(row for row in recent['proof'] if 'GRIPPER GET' in row['text'])
        load['text'] = 'GRIPPER GET 1x boîte(s): Code:ALPHA-INC-0B2[Dinh] l:55 h:65 L:132mm 47,7g dL:-266 dW:99 face:1 Z9901'
        payload = build_report_payload([], source_name='Retours fictifs')
        payload['robot_outcomes'] = _prepare_robot_outcomes(result, None, None, None, None)
        with patch('Models.diagnostic_report.build_report_payload', return_value=payload):
            report = write_diagnostic_report([], self.root / 'rapport')
        bridge = ReportBridge()
        self.addCleanup(bridge.close)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel='msedge', headless=True)
            page = browser.new_page()
            page.set_default_timeout(5000)
            page.goto(bridge.register(report))
            page.wait_for_selector('[data-connected=true]')
            page.locator('button[data-pick-slice=returned]').click()
            group = page.locator('.omega-list')
            self.assertNotIn('plus récentes', page.locator('.pick-distribution-detail').inner_text())
            self.assertEqual(group.locator('.omega-case').count(), 20)
            for _ in range(30):
                group.locator('[data-alpha-direction=next]').click()
            self.assertEqual(group.locator('.alpha-page-range').inner_text(), '601 à 616 sur 616')
            self.assertEqual(group.locator('.omega-case').count(), 16)
            group.locator('.omega-replay').last.click()
            target, complete, response = bridge.commands.get(timeout=5)
            response.update(ok=True)
            complete.set()
            self.assertEqual((target['line'], target['rewind_seconds']), (102, 2))
            group.locator('[data-alpha-direction=previous]').click()
            self.assertEqual(group.locator('.alpha-page-range').inner_text(), '581 à 600 sur 616')
            page.locator('[data-omega-by=after][data-omega-value=unlinked]').click()
            self.assertEqual(group.locator('.alpha-page-range').inner_text(), '1 à 20 sur 616')
            self.assertIn('Pas de suite retrouvée', group.locator('header').inner_text())
            page.locator('[data-omega-by=motive]').filter(has_text='Dimensions incohérentes').click()
            self.assertEqual(group.locator('.omega-case').count(), 1)
            row = group.locator('.omega-case > summary').inner_text()
            for text in ('IdA 715', 'Dimensions incohérentes', 'PRODUIT FICTIF', '3400000000000', '132 × 55 × 65 mm', '47,7 g'):
                self.assertIn(text, row)
            page.locator('[data-omega-clear]').click()
            self.assertEqual(page.locator('[data-omega-by][aria-pressed=true]').count(), 0)
            browser.close()

    def test_repasses_liees_au_rangement_ou_a_une_simple_relecture(self):
        first_serial, second_serial = 'ABC987654', 'XYZ123456'
        rows = (self.replay_passage(3, 100, 1, first_serial)
                + self.replay_passage(63, 101, 2, first_serial)
                + self.replay_passage(123, 102, 3, first_serial)
                + self.replay_passage(183, 103, 4, second_serial)
                + [(245, f'idCB2: --> Réf:FICTIF PRODUIT SN:{second_serial}')])
        log(self.sources[0]['filepath'], rows)
        returned = ["demande au gripper de vider tous ces produits (par 'EMPTY') sortie 99 ...",
                    'GRIPPER EMPTY-NW 1x boîte(s)', "r rep ='OK'", '--> 80 mm de boite(s) vue(s)']
        stock = ['ajout détail boite dans goul.: B1210 FICTIF id:R-602']
        path = omega_log(self.attachments / 'TracOmega001.old',
                         [(3, 100, 1, returned), (63, 101, 2, returned),
                          (123, 102, 3, stock), (183, 103, 4, returned)])
        outcomes = analyze_rangements(self.sources, [path])
        self.assertEqual((outcomes['counts']['returned'], outcomes['counts']['stored']), (3, 1))
        self.assertEqual({row['id_alpha']: row['after_return']
                          for group in outcomes['destination_breakdowns']['returned'].values()
                          for row in group['examples']}, {100: 'returned', 101: 'stored', 103: 'read'})
        repasses = outcomes['repasses']
        self.assertEqual((repasses['linked_returns'], repasses['stored_chains'], repasses['unknown_returns']),
                         (3, 1, 0))
        read_chain, stored_chain = (row['steps'] for row in repasses['chains'])
        self.assertEqual([row['category'] for row in read_chain], ['returned', 'read'])
        self.assertEqual([row['category'] for row in stored_chain], ['returned', 'returned', 'stored'])
        self.assertEqual([row['id_alpha'] for row in stored_chain], [100, 101, 102])
        self.assertTrue(all(proof['alpha_line'] == proof['line'] + 100
                            for row in (*read_chain, *stored_chain) for proof in row['alpha_proof']))
        self.assertEqual(read_chain[1]['proof'], [])
        self.assertEqual(stored_chain[-1]['proof'][-1]['file'], path.name)
        self.assertNotIn(first_serial, json.dumps(repasses))
        self.assertNotIn(second_serial, json.dumps(repasses))

    def test_repassage_exige_une_relecture_precise_dans_le_meme_segment(self):
        serial = 'ABC987654'
        next_read = f'idCB1: --> Réf:FICTIF PRODUIT SN:{serial}'
        initial = self.replay_passage(3, 100, 1, serial)
        returned = ["demande au gripper de vider tous ces produits (par 'EMPTY') sortie 99 ...",
                    'GRIPPER EMPTY-NW 1x boîte(s)', "r rep ='OK'", '--> 80 mm de boite(s) vue(s)']
        path = omega_log(self.attachments / 'TracOmega001.old', [(3, 100, 1, returned)])
        for more in (
                [(50, next_read), (50, next_read)],
                [(40, 'version logiciel VBalpha: FICTIF'), (50, next_read)],
                [(50, next_read + '-AUTRE')],
                [(50, next_read.replace(serial, 'AUTRE123456'))]):
            with self.subTest(more=more):
                log(self.sources[0]['filepath'], initial + more)
                repasses = analyze_rangements(self.sources, [path])['repasses']
                self.assertEqual((repasses['linked_returns'], repasses['unknown_returns']), (0, 1))
                self.assertEqual(repasses['chains'], [])
                self.assertEqual(repasses['unknown_examples'][0]['id_alpha'], 100)
        # Le numéro de série suffit, même longtemps après le dépôt.
        for delay in (1811, 7200):
            log(self.sources[0]['filepath'], initial + [(delay, next_read)])
            self.assertEqual(analyze_rangements(self.sources, [path])['repasses']['linked_returns'], 1)

        # Deux retours concurrents ne revendiquent pas la même relecture.
        second = self.replay_passage(63, 101, 2, serial)
        log(self.sources[0]['filepath'], initial + [(10, next_read)] + second[1:] + [(100, next_read)])
        omega_log(path, [(3, 100, 1, returned), (63, 101, 2, returned)])
        repasses = analyze_rangements(self.sources, [path])['repasses']
        self.assertEqual((repasses['linked_returns'], repasses['unknown_returns']), (0, 2))

    def passage_mesure(self, start, identity, *, product='FICTIF', size=(40, 31, 100), weight='25,4', lot='', serial='',
                       pick=True):
        width, height, length = size
        card = '<Dc2>'.join(['', str(identity), 'Y', product, 'PRODUIT', str(width), str(height), str(length), weight,
                             lot, serial, '0', '31/12/2028', '26/10/2026 15:26:00', '5400'])
        rows = [(start, alpha_creation(identity).replace("'FICTIF'", f"'{product}'")),
                (start + 2, alpha_measure(identity, *size).replace("'FICTIF'", f"'{product}'")),
                (start + 3, f'UDP: Envoi le msg vers robot: @T9@ALPHA:T5-LIST-PACK@T5-State=FREE@{card}')]
        return rows + [(start + 4, f'@T{identity}@OMEGA:T5-DEL-PACK@Ok@{identity}')] * pick

    def suites(self, passages, stored=(), later=()):
        returned = ["demande au gripper de vider tous ces produits (par 'EMPTY') sortie 99 ...",
                    'GRIPPER EMPTY-NW 1x boîte(s)', "r rep ='OK'", '--> 80 mm de boite(s) vue(s)']
        rows, cases = [], []
        for start, identity, fields in passages:
            rows += self.passage_mesure(start, identity, **fields)
            if fields.get('pick', True):
                cases.append((start, identity, identity, [f'ajout détail boite dans goul.: B1210 FICTIF id:R-{identity + 500}']
                              if identity in stored else returned))
        log(self.sources[0]['filepath'], sorted(rows + list(later), key=lambda row: row[0]))
        path = omega_log(self.attachments / 'TracOmega001.old', cases)
        outcomes = analyze_rangements(self.sources, [path])
        return outcomes, {row['id_alpha']: (row['after_return'], row.get('after_probable', False))
                          for group in outcomes['destination_breakdowns'].get('returned', {}).values()
                          for row in group['examples']}

    def test_suite_probable_par_les_mesures(self):
        other = dict(size=(90, 60, 150), weight='80')
        end = [(4000, 104, other)]
        unknown = dict(product='ALPHA-INC-001')
        cases = {
            'retournée, lue au retour': ([(3, 100, unknown), (303, 101, dict(size=(31, 42, 98), weight='22,1', lot='A1', serial='XYZ123456'))],
                                         ('stored', True)),
            'sans balance': ([(3, 100, dict(weight='0')), (303, 101, dict(weight='0'))], ('stored', True)),
            'trop rapide pour être la même': ([(3, 100, {}), (20, 101, {})], ('not_seen', False)),
            'après 30 minutes': ([(3, 100, {}), (1900, 101, {})], ('not_seen', False)),
            'poids différent': ([(3, 100, {}), (303, 101, dict(weight='32'))], ('not_seen', False)),
            'dimensions différentes': ([(3, 100, {}), (303, 101, dict(size=(44, 31, 100)))], ('not_seen', False)),
            'produit différent': ([(3, 100, {}), (303, 101, dict(product='AUTRE'))], ('not_seen', False)),
            'lot différent': ([(3, 100, dict(lot='A1')), (303, 101, dict(lot='B2'))], ('not_seen', False)),
            'code sans série puis avec série': ([(3, 100, dict(lot='A1')), (303, 101, dict(lot='A1', serial='XYZ123456'))],
                                                ('not_seen', False)),
            'deux boîtes semblables': ([(3, 100, {}), (303, 101, {}), (403, 102, {})], ('similar', False)),
        }
        for name, (passages, expected) in cases.items():
            with self.subTest(name):
                outcomes, after = self.suites(passages + end, stored=(101, 102))
                self.assertEqual(after[100], expected)
                repasses = outcomes['repasses']
                self.assertEqual((repasses['linked_returns'], repasses['probable_returns'], repasses['stored_chains'],
                                  repasses['probable_stored_chains']), (0, int(expected[1]), 0, int(expected[1])))
                self.assertNotIn('XYZ123456', json.dumps({key: outcomes[key] for key in ('repasses', 'destination_breakdowns')}))
        outcomes, after = self.suites([(3, 100, {}), (303, 101, dict(size=(41, 30, 102), weight='24,9')), *end], stored=(101,))
        sample = outcomes['destination_breakdowns']['returned']['no_operation']['examples'][-1]
        self.assertEqual(sample['repass']['measures'], [[31, 40, 100, 25.4], [30, 41, 102, 24.9]])
        self.assertEqual([step.get('probable', False) for step in outcomes['repasses']['chains'][0]['steps']], [False, True])

    def test_boite_qui_tourne_et_depots_concurrents(self):
        other = dict(size=(90, 60, 150), weight='80')
        # La même boîte revient deux fois : chaque passage finit en zone de retour avant le suivant.
        _, after = self.suites([(3, 100, {}), (303, 101, {}), (603, 102, {}), (4000, 104, other)], stored=(102,))
        self.assertEqual((after[100], after[101]), (('returned', True), ('stored', True)))
        # Deux boîtes semblables attendent le même retour.
        _, after = self.suites([(3, 100, {}), (13, 101, {}), (303, 102, {}), (4000, 104, other)], stored=(102,))
        self.assertEqual((after[100], after[101]), (('similar', False), ('similar', False)))
        # Une boîte suivie par sa série ne peut pas être le retour d'une autre.
        serial = dict(lot='A1', serial='XYZ123456')
        _, after = self.suites([(3, 100, serial), (13, 101, dict(product='ALPHA-INC-001')), (303, 102, serial),
                                (4000, 104, other)], stored=(102,))
        self.assertEqual((after[100], after[101]), (('stored', False), ('not_seen', False)))

    def test_raisons_d_une_suite_manquante(self):
        serial = dict(lot='A1', serial='XYZ123456')
        _, after = self.suites([(3, 100, serial), (603, 101, dict(size=(90, 60, 150))), (4000, 104, dict(size=(70, 20, 90)))])
        self.assertEqual({key: row[0] for key, row in after.items()}, {100: 'serial_unseen', 101: 'not_seen', 104: 'ended'})

    def test_serie_relue_apres_une_longue_attente_devant_t5(self):
        serial = 'ABC987654'
        first, second = self.replay_passage(3, 100, 1, serial), self.replay_passage(63, 101, 2, serial)
        second = second[:1] + [(second[0][0] + 900 + offset, text) for offset, (_, text) in enumerate(second[1:])]
        log(self.sources[0]['filepath'], first + second)
        returned = ["demande au gripper de vider tous ces produits (par 'EMPTY') sortie 99 ...",
                    'GRIPPER EMPTY-NW 1x boîte(s)', "r rep ='OK'", '--> 80 mm de boite(s) vue(s)']
        path = omega_log(self.attachments / 'TracOmega001.old',
                         [(3, 100, 1, returned), (962, 101, 2, ['ajout détail boite dans goul.: B1210 FICTIF id:R-601'])])
        outcomes = analyze_rangements(self.sources, [path])
        sample, = outcomes['destination_breakdowns']['returned']['no_operation']['examples']
        self.assertEqual((sample['after_return'], sample['repass']['id_alpha']), ('stored', 101))
        self.assertNotIn('after_probable', sample)

    def test_rapport_separe_suites_certaines_probables_et_manquantes(self):
        from playwright.sync_api import sync_playwright

        serial = dict(lot='A1', serial='XYZ123456')
        result, _ = self.suites([(3, 100, serial), (13, 101, dict(size=(60, 50, 120))), (303, 102, serial),
                                 (323, 103, dict(size=(61, 50, 119), weight='26')), (4000, 104, dict(size=(70, 20, 90)))],
                                stored=(102, 103))
        payload = build_report_payload([], source_name='Suites fictives')
        payload['robot_outcomes'] = _prepare_robot_outcomes(result, None, None, None, None)
        with patch('Models.diagnostic_report.build_report_payload', return_value=payload):
            report = write_diagnostic_report([], self.root / 'rapport')
        bridge = ReportBridge()
        self.addCleanup(bridge.close)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel='msedge', headless=True)
            page = browser.new_page()
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.set_default_timeout(5000)
            page.goto(bridge.register(report))
            page.wait_for_selector('[data-connected=true]')
            page.locator('button[data-pick-slice=returned]').click()
            self.assertEqual(page.locator('.omega-facts h4').all_inner_texts()[1:4],
                             ['Suite certaine, même numéro de série · 1', 'Suite probable, mêmes mesures · 1', 'Suite non établie · 1'])
            page.locator('[data-omega-value="stored"][data-omega-by=after]').click()
            rows = page.locator('.omega-case > summary')
            self.assertEqual(rows.count(), 1)
            self.assertIn('IdA 100', rows.inner_text())
            page.locator('[data-omega-value="probable:stored"]').click()
            self.assertEqual(rows.count(), 1)
            for text in ('IdA 101', 'Rangée ensuite, probable', 'IdA 103'):
                self.assertIn(text, rows.inner_text())
            rows.click(position={'x': 5, 'y': 5})
            self.assertIn('120 × 60 × 50 mm, 25,4 g avant le dépôt, 119 × 61 × 50 mm, 26,0 g au retour',
                          page.locator('.omega-measures').inner_text())
            self.assertIn('étapes probables', page.locator('.omega-chain').inner_text())
            page.locator('[data-omega-value="ended"]').click()
            self.assertIn('Fin de la trace ou de l’activité peu après', rows.inner_text())
            with page.expect_download() as download:
                page.locator('[data-pdf]').click()
            import pypdfium2 as pdfium
            with pdfium.PdfDocument(download.value.path()) as document:
                text = ' '.join('\n'.join(p.get_textpage().get_text_range() for p in document).split())
            self.assertIn('Parcours rangés après retour · 1, et 1 probables.', text)
            self.assertFalse(errors, errors)
            browser.close()

    def test_un_cycle_t5_efface_ne_fournit_pas_la_serie_a_une_prise(self):
        serial = 'ABC987654'
        initial = self.replay_passage(3, 100, 1, serial)
        returned = ["demande au gripper de vider tous ces produits (par 'EMPTY') sortie 99 ...",
                    'GRIPPER EMPTY-NW 1x boîte(s)', "r rep ='OK'", '--> 80 mm de boite(s) vue(s)']
        path = omega_log(self.attachments / 'TracOmega001.old', [(3, 100, 1, returned)])
        for removal in (alpha_withdrawal(100), 'Suppression de toutes les boites/goul. en attente'):
            with self.subTest(removal=removal):
                log(self.sources[0]['filepath'], initial[:-1] + [(6, removal), initial[-1],
                    (50, f'idCB1: --> Réf:FICTIF PRODUIT SN:{serial}')])
                outcomes = analyze_rangements(self.sources, [path])
                self.assertEqual(outcomes['counts']['returned'], 1)
                self.assertEqual(outcomes['repasses']['linked_returns'], 0)
                self.assertEqual(outcomes['repasses']['unknown_returns'], 1)

    def test_archive_omega_proofs_keep_exact_source_lines(self):
        from threading import Event
        from zipfile import ZipFile
        from Models.trace_archive import discard_archive, extract_trace_archive

        first, second = omega_files(self.attachments)
        expected = analyze_rangements(self.sources, [first, second])
        path = self.root / 'reception.zip'
        with ZipFile(path, 'w') as archive:
            original = Path(self.sources[0]['filepath'])
            archive.write(original, 'alpha/' + original.name)
            archive.write(first, 'robot-one/' + first.name)
            archive.write(second, 'robot-two/' + second.name)
        alpha = extract_trace_archive(path, Event())
        try:
            result = analyze_rangements([dict(self.sources[0], filepath=alpha)])
            self.assertEqual(result['counts'], expected['counts'])
            self.assertEqual(result['examples']['stored'], expected['examples']['stored'])
        finally:
            discard_archive(alpha)
        with ZipFile(path, 'w') as archive:
            archive.write(original, 'alpha/' + original.name)
            archive.write(first, 'robot-one/TracOmega.old')
            archive.write(second, 'robot-two/TracOmega.old')
        alpha = extract_trace_archive(path, Event())
        try:
            result = analyze_rangements([dict(self.sources[0], filepath=alpha)])
            self.assertEqual(result['counts'], expected['counts'])
            names = {proof['file'] for sample in result['examples']['stored'] for proof in sample['proof']}
            self.assertEqual(names, {'robot-one/TracOmega.old', 'robot-two/TracOmega.old'})
        finally:
            discard_archive(alpha)

    def test_modes_et_attribution_par_passage(self):
        alone = analyze_rangements(self.sources)
        self.assertEqual((alone['picks'], alone['covered'], alone['authorization_count']), (5, 0, 1))
        self.assertEqual(alone['authorization_examples'][0]['alpha_line'], 106)
        self.assertEqual(alone['thresholds']['alpha']['limits'], [3, 3, 5])
        self.assertEqual(alone['thresholds']['alpha']['outside_valid'], 1)
        first, second = omega_files(self.attachments)
        sibling = self.root / first.name
        sibling.write_bytes(first.read_bytes())
        (self.root / 'TracOmegaPerm.txt').write_text('cess4321 formLOAD\n', encoding='latin-1')
        self.assertEqual(catalog_folder(self.root)['files'], 1)
        partial = analyze_rangements(self.sources)
        self.assertEqual(partial['counts'], {'stored': 1, 'returned': 1, 'omega_return': 0, 'ejected': 0,
                                            'unknown': 1, 'unmatched': 2})
        full = analyze_rangements(self.sources, [first, second])
        self.assertEqual(full['counts'], {'stored': 2, 'returned': 1, 'omega_return': 1, 'ejected': 0,
                                         'unknown': 1, 'unmatched': 0})
        self.assertEqual(full['stored_remeasured_without_plateau'], 1)
        self.assertEqual(full['stored_plateau'], 1)
        self.assertEqual(full['thresholds']['omega']['limits'], [2, 2, 3])
        recent, previous = full['examples']['stored']
        self.assertEqual((recent['id_alpha'], recent['line']), (104, 113))
        self.assertEqual(previous['id_alpha'], 100)
        self.assertEqual(full['examples']['returned'][0]['destination'], '99')
        self.assertEqual(full['repasses']['unknown_returns'], 1)
        self.assertEqual(full['examples']['omega_return'][0]['destination'], 'Zone de retour robot')
        self.assertIn('EMPTY-NW', '\n'.join(row['text'] for row in full['examples']['returned'][0]['proof']))
        self.assertEqual(full['examples']['unknown'][0]['id_alpha'], 102)
        self.assertEqual(full['examples']['unknown'][0]['last_step'], 'Dépôt refusé par le gripper.')
        modified = analyze_rangements([dict(self.sources[0], source_stat=(0, 0))], [first, second])
        self.assertEqual(modified['covered'], 0)
        self.assertIn('Source Alpha modifiée depuis le chargement', modified['issues'][0])

    def test_groupement_et_sortie_client(self):
        cases = [
            (3, 100, 1, []),
            (63, 101, 2, []),
            (123, 102, 3, ["demande au gripper de vider tous ces produits (par 'EMPTY') sortie 03 ...",
                           'GRIPPER EMPTY-NW 1x boîte(s)', "r rep ='OK'", '--> 80 mm de boite(s) vue(s)',
                           'Eject Ok, .QaSortirOmega=0 .QsortieOmega=1']),
        ]
        path = omega_log(self.attachments / 'groupement.old', cases)
        lines = path.read_text(encoding='latin-1').splitlines()
        get = next(index for index, line in enumerate(lines) if '15:27:05' in line)
        lines.insert(get + 1, lines[get].split(' GRIPPER', 1)[0] + ' --> avant op. PacksOnGripper: [1-FICTIF(100x20x80 3g y=80)]')
        pickup = next(index for index, line in enumerate(lines) if '@T2@' in line)
        lines[pickup+1:pickup+1] = [f' 26|15:27:{second:02d}.0 {line}' for second, line in enumerate([
            'GRIPPER PUTE 2x boîte(s): Code:FICTIF l:100 h:20 L:80mm 3g dL:20 dW:50 face:2 A12',
            '--> avant op. PacksOnGripper: [1-FICTIF(100x20x80 3g y=80)] [2-FICTIF(100x20x80 3g y=160)]',
            "r rep ='OK'",
            'Dim. lues (lxhxL)(PUTE): 100x0x160',
        ], 8)]
        path.write_text('\n'.join(lines)+'\n', encoding='latin-1')
        outcomes = analyze_rangements(self.sources, [path])
        self.assertEqual(outcomes['counts']['stored'], 2)
        self.assertEqual([row['id_alpha'] for row in outcomes['examples']['stored']], [101, 100])
        self.assertEqual(outcomes['examples']['ejected'][0]['destination'], '03')
        path.write_text('\n'.join(lines).replace('100x0x160', '100x0x80')+'\n', encoding='latin-1')
        self.assertEqual(analyze_rangements(self.sources, [path])['counts']['stored'], 0)

    def test_rapport_et_pdf(self):
        import pypdfium2 as pdfium
        from playwright.sync_api import sync_playwright

        first, second = omega_files(self.attachments)
        good = {'version': 3, 'count': 4, 'total': 6}
        payloads = []
        for paths in ([], [first], [first, second]):
            outcomes = analyze_rangements(self.sources, paths, include_alpha_only=False)
            radar = build_health_radar({'version': 2}, [], camera={'good_boxes': good})
            payload = build_report_payload([], source_name='Essai fictif')
            payload.update(good_boxes=good, health_radar=radar,
                           robot_pick_breakdown={'version': 1, 'confirmed': {'creation_refused': 1},
                                                 'unconfirmed': {'creation_refused': 1}},
                           robot_outcomes=_prepare_robot_outcomes(outcomes, None, None, radar, good),
                           confirmed_storage=_confirmed_storage_metric(outcomes, good))
            payloads.append(payload)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel='msedge', headless=True)
            page = browser.new_page()
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            for index, (payload, ratio) in enumerate(zip(payloads, ('4 / 6', '1 / 6', '2 / 6'))):
                folder = self.root / str(index)
                with patch('Models.diagnostic_report.build_report_payload', return_value=payload):
                    report = write_diagnostic_report([], folder)
                offline = folder / 'secours.html'
                offline.write_text(build_diagnostic_report_html([], payload=payload), encoding='utf-8')
                for path, width in ((report, 1440), (offline, 390)):
                    page.set_viewport_size({'width': width, 'height': 900})
                    page.goto(path.as_uri())
                    good_counter = page.locator('.good-box-counter')
                    if index:
                        self.assertEqual(good_counter.locator('.unknown-caption').inner_text(), 'Rangé')
                        self.assertIn(ratio, good_counter.inner_text())
                        good_counter.click()
                    else:
                        self.assertIn(ratio, good_counter.inner_text())
                        good_counter.click()
                    self.assertTrue(page.evaluate('document.documentElement.scrollWidth<=innerWidth'))
                    bilan = page.locator('#bilan-prises-robot')
                    self.assertTrue(page.url.endswith('#bilan-prises-robot'))
                    self.assertTrue(bilan.evaluate('(node) => node === document.activeElement'))
                    if index:
                        self.assertEqual(bilan.locator('.omega-partial').count(), int(index == 1))
                        self.assertEqual(bilan.get_by_role('heading', level=2).inner_text(), 'Suivi Oméga')
                        self.assertEqual(bilan.locator('[data-pick-section=stored]').count(), 1)
                        self.assertIn('Étagère G17', bilan.locator('.omega-table').inner_text())
                        self.assertEqual(bilan.locator('.pick-distribution-strip > span').count(), 4)
                        self.assertEqual(bilan.locator('.robot-panels').count(), 0)
                        self.assertEqual(page.locator('[data-health-axis=good_picks]').count(), 0)
                        chart = page.locator('.pick-chart')
                        self.assertEqual(chart.locator('[data-pick-open]').inner_text(), 'Prise par Oméga')
                        self.assertEqual(chart.locator('.pick-chart-total').text_content(), '5')
                        self.assertEqual(chart.locator('button[data-pick-slice]').evaluate_all(
                            '(buttons) => buttons.map(button => button.dataset.pickSlice)'),
                            ['stored', 'returned', 'unknown', 'unmatched'] if index == 1 else
                            ['stored', 'returned', 'omega_return', 'unknown'])
                        bilan.locator('[data-pick-bilan-close]').click()
                        self.assertFalse(bilan.is_visible())
                        chart.locator('[data-pick-open]').click()
                        bilan.locator('[data-pick-section=returned]').click()
                        self.assertIn('sortie 99', bilan.locator('.pick-distribution-detail').inner_text())
                        self.assertIn('sans remesure ni retournement observé', bilan.locator('.pick-distribution-detail').inner_text())
                        family = bilan.locator('.omega-list')
                        self.assertIn('Pas de suite retrouvée', family.inner_text())
                        family.locator('.omega-case > summary').click(position={'x': 20, 'y': 12})
                        family.locator('.omega-proof-columns').wait_for()
                        self.assertIn('@T2@OMEGA:T5-DEL-PACK@Ok@101', family.inner_text())
                        self.assertTrue(page.evaluate('document.documentElement.scrollWidth<=innerWidth'))
                        chart.locator('button[data-pick-slice=unknown]').press('Enter')
                        self.assertEqual(bilan.locator('[data-pick-section]').count(), 4)
                        self.assertEqual(bilan.locator('[data-pick-section][aria-pressed=true]').get_attribute('data-pick-section'), 'unknown')
                        self.assertIn('échec PUTE', bilan.locator('.pick-distribution-detail').inner_text())
                        bilan.locator('.omega-case > summary').first.click(position={'x': 20, 'y': 12})
                        bilan.locator('.omega-proof-columns').wait_for()
                        self.assertIn('@T3@OMEGA:T5-DEL-PACK@Ok@102',
                                      bilan.locator('.omega-proof-columns').inner_text())
                        self.assertTrue(bilan.locator('.omega-proof-columns [data-source-navigate]').is_disabled())
                    else:
                        page.locator('[data-health-axis=good_picks]').first.press('Enter')
                        self.assertTrue(bilan.evaluate('(node) => node === document.activeElement'))
                        self.assertEqual(good_counter.locator('.unknown-caption').inner_text(), 'Bonnes prises')
                        self.assertEqual(bilan.locator('.robot-panel-confirmed header > strong').inner_text(), '1')
                        self.assertEqual(bilan.locator('.robot-panel-unconfirmed header > strong').inner_text(), '1')
                    self.assertNotIn('Ce que les traces indiquent', bilan.inner_text())
                    self.assertTrue(page.evaluate('document.documentElement.scrollWidth<=innerWidth'))
                with page.expect_download() as download:
                    page.locator('[data-pdf]').click()
                pdf = download.value.path()
                with pdfium.PdfDocument(pdf) as document:
                    text = '\n'.join(p.get_textpage().get_text_range() for p in document)
                self.assertIn(ratio if not index else 'Prise par Oméga', text)
                if index:
                    self.assertIn('Étagères du robot', text)
                    self.assertIn('Échec PUTE', text)
                self.assertNotIn('Tolérances observées', text)
                self.assertEqual('Oméga couvre' in text, index == 1)
                if index == 2:
                    bridge = ReportBridge()
                    try:
                        page.goto(bridge.register(report))
                        page.wait_for_selector('[data-connected=true]')
                        page.locator('button[data-pick-slice=unknown]').click()
                        page.locator('.omega-replay').first.click()
                        self.assertEqual(page.locator('.omega-case[open]').count(), 0)
                        target, complete, response = bridge.commands.get(timeout=5)
                        response.update(ok=True)
                        complete.set()
                        self.assertEqual((target['line'], target['rewind_seconds']), (111, 2))
                        page.locator('.omega-case > summary').first.click(position={'x': 20, 'y': 12})
                        last = page.locator('.omega-proof-columns [data-source-navigate]')
                        self.assertTrue(last.is_enabled())
                        last.click()
                        target, complete, response = bridge.commands.get(timeout=5)
                        response.update(ok=True)
                        complete.set()
                        self.assertEqual(target['line'], 111)
                    finally:
                        bridge.close()
            qualified = {'version': 3, 'count': 3, 'total': 6, 'available': True, 'ready': 4,
                         'ready_evacuated': 1, 'reasons': {'t5_validated': 3, 'ready_without_pick': 1,
                                                           'withdrawal_unseen': 2}}
            matched = payloads[-1]['robot_outcomes']
            for outcomes, confirmed in ((None, None), (matched, payloads[-1]['confirmed_storage']),
                                        (dict(matched, covered=0), None)):
                radar = build_health_radar({'version': 2}, [], camera={'good_boxes': good})
                prepared = _prepare_robot_outcomes(outcomes, None, None, radar, good)
                payload = dict(payloads[-1], alpha_qualified_picks=qualified, health_radar=radar, robot_outcomes=prepared,
                               confirmed_storage=confirmed)
                if outcomes is not None:
                    payload.update(unknown={'count': 24, 'total': 310}, before_robot_pick={
                        'available': True, 'count': 1, 'reasons': {'uncertain': 1},
                        'details': {'uncertain': {'cycle_end_unseen': {'count': 1, 'occurrences': []}}}})
                    payload['camera'] = {'available': True, 'chart': []}
                page.goto('about:blank')
                page.set_content(build_diagnostic_report_html([], payload=payload))
                counter = page.locator('a.good-box-counter')
                if outcomes is None:
                    self.assertEqual(counter.locator('.unknown-caption').inner_text(), 'Prises qualifiées')
                    self.assertIn('3 / 6', counter.inner_text())
                    counter.click()
                else:
                    self.assertEqual(counter.locator('.unknown-caption').inner_text(), 'Rangé')
                    camera_counter = page.locator('.camera-panel > summary .camera-unknown-counter')
                    self.assertEqual(camera_counter.locator('.unknown-caption').inner_text(), 'UNKNOWN')
                    self.assertEqual(camera_counter.locator('strong').inner_text(), '24 / 310')
                    self.assertEqual(camera_counter.locator('.unknown-percent').inner_text(), '7,7 %')
                    viewport = page.viewport_size
                    for width in (1440, 390, 320):
                        with self.subTest(width=width):
                            page.set_viewport_size(dict(viewport, width=width))
                            self.assertGreaterEqual(camera_counter.evaluate(
                                '(node) => parseFloat(getComputedStyle(node).fontSize)'), 15)
                            self.assertTrue(camera_counter.evaluate('''node => {
                                const summary = node.parentElement.getBoundingClientRect();
                                const bounds = node.getBoundingClientRect();
                                return bounds.top > summary.top && bounds.right <= summary.right
                                    && node.scrollWidth <= node.clientWidth;
                            }'''))
                    page.set_viewport_size(viewport)
                    if outcomes['covered']:
                        page.locator('button[data-pick-slice=stored]').click()
                bilan = page.locator('#bilan-prises-robot')
                if outcomes is None or outcomes['covered']:
                    self.assertTrue(bilan.evaluate('(node) => node === document.activeElement'))
                heading = 'Suivi Oméga' if outcomes is not None else 'Fiabilité par passage'
                self.assertEqual(bilan.get_by_role('heading', level=2).inner_text(), heading)
                self.assertEqual(page.locator('.alpha-exceptions').count(), int(outcomes is None))
                self.assertEqual(page.locator('.omega-tracking').count(), int(outcomes is not None))
                if outcomes is None:
                    self.assertEqual(page.locator('.alpha-readiness summary b').inner_text(), '3')
                elif outcomes['covered']:
                    self.assertEqual(page.locator('.counter-grid .unknown-caption').all_text_contents(),
                                     ['Rangé', 'Rejet'])
                    no_pick = page.locator('a.no-pick-counter')
                    self.assertEqual(no_pick.locator('.unknown-values').inner_text(), '1 / 310')
                    no_pick.click()
                    self.assertTrue(page.locator('#bilan-sans-prise[open]').is_visible())
                    self.assertEqual(page.locator('[data-health-axis=good_picks]').count(), 0)
                    page.locator('.health-label[data-health-axis=rejections]').press('Enter')
                    self.assertIn('Rejets · 0,3 %', page.locator('.health-detail').inner_text())
                    page.locator('[data-health-rejection]').click()
                    self.assertTrue(page.locator('#bilan-sans-prise[open]').is_visible())
                    page.locator('button[data-pick-slice=returned]').click()
                    self.assertTrue(page.locator('[data-omega-value=unlinked]').is_visible())
                else:
                    self.assertTrue(bilan.get_by_text('Aucune prise rapprochée dans les traces Oméga.').is_visible())
                    self.assertEqual(page.locator('.health-label[data-health-axis=good_picks]').count(), 0)
                self.assertTrue(page.evaluate('document.documentElement.scrollWidth<=innerWidth'))
                with page.expect_download() as download:
                    page.locator('[data-pdf]').click()
                with pdfium.PdfDocument(download.value.path()) as document:
                    text = '\n'.join(p.get_textpage().get_text_range() for p in document)
                self.assertEqual('Prises directes 3' in text, outcomes is None)
                self.assertEqual(('Prise par Oméga' in text or 'Suivi Oméga' in text), outcomes is not None)
                self.assertEqual('Prises qualifiées' in text, outcomes is None)
            self.assertFalse(errors, errors)
            browser.close()


if __name__ == '__main__':
    unittest.main(verbosity=2)
