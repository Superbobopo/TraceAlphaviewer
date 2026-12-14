"""Controle les boites evacuees, les confirmations robot et leurs preuves."""
from datetime import datetime
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'TraceAlphaViewer'))
from Models.identification_analysis import IdentificationCycle
from Models.robot_drain import analyze_robot_boxes, drain_box_text, good_box_count, robot_pick_summary
from Models.state import MachineState
from Models.diagnostic import build_diagnostics
from Models.diagnostic_report import build_report_payload

REQUEST = 'OMEGA:T5-DemVidageComplet'
START = 'T5v: Une demande de vidage complet de T5 est demandee ...'
CLEAR = 'Suppression de toutes les boites/goul. en attente sur le tampon: X99 ...'
VALID = '-ajoute cette boite (id:1 CIP) à la liste des boites valides'
END = 'envoi en UDP la liste des boites valides sur T5.  0 boite(s)'
ORIGIN = datetime(2026, 10, 21, 20, 8, 44)


def removed(identity, barcode='CIP-COMMUN'):
    return f'- supp. de T5 la boite Id:{identity} ref:{barcode} lot:FICTIF'


def frames_for(texts):
    return [MachineState(line_num=i + 1, timestamp=i / 10, timestamp_str=f'20:08:{44+i//10:02d}',
                         raw_lines=[(i + 1, text)]) for i, text in enumerate(texts)]


def fixture():
    return frames_for(['OMEGA:T5-DEL-PACK@Ok@1', '-suppression de la boite ID:1',
                       'OMEGA:T5-DEL-PACK@Ok@1', REQUEST, START, CLEAR,
                       removed(32340), removed(32341), removed(32342), END,
                       START, CLEAR, removed(99), END,
                       'photoCamT4 FinTrsfT3-T4-ERREUR',
                       "Création de la boite 'CIP' FICTIF x=942 (60x30x100) IdA:1",
                       'OMEGA:T5-DEL-PACK@Ok@1', REQUEST, START, CLEAR, removed(100)])


class BoxCountsTests(unittest.TestCase):
    def test_good_boxes_require_camera_measure_validation_and_pick_in_the_same_creation(self):
        create = "Création de la boite 'CIP' FICTIF x=942 (60x30x100) IdA:1"
        pick = 'OMEGA:T5-DEL-PACK@Ok@1'
        restart = 'version logiciel VBalpha: TEST'
        first = IdentificationCycle(1, id_alpha=1, id_b=4, creation=(2, 'CIP', 0, '', 'FICTIF'))
        second = IdentificationCycle(8, id_alpha=1, id_b=5, creation=(9, 'CIP', 0, '', 'FICTIF'))
        def sample(identity, measured, id_b, **updates):
            return dict({'id_alpha': 1, 'id_b': id_b, 'display_line': measured,
                         'current_reference': 'CIP', 'barcode': 'CIP', 'camera_identity_source': 'CB2',
                         'sources': dict(identity=identity, bdd=identity, length=measured,
                                         width=measured, height=measured),
                         'deltas': [3, -3, 0], 'code': 'OK', 'invalid': False,
                         'rejected_dimensions': False}, **updates)
        valid = sample(1, 3, 4)
        later = sample(8, 10, 5)
        records = ['1', 'Y', 'CIP', 'FICTIF', '60', '30', '100', '0', 'LOT', '', '', '', '', '12']
        listed = 'ALPHA:T5-LIST-PACK@T5-State=FREE@' + '<Dc2>' + '<Dc2>'.join(records)
        rows = [(i, text, None) for i, text in enumerate(
            ['lecture', create, 'mesures', VALID, pick, pick, restart, 'lecture', create, 'mesures', listed, pick], 1)]
        self.assertEqual(good_box_count([first, second], [valid, later], rows), 2)
        self.assertEqual(good_box_count([second], [later], rows[:-2] + [(11, listed.replace('<Dc2>', chr(182)), None), rows[-1]]), 1)
        self.assertEqual(good_box_count([first], [valid], rows[:3]), 0)
        self.assertEqual(good_box_count([first], [valid], rows[3:]), 0)
        for cut in (CLEAR, removed(1), restart):
            self.assertEqual(good_box_count([first], [valid], rows[:4] + [(5, cut, None), (6, pick, None)]), 0)
        for bad in ('', VALID.replace('CIP', 'AUTRE'), VALID.replace('id:1', 'id:2'),
                    listed.replace('<Dc2>CIP', '<Dc2>AUTRE')):
            self.assertEqual(good_box_count([first], [valid], rows[:3] + [(4, bad, None), rows[4]]), 0)
        self.assertEqual(good_box_count([second], [later], rows[:10] + [rows[-1]]), 0)
        changed = 'Change réf dernière boite transférer (IdBdD:1 IdT5:1) CIP -> ALPHA-INC-2[Dinh]'
        self.assertEqual(good_box_count([first], [valid], rows[:4] + [(5, changed, None), (6, pick, None)]), 0)
        self.assertEqual(good_box_count([first], [dict(valid, deltas=[4, 0, 0])], rows[:5]), 1)
        too_late = dict(valid, sources=dict(valid['sources'], width=5))
        self.assertEqual(good_box_count([first], [too_late], rows), 0)
        for changes in ({'camera_identity_source': ''}, {'invalid': True}, {'rejected_dimensions': True}):
            self.assertEqual(good_box_count([first], [dict(valid, **changes)], rows), 0)
        no_creation = IdentificationCycle(13)
        refusal = IdentificationCycle(14, refusals=[{'reason': 'non_alphatisable'}])
        count, detail = robot_pick_summary([first, second, no_creation, refusal],
                                           [too_late, later], rows[:10] + [rows[-1]], [])
        self.assertEqual(count, 0)
        self.assertEqual(detail['confirmed'], {'pick_before_measure': 1, 't5_validation_missing': 1})
        self.assertEqual(detail['unconfirmed'], {'creation_not_observed': 1, 'non_alphatisable': 1})
        rows = rows[:3] + [(4, CLEAR, None), (5, removed(1), None), (6, pick, None)]
        count, detail = robot_pick_summary([first], [], rows, [(1, 4, 3, 3, 'incomplete', 'CIP')])
        self.assertEqual((count, detail['unconfirmed']), (0, {'removed': 1}))
        count, detail = robot_pick_summary([first], [], rows[:3] + [(4, restart, None)],
                                           [(1, 4, 3, 5, 'incomplete', 'CIP')])
        self.assertEqual((count, detail['unconfirmed']), (0, {'undetermined': 1}))

    def test_robot_breakdown_adds_segments_and_requires_complete_coverage(self):
        from Models.diagnostic import _camera_stats
        from Models.group_analysis import _merge_camera

        left, right = _camera_stats([]), _camera_stats([])
        left['good_boxes'] = {'version': 3, 'count': 2, 'total': 3}
        right['good_boxes'] = {'version': 3, 'count': 4, 'total': 9}
        left['robot_pick_breakdown'] = {'version': 1, 'confirmed': {}, 'unconfirmed': {'removed': 1},
                                       'turntable_corrected': 2}
        right['robot_pick_breakdown'] = {'version': 1, 'confirmed': {'unknown_product': 2},
                                        'unconfirmed': {'removed': 3}, 'turntable_corrected': 3}
        _merge_camera(left, right)
        self.assertEqual(left['good_boxes'], {'version': 3, 'count': 6, 'total': 12})
        self.assertEqual(left['robot_pick_breakdown'], {'version': 1, 'confirmed': {'unknown_product': 2},
                                                        'unconfirmed': {'removed': 4}, 'turntable_corrected': 5})
        _merge_camera(left, _camera_stats([]))
        self.assertIsNone(left['robot_pick_breakdown'])

    def test_validation_can_use_complete_measurement_without_reference_dimensions(self):
        from Tools.validate_measurement_report import samples
        frame, = samples(1, 0)
        frame.line_num = 5
        frame.raw_lines = [(1, 'idCB2: --> Réf:DEMO-0 (Nboite=1)'),
                           (2, 'transfert T3->T4 terminé idB=1'),
                           (3, "BdD: Création de la boite 'DEMO-0' FICTIF x=942 IdA:100"),
                           (5, 'Mesures fictives'),
                           (6, '-ajoute cette boite (id:100 DEMO-0) à la liste des boites valides')]
        box = frame.boxes_on_T5[0]
        box.id_b = 1
        box.bdd_width_mm = box.bdd_height_mm = box.bdd_length_mm = 0
        box.measured_t4_line = box.measured_t5_line = box.measured_height_line = 5
        pick = MachineState(line_num=7, raw_lines=[(7, 'OMEGA:T5-DEL-PACK@Ok@100')])
        payload = build_report_payload([], [frame, pick])
        self.assertEqual(payload['good_boxes'], {'version': 3, 'count': 1, 'total': 1})
        self.assertEqual(payload['measurements']['excluded']['reference_absent'], 1)
        box.measured_t5_height_mm = 0
        self.assertEqual(build_report_payload([], [frame, pick])['good_boxes']['count'], 0)

    def test_t5_codes_are_classified_in_their_own_robot_cycle(self):
        cycles, texts = [], []

        def add(identity, reference, suffix=None, *, picked=False, readers=(), finish=None):
            first = len(texts) + 1
            name = '-unknow' if readers or not reference else 'FICTIF'
            texts.append(f"Création de la boite '{reference}' {name} x=10 IdA:{identity}")
            cycles.append(IdentificationCycle(first, id_b=first, id_alpha=identity,
                unknown_readers=set(readers), creation=(first, reference, 0, '', name)))
            if suffix is not None:
                texts.append(f'Change réf dernière boite transférer (IdBdD:{identity} IdT5:{identity}) '
                             f'{reference} -> ALPHA-INC-012{suffix}')
            if picked:
                texts.append(f'OMEGA:T5-DEL-PACK@Ok@{identity}')
            if finish:
                texts.append(finish)

        add(1, 'CIP', '[LgMin]', picked=True)
        add(2, 'CIP', '[Dinh]', finish=removed(2))
        add(3, 'CIP', '[Lz]', picked=True)
        add(4, '', '[MqL]')
        add(5, 'ALPHA-INC-001', '[MqL]', picked=True, readers=('CB1', 'CB2'))
        add(6, 'CIP', '')
        add(7, 'CIP', '[lgmin]', picked=True)
        add(1, 'AUTRE', finish="marque boite T5 'A DETRUIRE' (ALPHA-INC-012[LgMin] id=1)")
        add(8, 'ALPHA-INC-001', readers=('CB2',),
            finish='Change réf dernière boite transférer (IdBdD:8 IdT5:8) ALPHA-INC-001 -> ALPHA-RTF-3[RP]')
        texts.append('version logiciel VBalpha: TEST')
        texts.append('Change réf dernière boite transférer (IdBdD:4 IdT5:4) -> ALPHA-INC-013[Lz]')
        evidence = {}
        count, breakdown = robot_pick_summary(cycles, [], [
            (i, raw, None) for i, raw in enumerate(texts, 1)
        ], [], evidence)
        self.assertEqual(count, 0)
        self.assertEqual(breakdown, {
            'version': 1, 'confirmed': {'t5_short_length': 2, 'laser_check': 1, 'unknown_cb1_cb2': 1},
            'unconfirmed': {'t5_inconsistent_dimensions': 1, 't5_missing_lot': 1,
                            'unknown_after_creation': 1, 'undetermined': 1, 'unknown_cb2': 1}})
        short = evidence['confirmed']['t5_short_length']
        self.assertEqual([example['id_alpha'] for example in short], [7, 1])
        self.assertEqual(short[1]['original_cip'], 'CIP')
        self.assertEqual(short[1]['line'], 2)
        camera = evidence['confirmed']['unknown_cb1_cb2'][0]
        self.assertEqual((camera['line'], camera['t5_line'], camera['final_reference']),
                         (cycles[4].first_line, cycles[4].first_line + 1, 'ALPHA-INC-012[MqL]'))
        lot = evidence['unconfirmed']['t5_missing_lot'][0]
        self.assertEqual((lot['original_cip'], lot['line']), ('', cycles[3].first_line + 1))
        repeat = evidence['unconfirmed']['unknown_cb2'][0]
        self.assertEqual(repeat['final_reference'], 'ALPHA-RTF-3[RP]')
        self.assertGreater(repeat['t5_line'], repeat['line'])

    def test_robot_uses_firmware_reason_independently_of_orientation(self):
        cycles, finals, rows = [], [], []
        permutations = [
            ([100, 30, 60], 'orientation', True),
            ([30, 60, 100], 'orientation', True),
            ([60, 100, 30], 'orientation', True),
            ([80, 30, 80], 'orientation_uncertain', True),
            ([30, 60, 100], 'orientation', False),
        ]
        for identity, (measured, state, rejected) in enumerate(permutations, 1):
            first = len(rows) + 1
            reference = f'ALPHA-INC-{identity}[Dinh]' if rejected else 'CIP'
            cycles.append(IdentificationCycle(first, id_alpha=identity, id_b=identity,
                creation=(first + 1, 'CIP', 0, '', 'FICTIF')))
            rows.extend((first + i, raw, None) for i, raw in enumerate([
                'Lecture', f"Création de la boite 'CIP' FICTIF x=10 IdA:{identity}",
                f'Change réf dernière boite transférer (IdBdD:{identity} IdT5:{identity}) CIP -> {reference}',
                'Mesures', f'OMEGA:T5-DEL-PACK@Ok@{identity}']))
            finals.append(dict(cycle=f'F{identity}', id_alpha=identity, id_b=identity,
                display_line=first + 3, display_frame_index=first + 2, barcode='CIP',
                current_reference=reference, camera_identity_source='CB2',
                sources=dict(identity=first, bdd=first, length=first+2, width=first+3, height=first+3),
                expected=[60, 30, 100], measured=measured, code='ORIENTATION',
                deltas=[value - target for value, target in zip(measured, [60, 30, 100])],
                orientation_state=state, invalid=False, rejected_dimensions=rejected))
        evidence = {}
        count, breakdown = robot_pick_summary(cycles, finals, rows, [], evidence)
        self.assertEqual(count, 0)
        self.assertEqual(breakdown['confirmed'], {'t5_inconsistent_dimensions': 4, 't5_validation_missing': 1})
        self.assertEqual([row['id_alpha'] for row in evidence['confirmed']['t5_inconsistent_dimensions']],
                         [4, 3, 2, 1])

    def test_turntable_only_recovers_the_measured_box_in_the_current_pick(self):
        cycle = IdentificationCycle(1, id_alpha=1, id_b=4, creation=(2, 'CIP', 0, '', 'FICTIF'))
        sample = {'id_alpha': 1, 'id_b': 4, 'display_line': 3, 'current_reference': 'CIP',
                  'barcode': 'CIP', 'camera_identity_source': 'CB2',
                  'sources': dict(identity=1, bdd=1, length=3, width=3, height=3),
                  'expected': [60, 30, 100], 'measured': [101, 31, 59], 'deltas': [41, 1, -41],
                  'code': 'ORIENTATION', 'orientation_state': 'orientation', 'invalid': False,
                  'rejected_dimensions': False}
        prefix = [(0, 'lecture'), (1, "Création de la boite 'CIP' FICTIF IdA:1"),
                  (2, 'mesures'), (2.5, VALID), (3, 'OMEGA:T5-DEL-PACK@Ok@1')]
        request = (18, 'OMEGA:MOT-AUX@R@12@1@20@800@@10@10@@Y')
        ack = (18.1, 'ALPHA:MOT-AUX@Ok')
        motor = (18.5, 'SendCde: envoi cde machine(1): MR,12,1,20,800    --> Ok')
        storage = (33, 'OMEGA:ALLOW-TRANSM-PACK@Ok@1')

        def analyze(tail, **changes):
            evidence = {}
            rows = [(i, raw, MachineState(timestamp=second, timestamp_str=f'09:00:{int(second)%60:02}'))
                    for i, (second, raw) in enumerate(prefix + tail, 1)]
            return (*robot_pick_summary([cycle], [dict(sample, **changes)], rows, [], evidence), evidence)

        for tail in ([request, ack, motor], [request, ack, motor, storage]):
            count, detail, evidence = analyze(tail)
            self.assertEqual((count, detail['turntable_corrected']), (1, 1))
            proof = evidence['good']['turntable_corrected'][0]
            self.assertEqual((proof['line'], proof['id_alpha']), (5, 1))
            self.assertEqual(proof['turntable_sources']['validation T5'], 4)
            self.assertEqual(proof['turntable_sources']['moteur du plateau'], 8)
            self.assertEqual('autorisation de rangement' in proof['turntable_sources'], storage in tail)

        for tail, reason in (
                ([], 'turntable_missing'),
                ([storage], 'turntable_missing'),
                ([(36, request[1]), ack, motor], 'turntable_missing'),
                ([(17, 'version logiciel VBalpha: TEST'), request, ack, motor], 'turntable_missing'),
                ([(17, 'OMEGA:T5-DEL-PACK@Ok@2'), request, ack, motor], 'turntable_missing'),
                ([(17, 'OMEGA:T5-State=REQUEST-USE'), request, ack, motor], 'turntable_missing'),
                ([request, motor], 'turntable_unconfirmed'),
                ([request, ack], 'turntable_unconfirmed'),
                ([request, ack, motor, (33, 'OMEGA:ALLOW-TRANSM-PACK@Ok@2')], 'turntable_unconfirmed'),
                ([request, (18.1, 'ALPHA:MOT-AUX@Nok'), motor], 'turntable_refused'),
                ([request, ack, (18.5, motor[1].replace('Ok', 'Erreur'))], 'turntable_refused'),
                ([request, ack, motor, (33, 'OMEGA:ALLOW-TRANSM-PACK@Nok@1')], 'turntable_refused')):
            with self.subTest(tail=tail):
                count, detail, evidence = analyze(tail)
                self.assertEqual((count, detail['confirmed']), (0, {reason: 1}))
                proof = evidence['confirmed'][reason][0]
                self.assertEqual(proof['line'], 5)
                if tail == [storage]:
                    self.assertEqual(proof['turntable_sources']['autorisation de rangement'], 6)
        for changes in ({'invalid': True}, {'rejected_dimensions': True},
                        {'camera_identity_source': ''}, {'current_reference': 'AUTRE'}):
            self.assertEqual(analyze([request, ack, motor, storage], **changes)[0], 0)

    def test_month_rollover_keeps_same_drain(self):
        origin = datetime(2026, 10, 31, 23, 59, 59)
        frames = frames_for([REQUEST, START, CLEAR, removed(1), END])
        frames[-2].timestamp = -31 * 86400 + 1
        frames[-1].timestamp = -31 * 86400 + 2
        counts = analyze_robot_boxes([(n, t, f) for f in frames for n, t in f.raw_lines], origin)
        self.assertEqual(counts['rejected_boxes_count'], 1)
        self.assertEqual(counts['box_daily']['2026-11-01']['rejected_boxes_count'], 1)

    def test_browser_viewer_pdf_and_registered_proofs(self):
        import customtkinter as ctk
        import pypdfium2 as pdfium
        from playwright.sync_api import sync_playwright
        from Models.diagnostic_report import write_diagnostic_report
        from Models.report_bridge import ReportBridge
        from Widgets.diagnostic_panel import DiagnosticPanel
        texts = [REQUEST] * 8 + [text for frame in fixture() for _, text in frame.raw_lines]
        frames = frames_for(texts)
        incidents = build_diagnostics(frames, [], trace_origin=ORIGIN)
        robot = next(row for row in incidents if row.code == 'DemVidageComplet')
        self.assertEqual((robot.count, robot.severity), (10, 'error'))
        root = ctk.CTk()
        root.withdraw()
        try:
            panel = DiagnosticPanel(root, incidents, frames, on_measurement_click=lambda line: None)
            self.assertIn('3 boîte(s)', panel._details.get('1.0', 'end'))
            panel._show_details(robot)
            self.assertIn('32342', panel._details.get('1.0', 'end'))
            self.assertTrue(panel._details.tag_ranges('robot-pick-line-9'))
            panel.destroy()
        finally:
            root.destroy()
        with tempfile.TemporaryDirectory(dir=ROOT / 'build') as directory:
            report = write_diagnostic_report(incidents, Path(directory), frames, source_name='BOITES FICTIVES')
            bridge = ReportBridge()
            try:
                url = bridge.register(report)
                registered = next(iter(bridge.reports.values()))['examples']
                self.assertTrue(any(key.startswith('robot-pick:') for key in registered))
                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch(channel='msedge', headless=True)
                    page = browser.new_page(viewport={'width': 1440, 'height': 1000})
                    errors = []
                    page.on('pageerror', lambda error: errors.append(str(error)))
                    page.goto(url)
                    page.locator('[data-diagnostic-select^="DemVidageComplet:"]').click()
                    group = page.locator('details[data-group^="DemVidageComplet:"]')
                    self.assertIn('10 demandes', group.locator(':scope > summary').inner_text())
                    group.locator('.robot-day > summary').first.click()
                    self.assertIn('3 boîte(s) évacuée(s)', group.inner_text())
                    self.assertIn('32342', group.inner_text())
                    self.assertGreater(group.locator('[data-source-navigate]').count(), 0)
                    with page.expect_download() as download:
                        page.locator('[data-pdf]').click()
                    pdf = Path(directory) / 'robot.pdf'
                    download.value.save_as(pdf)
                    document = pdfium.PdfDocument(pdf)
                    text = '\n'.join(p.get_textpage().get_text_range() for p in document)
                    self.assertNotIn('32342', text)
                    self.assertIn('Prises robot confirmées', text)
                    document.close()
                    self.assertFalse(errors)
                    browser.close()
            finally:
                bridge.close()

    def test_explicit_confirmations_three_boxes_manual_and_truncated(self):
        frames = fixture()
        rows = [(line, text, frame) for frame in frames for line, text in frame.raw_lines]
        counts = analyze_robot_boxes(rows, ORIGIN)
        self.assertEqual(counts['rejected_boxes_count'], 3)
        self.assertEqual(counts['robot_picked_boxes_count'], 2)
        self.assertEqual(counts['unattributed_removed_boxes_count'], 2)
        self.assertEqual(counts['unattributed_request_count'], 1)
        episode = next(row for row in counts['drain_episodes'] if row['attributed'])
        self.assertEqual([row['id_alpha'] for row in episode['boxes']], [32340, 32341, 32342])
        self.assertEqual(episode['request_lines'], [4])
        self.assertEqual(episode['box_count'], 3)

    def test_zero_boxes_repeated_requests_and_limits_unchanged(self):
        frames = frames_for([REQUEST] * 10 + [START, CLEAR, END])
        incident = next(row for row in build_diagnostics(frames, [], trace_origin=ORIGIN) if row.code == 'DemVidageComplet')
        self.assertEqual((incident.count, incident.severity), (10, 'error'))
        self.assertEqual(incident.metrics['rejected_boxes_count'], 0)
        self.assertEqual(incident.metrics['unattributed_request_count'], 0)
        self.assertEqual(len(incident.metrics['daily'][0]['examples']), 10)

    def test_stale_request_and_restart_do_not_attribute_later_block(self):
        for middle in ('version logiciel VBalpha: TEST', 'FinTrsfT3-T4-ERREUR'):
            frames = frames_for([REQUEST, middle, CLEAR, removed(1), END])
            if middle.startswith('Fin'):
                for frame in frames[1:]:
                    frame.timestamp += 121
            counts = analyze_robot_boxes([(n, t, f) for f in frames for n, t in f.raw_lines], ORIGIN)
            self.assertEqual(counts['rejected_boxes_count'], 0)
            self.assertEqual(counts['unattributed_request_count'], 1)

    def test_report_exports_complete_sources_and_legacy_is_not_zero(self):
        frames = fixture()
        incidents = build_diagnostics(frames, [], trace_origin=ORIGIN)
        payload = build_report_payload(incidents, frames)
        group = next(row for row in payload['groups'] if row['code'] == 'DemVidageComplet')
        self.assertIn('3 boîte(s)', group['box_summary'])
        self.assertEqual(group['examples'][0]['line'], 18)
        proof = next(proof for proof in group['examples'] if proof['line'] == 4)
        self.assertEqual(proof['box_ids'], [32340, 32341, 32342])
        self.assertTrue({4, 6, 7, 8, 9, 10}.issubset({row['line'] for row in proof['context']}))
        self.assertTrue(all(row['navigation_id'].startswith('source:') for row in proof['context']))
        self.assertEqual(len(group['pick_examples']), 2)
        self.assertTrue(all(row['context'] for row in group['pick_examples']))
        self.assertEqual(drain_box_text({}), 'Données indisponibles — régénérer le rapport')

    def test_group_boundaries_and_pick_only_segment(self):
        from Models.group_analysis import analyze_group
        from Models.frame_store import write_frame_store
        with tempfile.TemporaryDirectory(dir=ROOT / 'build') as directory:
            base = Path(directory)
            sources = []
            for i, texts in enumerate(([REQUEST, START, CLEAR, removed(1)],
                                       [CLEAR, removed(2), END, 'OMEGA:T5-DEL-PACK@Ok@3'])):
                frames = frames_for(texts)
                path = base / f'{i}.old'
                path.write_text('\n'.join(texts), encoding='latin-1')
                store = base / f'store-{i}'
                write_frame_store(frames, store)
                sources.append({'filepath': str(path), 'store': str(store), 'start': f'2026-10-{21+i}T20:08:44'})
            result = analyze_group(sources, base / 'group')
            metrics = next(row.metrics for row in result['diagnostics'] if row.code == 'DemVidageComplet')
            self.assertEqual(metrics['rejected_boxes_count'], 0)
            self.assertEqual(metrics['robot_picked_boxes_count'], 1)
            self.assertEqual(metrics['unattributed_removed_boxes_count'], 2)


if __name__ == '__main__':
    unittest.main()
