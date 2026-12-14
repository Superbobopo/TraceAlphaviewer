"""Verifie le rapport React, le secours hors ligne et le PDF sur donnees fictives."""
from pathlib import Path
import tempfile
import threading
import shutil
from copy import deepcopy
import unittest
from unittest.mock import patch
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'TraceAlphaViewer'))
from Tools.validate_measurement_report import samples, recurring_samples, product_samples, phased_samples, orientation_samples
from Models.diagnostic import build_diagnostics, DiagnosticIncident
from Models.diagnostic_report import write_diagnostic_report, build_diagnostic_report_html, build_report_payload
from Models.measurement_analysis import analyze_measurements
from Models.report_bridge import ReportBridge
from Models.health_radar import build_health_radar


class BrowserTests(unittest.TestCase):
    def test_technical_measurement_families_counts_links_and_pdf(self):
        from playwright.sync_api import sync_playwright
        import pypdfium2 as pdfium
        from Models.group_analysis import _measurement_union
        from Models.measurement_analysis import analyze_measurements

        references = (['ALPHA-INC-1'] * 11 + ['ALPHA-DIF-2', 'UNKNOWN',
                      'ALPHA-DET-195[HDim]', 'ALPHA-DET-192[Lz]',
                      'ALPHA-DET-ABB', 'ALPHA-DET-ZZ-2', ''])
        frames = samples(len(references))
        for frame, reference in zip(frames, references):
            frame.boxes_on_T5[0].barcode = reference
        payload = build_report_payload([], frames)
        families = payload['technical_exclusion_families']
        self.assertEqual({key: group['count'] for key, group in families.items()},
                         {'Inconnues': 13, 'ALPHA-DET-HDIM': 1, 'ALPHA-DET-LZ': 1,
                          'Autres codes techniques': 1, 'ALPHA-DET-ZZ': 1, 'Références absentes': 1})
        self.assertEqual(len(families['Inconnues']['examples']), 10)
        self.assertEqual(payload['measurements']['excluded']['unknown'], len(references))
        combined = _measurement_union([analyze_measurements(frames[:7]), analyze_measurements(frames[7:])])
        self.assertEqual(combined['technical_exclusion_families'], analyze_measurements(frames)['technical_exclusion_families'])
        with tempfile.TemporaryDirectory() as temporary, sync_playwright() as playwright:
            path = Path(temporary)
            report = write_diagnostic_report([], path, frames)
            legacy = path / 'ancien.html'
            legacy.write_text(build_diagnostic_report_html([], payload={
                key: value for key, value in payload.items() if key != 'technical_exclusion_families'
            }), encoding='utf8')
            bridge = ReportBridge()
            try:
                browser = playwright.chromium.launch(channel='msedge', headless=True)
                page = browser.new_page(viewport={'width': 390, 'height': 850})
                page.goto(bridge.register(report))
                page.locator('[data-open=measure-excluded] > summary').click()
                page.locator('[data-open=exclusion-unknown] > summary').click()
                family = page.locator('[data-open=technical-exclusion-ALPHA-DET-HDIM]')
                family.locator('summary').click()
                proof = family.locator('[data-source-navigate]').first
                received = []

                def take_command():
                    target, done, response = bridge.commands.get(timeout=5)
                    received.append(target)
                    response.update(ok=True, line=target['line'])
                    done.set()

                thread = threading.Thread(target=take_command)
                thread.start()
                proof.click()
                thread.join(6)
                self.assertEqual([(target['line'], target['source_line']) for target in received],
                                 [(families['ALPHA-DET-HDIM']['examples'][0]['line'], True)])
                self.assertTrue(page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                with page.expect_download() as downloaded:
                    page.locator('[data-pdf]').click()
                with pdfium.PdfDocument(downloaded.value.path()) as document:
                    text = '\n'.join(item.get_textpage().get_text_range() for item in document)
                    self.assertIn('ALPHA-DET-HDIM', text)
                    self.assertIn('ALPHA-DET-LZ', text)
                page.goto(legacy.as_uri())
                page.locator('[data-open=measure-excluded] > summary').click()
                old = page.locator('[data-open=exclusion-unknown]')
                old.locator('summary').click()
                self.assertEqual(old.locator('.report-reason').count(), 0)
                self.assertEqual(old.locator('.robot-occurrence').count(), 10)
                browser.close()
            finally:
                bridge.close()

    def test_legacy_alpha_identity_in_web_report_and_pdf(self):
        from playwright.sync_api import sync_playwright
        import pypdfium2 as pdfium

        payload = build_report_payload([])
        payload['source']['identity'] = dict(alpha_database='BASEALPHA1_TEST.MDB',
                                             pharmacy_database=None, alpha_number=None,
                                             pharmacy='Test')
        with tempfile.TemporaryDirectory() as temporary, sync_playwright() as playwright:
            path = Path(temporary) / 'rapport.html'
            path.write_text(build_diagnostic_report_html([], payload=payload), encoding='utf8')
            browser = playwright.chromium.launch(channel='msedge', headless=True)
            page = browser.new_page()
            page.goto(path.as_uri())
            self.assertEqual(page.locator('.pharmacy-name').inner_text(), 'Pharmacie Test')
            self.assertEqual(page.locator('.alpha-identity').inner_text(), 'BASEALPHA1_TEST.MDB')
            with page.expect_download() as downloaded:
                page.locator('[data-pdf]').click()
            with pdfium.PdfDocument(downloaded.value.path()) as document:
                self.assertIn('Pharmacie Test', document[0].get_textpage().get_text_range())
            browser.close()

    def test_diagnostics_by_machine_zone(self):
        from playwright.sync_api import sync_playwright

        payload = build_report_payload([])
        cases = [
            ('CUBESTOP_C4_BLOCKED', 'EA', 'T2/C4/T3'),
            ('-43', 'T3', 'T3/C4'),
            ('-88', 'T2', 'T2/C4'),
            ('-46', 'T3', 'Autre'),
            ('C5_SIGNAL_ANOMALY', 'T3', 'T3/C5'),
            ('-46', 'T4', 'Autre'),
        ]
        payload['groups'] = [
            dict(id=f'zone-{index}', code=code, belt=belt, field_zone_label=zone,
                 title=f'Diagnostic fictif {index}', severity='warning', metric='2 occurrences')
            for index, (code, belt, zone) in enumerate(cases)
        ]
        payload['priority'] = [payload['groups'][3]]
        with tempfile.TemporaryDirectory(dir=ROOT/'build') as folder, sync_playwright() as playwright:
            path = Path(folder)/'diagnostics.html'
            path.write_text(build_diagnostic_report_html([], payload=payload), encoding='utf8')
            browser = playwright.chromium.launch(channel='msedge', headless=True)
            page = browser.new_page(viewport={'width': 1440, 'height': 850})
            page.goto(path.as_uri())
            diagnostics = page.locator('.diagnostic-list')
            self.assertEqual(diagnostics.locator(':scope > h2').inner_text(), 'Tous les diagnostics')
            self.assertEqual(diagnostics.locator('input, select, .diagnostic-view-menu').count(), 0)
            zones = diagnostics.locator('.diagnostic-index-zone')
            self.assertEqual(zones.locator('h3').all_text_contents(), ['T2/C4/T3', 'T3/C5', 'Autre'])
            self.assertEqual(zones.first.locator('button').count(), 4)
            self.assertEqual(diagnostics.locator('.diagnostic-index button').count(), len(cases))
            self.assertEqual(diagnostics.locator('.diagnostic-pane > details[open]').get_attribute('data-group'), 'zone-0')

            for width in (1440, 390):
                page.set_viewport_size({'width': width, 'height': 850})
                different_zone = diagnostics.locator('[data-diagnostic-select=zone-4]')
                different_zone.scroll_into_view_if_needed()
                nav = diagnostics.locator('.diagnostic-index')
                scroll = nav.evaluate('(node) => node.scrollTop')
                different_zone.click()
                self.assertEqual(nav.evaluate('(node) => node.scrollTop'), scroll)
                detail = diagnostics.locator('.diagnostic-pane > details[open]')
                self.assertEqual(detail.get_attribute('data-group'), 'zone-4')
                self.assertEqual(different_zone.get_attribute('aria-pressed'), 'true')
                if width == 390:
                    self.assertLess(nav.bounding_box()['y'], detail.bounding_box()['y'])
                else:
                    self.assertLess(nav.bounding_box()['x'], detail.bounding_box()['x'])
                self.assertTrue(page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                page.locator('[data-priority=zone-3]').click()
                self.assertEqual(detail.get_attribute('data-group'), 'zone-3')
            browser.close()

    def test_good_box_counter_web_offline_pdf_and_legacy(self):
        import pypdfium2 as pdfium
        from playwright.sync_api import sync_playwright
        from Models.state import MachineState
        frame, = samples(1, 0)
        frame.line_num = 5
        frame.raw_lines = [(1, 'idCB2: --> Réf:DEMO-0 (Nboite=1)'),
                           (2, 'transfert T3->T4 terminé idB=1'),
                           (3, "BdD: Création de la boite 'DEMO-0' PRODUIT FICTIF x=942 IdA:100"),
                           (5, 'Mesure finale fictive'),
                           (6, '-ajoute cette boite (id:100 DEMO-0) à la liste des boites valides')]
        box = frame.boxes_on_T5[0]
        box.id_b = 1
        box.measured_t4_length_mm, box.measured_t5_width_mm = 60, 100
        box.measured_t4_line = box.measured_t5_line = box.measured_height_line = 5
        frames = [frame, MachineState(line_num=7, timestamp=1, timestamp_str='09:00:01',
                                      raw_lines=[(7, 'OMEGA:T5-DEL-PACK@Ok@100')]),
                  MachineState(line_num=8, timestamp=16, timestamp_str='09:00:16', raw_lines=[
                      (8, 'OMEGA:MOT-AUX@R@12@1@20@800@@10@10@@Y'), (9, 'ALPHA:MOT-AUX@Ok'),
                      (10, 'SendCde: envoi cde machine(1): MR,12,1,20,800    --> Ok')]),
                  MachineState(line_num=11, timestamp=31, timestamp_str='09:00:31',
                               raw_lines=[(11, 'OMEGA:ALLOW-TRANSM-PACK@Ok@100')])]
        payload = build_report_payload([], frames)
        self.assertEqual(payload['good_boxes'], {'version': 3, 'count': 1, 'total': 1})
        camera_report = {}
        build_diagnostics(frames, [], camera_report_output=camera_report)
        self.assertEqual(camera_report['good_boxes'], payload['good_boxes'])
        with tempfile.TemporaryDirectory(dir=ROOT / 'build') as directory:
            output = Path(directory)
            report = write_diagnostic_report([], output, frames, source_name='BOÎTE FICTIVE')
            offline = output / 'secours.html'
            offline.write_text(build_diagnostic_report_html([], payload=payload), encoding='utf-8')
            partial = output / 'sans-detail.html'
            partial_payload = dict(payload, robot_pick_breakdown=None)
            partial.write_text(build_diagnostic_report_html([], payload=partial_payload), encoding='utf-8')
            cases = output / 'motifs.html'
            good_boxes = {'version': 3, 'count': 1226, 'total': 2078}
            unknown = {'count': 214, 'total': 2078}
            cases_payload = dict(payload, good_boxes=good_boxes, unknown=unknown,
                                 measurements=dict(payload['measurements'], excluded_count=1,
                                                   excluded={'incomplete': 1}),
                                 measurement_exclusion_examples={'incomplete': [
                                     {'line': 11, 'id_alpha': 100, 'navigation_id': 'source:11'}]},
                                 health_radar=build_health_radar({'version': 2}, [], camera={
                                     'good_boxes': good_boxes, 'unknown': unknown}),
                                 robot_pick_breakdown={'version': 1,
                                     'confirmed': {'unknown_cb1_cb2': 183, 'unknown_cb2': 525,
                                                   't5_short_length': 1, 't5_inconsistent_dimensions': 1},
                                     'unconfirmed': {'unknown_cb1_cb2': 31, 'creation_refused': 106,
                                                     'unknown_t3_recovery': 3, 't5_missing_lot': 1,
                                                     'laser_check': 1},
                                     't5_reference_changes': 290},
                                 robot_pick_examples={'confirmed': {'unknown_cb1_cb2': [
                                     {'line': 2, 'navigation_id': 'source:2', 'id_alpha': 100,
                                      'final_reference': 'ALPHA-INC-F[MqL]', 'original_cip': '',
                                      't5_proof': {'line': 3, 'navigation_id': 'source:3',
                                                   'label': 'Code attribué sur T5', 'time_str': '09:00:16'}}]},
                                     'unconfirmed': {'creation_refused': [
                                     {'line': 6, 'navigation_id': 'source:6', 'id_b': 2},
                                     {'line': 5, 'navigation_id': 'source:5', 'id_b': 1}],
                                     'unknown_t3_recovery': [
                                         {'line': 4, 'navigation_id': 'source:4', 'weight_delta_g': '26,7',
                                          'reference': 'ALPHA-INC-A1', 'cube_stop': 'N'},
                                         {'line': 3, 'weight_delta_g': '12', 'cube_stop': 'Y'},
                                         {'line': 2, 'weight_delta_g': '9', 'cube_stop': None}]}})
            cases.write_text(build_diagnostic_report_html([], payload=cases_payload), encoding='utf-8')
            with patch('Models.diagnostic_report.build_report_payload', return_value=cases_payload):
                connected_report = write_diagnostic_report([], output, frames)
            legacy = output / 'ancien.html'
            previous = output / 'ancien-calcul.html'
            previous.write_text(build_diagnostic_report_html([], payload=dict(
                cases_payload, good_boxes=dict(good_boxes, version=2))), encoding='utf-8')
            payload.pop('good_boxes')
            legacy.write_text(build_diagnostic_report_html([], payload=payload), encoding='utf-8')
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(channel='msedge', headless=True)
                page = browser.new_page()
                for path in (report, offline):
                    for width in (1440, 390):
                        page.set_viewport_size({'width': width, 'height': 900})
                        page.goto(path.as_uri())
                        good = page.locator('.good-box-counter')
                        self.assertEqual(good.locator('.unknown-caption').inner_text(), 'Bonnes prises')
                        self.assertIn('1 / 1', good.get_attribute('aria-label'))
                        self.assertIn('100,0 %', good.inner_text())
                        self.assertEqual(page.locator('.box-counters .counter-grid > *').count(), 2)
                        self.assertIn('1 passages', page.locator('.counter-population').inner_text())
                        self.assertTrue(page.evaluate('document.documentElement.scrollWidth<=innerWidth'))
                        self.assertIn('Le bandeau caméras compte les passages (1)', page.locator('.measurement-intro').text_content())
                        good.focus()
                        page.keyboard.press('Enter')
                        self.assertTrue(page.url.endswith('#bilan-prises-robot'))
                        self.assertEqual(page.locator('[data-open=robot-good-turntable_corrected]').count(), 0)
                    with page.expect_download() as download:
                        page.locator('[data-pdf]').click()
                    pdf = output / f'{path.stem}.pdf'
                    download.value.save_as(pdf)
                    document = pdfium.PdfDocument(pdf)
                    text = document[0].get_textpage().get_text_range()
                    self.assertIn('Bonnes boîtes prises par le robot', text)
                    self.assertIn('1 / 1', text)
                    self.assertNotIn('par le plateau tournant', text)
                    document.close()
                page.goto(legacy.as_uri())
                self.assertIn('Régénérer le rapport', page.locator('.good-box-counter').inner_text())
                page.goto(previous.as_uri())
                self.assertIn('Ancien calcul', page.locator('#bilan-prises-robot > .report-note').inner_text())
                page.goto(partial.as_uri())
                page.locator('a.good-box-counter').click()
                self.assertIn('Régénérer le rapport', page.locator('#bilan-prises-robot').inner_text())
                page.goto(cases.as_uri())
                page.locator('a.good-box-counter').click()
                families = page.locator('.robot-family')
                self.assertGreater(families.count(), 4)
                self.assertEqual(page.locator('.robot-family[open]').count(), 0)
                for group, total in (('confirmed', 710), ('unconfirmed', 142)):
                    counts = page.locator(f'.robot-panel-{group} .robot-family > summary > b')
                    values = [int(value.replace('\u202f', '')) for value in counts.all_text_contents()]
                    self.assertEqual(values, sorted(values, reverse=True))
                    self.assertEqual(sum(values), total)
                self.assertEqual(page.locator('.robot-panel-confirmed > header > strong').inner_text(), '710')
                self.assertEqual(page.locator('.robot-panel-unconfirmed > header > strong').inner_text(), '142')
                for group, family, label in (
                    ('confirmed', 'camera', 'UNKNOWN attribué à CB2 seul'),
                    ('unconfirmed', 'product', 'Référence absente, création refusée'),
                    ('confirmed', 't5', '[Dinh] Dimensions incohérentes'),
                    ('unconfirmed', 't5', '[Lz] Contrôle laser non validé'),
                    ('unconfirmed', 'product', '[MqL] Code lot manquant'),
                ):
                    family_details = page.locator(f'[data-open=robot-family-{group}-{family}]')
                    family_details.locator(':scope > summary').click()
                    self.assertIn(label, family_details.inner_text())
                    self.assertEqual(page.locator(f'.robot-panel-{group} .robot-family[open]').count(), 1)
                self.assertIn('10,3 %', page.locator('.unknown-counter').inner_text())
                self.assertTrue(page.evaluate('document.documentElement.scrollWidth<=innerWidth'))
                self.assertEqual(page.locator('.unknown-scope,.robot-camera-note,.robot-reference-changes').count(), 0)
                for group, count in (('confirmed', '183'), ('unconfirmed', '31')):
                    self.assertEqual(page.locator(f'[data-open=robot-{group}-unknown_cb1_cb2] summary b').text_content(), count)
                for width in (1440, 390):
                    page.set_viewport_size({'width': width, 'height': 900})
                    page.goto(cases.as_uri())
                    label = page.locator('.health-label[data-health-axis=good_picks]')
                    self.assertEqual(page.locator('.health-label').count(), 7)
                    self.assertIn('59,0 %', label.text_content())
                    self.assertTrue(page.locator('.health-svg').evaluate(
                        '''svg => Array.from(svg.querySelectorAll('.health-label')).every(node => {
                            const box = node.getBBox(), view = svg.viewBox.baseVal;
                            return box.x >= 0 && box.x + box.width <= view.width &&
                                   box.y >= 0 && box.y + box.height <= view.height;
                        })'''))
                    label.press('Enter')
                    self.assertTrue(page.url.endswith('#bilan-prises-robot'))
                    codes = page.locator('[data-open=robot-family-confirmed-t5]')
                    codes.locator(':scope > summary').click()
                    self.assertEqual(codes.locator('summary code').all_text_contents(), ['[LgMin]', '[Dinh]'])
                    self.assertTrue(page.evaluate('document.documentElement.scrollWidth<=innerWidth'))
                    page.goto(cases.as_uri())
                    page.locator('.health-point[data-health-axis=good_picks]').click()
                    self.assertTrue(page.url.endswith('#bilan-prises-robot'))
                with page.expect_download() as download:
                    page.locator('[data-pdf]').click()
                pdf = output / 'radar-sept-axes.pdf'
                download.value.save_as(pdf)
                document = pdfium.PdfDocument(pdf)
                text = document[0].get_textpage().get_text_range()
                self.assertIn('Bonnes prises', text)
                self.assertIn('59,0 %', text)
                document.close()
                page.locator('[data-open=robot-family-unconfirmed-product] > summary').click()
                reason = page.locator('[data-open=robot-unconfirmed-creation_refused]')
                reason.locator('summary').click()
                self.assertTrue(reason.locator('.robot-occurrence').first.is_disabled())
                page.locator('[data-open=robot-family-unconfirmed-camera] > summary').click()
                recovery = page.locator('[data-open=robot-unconfirmed-unknown_t3_recovery]')
                recovery.locator('summary').click()
                for label in ('26,7 g', 'CubeStop absent', 'CubeStop présent', 'Configuration CubeStop inconnue',
                              'retour au zéro'):
                    self.assertIn(label, recovery.inner_text())
                bridge = ReportBridge()
                try:
                    page.goto(bridge.register(connected_report))
                    page.locator('[data-connected=true]').wait_for()
                    for group, family in (('confirmed', 'camera'), ('unconfirmed', 'camera'),
                                          ('unconfirmed', 'product')):
                        page.locator(f'[data-open=robot-family-{group}-{family}] > summary').click()
                    unknown_detail = page.locator('[data-open=robot-confirmed-unknown_cb1_cb2]')
                    unknown_detail.locator('summary').click()
                    unknown_detail.get_by_role('button', name='Code attribué sur T5', exact=False).click()
                    target, done, response = bridge.commands.get(timeout=5)
                    response.update(ok=True, line=target['line'])
                    done.set()
                    self.assertEqual((target['line'], target['source_line']), (3, True))
                    reason.locator('summary').click()
                    lines = reason.locator('.robot-occurrence')
                    self.assertEqual(lines.evaluate_all('(rows)=>rows.map(row=>row.dataset.sourceNavigate)'),
                                     ['source:6', 'source:5'])
                    lines.first.click()
                    target, done, response = bridge.commands.get(timeout=5)
                    response.update(ok=True, line=target['line'])
                    done.set()
                    self.assertEqual((target['line'], target['source_line']), (6, True))
                    page.locator('[data-open=robot-family-unconfirmed-camera] > summary').click()
                    recovery.locator('summary').click()
                    recovery.locator('button.robot-occurrence').click()
                    target, done, response = bridge.commands.get(timeout=5)
                    response.update(ok=True, line=target['line'])
                    done.set()
                    self.assertEqual((target['line'], target['source_line']), (4, True))
                    page.locator('[data-open=measure-excluded] > summary').click()
                    exclusion = page.locator('[data-open=exclusion-incomplete]')
                    exclusion.locator('summary').click()
                    exclusion.locator('[data-source-navigate]').click()
                    target, done, response = bridge.commands.get(timeout=5)
                    response.update(ok=True, line=target['line'])
                    done.set()
                    self.assertEqual((target['line'], target['code']), (11, 'MEASUREMENT_EXCLUDED'))
                finally:
                    bridge.close()
                browser.close()

    def test_measurement_tables_align_with_uneven_observations(self):
        from playwright.sync_api import sync_playwright
        frames=product_samples([('FICTIF',[-4]*2+[4]*6+[0]*18+[-2,-1,1,2,3,5])])
        for frame in frames:
            box=frame.boxes_on_T5[0]
            box.measured_t5_width_mm=box.bdd_width_mm+max(0,box.measured_t4_length_mm-box.bdd_length_mm)
        payload=build_report_payload(build_diagnostics(frames,[]),frames,source_name='ALIGNEMENT FICTIF')
        base=payload['measurements']['axes']['length']
        output=ROOT/'build'/'alignment-validation'
        output.mkdir(parents=True,exist_ok=True)
        with patch('Models.diagnostic_report.build_report_payload',return_value=payload):
            report=write_diagnostic_report([],output,frames)
            fallback=output/'secours-alignement.html'
            fallback.write_text(build_diagnostic_report_html([],frames),encoding='utf-8')
        with sync_playwright() as playwright:
            browser=playwright.chromium.launch(channel='msedge',headless=True)
            page=browser.new_page(viewport={'width':1440,'height':1600})
            errors=[]
            page.on('pageerror',lambda error:errors.append(str(error)))
            for path in (report,fallback):
                page.goto(path.as_uri())
                self.assertEqual(page.locator('[data-axis=length]>.recurrence>p').count(),2)
                self.assertEqual(page.locator('[data-axis=width]>.recurrence>p').count(),1)
                self.assertEqual(page.locator('[data-axis=height]>.recurrence').count(),0)
                for width in (1920,1440,1280,1051,1050,851):
                    page.set_viewport_size({'width':width,'height':1600})
                    for selector in ('.axis-heading','.distribution>h4',
                                     '.measurement-distribution'):
                        positions=page.locator('.axis '+selector).evaluate_all(
                            '(nodes)=>nodes.map(node=>node.getBoundingClientRect().top)')
                        self.assertEqual(len(positions),3)
                        self.assertLess(max(positions)-min(positions),1,(width,selector,positions))
                    observations=page.locator('.axis>.recurrence').evaluate_all(
                        '(nodes)=>nodes.map(node=>node.getBoundingClientRect().top)')
                    self.assertLess(max(observations)-min(observations),1)
                    self.assertTrue(page.evaluate('document.documentElement.scrollWidth<=innerWidth'))
                page.set_viewport_size({'width':1440,'height':1600})
                page.locator('.axis-grid').screenshot(path=str(output/'tableaux-alignes.png'))
                toggle=page.locator('[data-distribution-axis=length]')
                toggle.focus()
                page.keyboard.press('Enter')
                self.assertEqual(toggle.get_attribute('aria-expanded'),'true')
                self.assertEqual(page.locator('[data-axis=length] .measurement-distribution tbody tr').count(),
                                 len(base['frequencies']))
                for selector in ('.measurement-distribution','.distribution-toggle'):
                    positions=page.locator('.axis '+selector).evaluate_all(
                        '(nodes)=>nodes.map(node=>node.getBoundingClientRect().top)')
                    self.assertLess(max(positions)-min(positions),1,selector)
                page.locator('.axis-grid').screenshot(path=str(output/'tableaux-deplies.png'))
                toggle.click()
                for width in (850,390):
                    page.set_viewport_size({'width':width,'height':1600})
                    cards=page.locator('.axis').evaluate_all(
                        '(nodes)=>nodes.map(node=>{const r=node.getBoundingClientRect();return {x:r.left,y:r.top,bottom:r.bottom}})')
                    self.assertLess(max(card['x'] for card in cards)-min(card['x'] for card in cards),1)
                    self.assertTrue(all(cards[i]['bottom']<=cards[i+1]['y'] for i in range(2)))
                    self.assertTrue(page.evaluate('document.documentElement.scrollWidth<=innerWidth'))
                page.locator('[data-axis=width]').screenshot(path=str(output/'carte-mobile.png'))
            self.assertFalse(errors,errors)
            browser.close()

    def test_compact_camera_sidebar_and_robot_banner_deduplication(self):
        from playwright.sync_api import sync_playwright
        robot=DiagnosticIncident(severity='warning',title='Vidage robot fictif',belt='T5',
                                 code='DemVidageComplet',count=1,first_line=1,last_line=1)
        data=build_report_payload([robot],[])
        group=data['groups'][0]
        group['metrics'].update(day={'count':10})
        group.update(severity='error',field_severity='error')
        data['priority']=[group]
        data['camera']={'available':True,'note':'CB1 = caméras 1, 2, 4, 5, 6. CB2 = caméra 3.',
            'chart':[{'label':f'Caméra {i} / '+('CB2' if i==3 else 'CB1'),
                      'success_count':100-i*10,'status':'ok','status_label':'Contributive'} for i in range(1,7)],
            'reader_stats':[{'reader':reader,'expected_cameras':cams,'boxes':100,'zero_code_label':'5/100 (5 %)'}
                            for reader,cams in (('CB1','1, 2, 4, 5, 6'),('CB2','3'))]}
        with sync_playwright() as playwright:
            browser=playwright.chromium.launch(channel='msedge',headless=True)
            page=browser.new_page()
            for width in (1887,1440,1280,390):
                page.set_viewport_size({'width':width,'height':1000})
                page.set_content('<div id="preview"></div>')
                page.add_style_tag(path=str(ROOT/'TraceAlphaViewer/report_app/public/report-ui.css'))
                page.add_script_tag(path=str(ROOT/'TraceAlphaViewer/report_app/public/report-ui.js'))
                page.evaluate('data=>TraceReport.mount(document.querySelector("#preview"),data)',data)
                self.assertEqual(page.locator('.camera-panel').count(),1)
                self.assertEqual(page.locator('.camera-sidebar .camera-row').count(),6)
                self.assertEqual(page.locator('.camera-readers>section').count(),2)
                self.assertEqual(page.locator('.robot-drain-alert').count(),0)
                main=page.locator('.priorities').bounding_box()
                side=page.locator('.camera-sidebar').bounding_box()
                if width>=1360:
                    self.assertGreater(side['x'],main['x']+main['width'])
                    self.assertAlmostEqual(side['width'],max(280,min(410,.16*width)),delta=2)
                else:
                    self.assertGreaterEqual(side['y'],main['y']+main['height'])
                    self.assertLess(side['y'],page.locator('[data-open=measurements]').bounding_box()['y'])
                self.assertTrue(page.evaluate('document.documentElement.scrollWidth<=innerWidth'))
                output=ROOT/'build'/'report-validation';output.mkdir(parents=True,exist_ok=True)
                page.screenshot(path=str(output/f'camera-layout-{width}.png'),full_page=width==390)
            data['priority']=[]
            page.evaluate('data=>TraceReport.mount(document.querySelector("#preview"),data)',data)
            self.assertTrue(page.locator('.robot-drain-alert').is_visible())
            browser.close()
    def test_reference_absent_card_sources_navigation_and_pdf(self):
        from playwright.sync_api import sync_playwright
        import pypdfium2 as pdfium
        from Tools.validate_reference_absent import frames_for, cycle_lines, CIP
        frames = frames_for(cycle_lines(1) + cycle_lines(2, missing=(1, 2))
                            + cycle_lines(3, known=True, direct=True))
        incidents = build_diagnostics(frames, [])
        output = ROOT / 'build' / 'report-validation'
        output.mkdir(parents=True, exist_ok=True)
        report = write_diagnostic_report(incidents, output, frames, source_name='REFERENCES FICTIVES')
        fallback = output / 'secours-references.html'
        fallback.write_text(build_diagnostic_report_html(incidents, frames), encoding='utf-8')
        bridge = ReportBridge()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(channel='msedge', headless=True)
                page = browser.new_page(viewport={'width': 1440, 'height': 1080})
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                for url in (bridge.register(report), fallback.as_uri()):
                    local = url.startswith('http:')
                    page.goto(url)
                    if local:
                        page.locator('[data-connected="true"]').wait_for()
                    self.assertIn('1 sur 3', page.locator('.unknown-counter').get_attribute('aria-label'))
                    page.locator('[data-diagnostic-select^="REFERENCE_ABSENT:"]').click()
                    group = page.locator('details[data-group]')
                    self.assertEqual(group.count(), 1)
                    self.assertIn('chargement manuel requis', group.inner_text())
                    self.assertIn('1 boîte(s) / 3 passages', group.inner_text())
                    self.assertIn(CIP, group.inner_text())
                    group.locator('.incident-series > summary').click()
                    sample = group.locator('.evidence .sample').first
                    sample.locator('details > summary').click()
                    self.assertIn('refus_2', sample.inner_text())
                    self.assertIn('IdA:102', sample.inner_text())
                    self.assertNotIn('undefined', group.inner_text())
                    button = sample.locator('[data-navigate]')
                    if local:
                        received = []
                        def navigate():
                            target, done, result = bridge.commands.get(timeout=10)
                            received.append(target)
                            result.update(ok=True, line=target['line'])
                            done.set()
                        thread = threading.Thread(target=navigate)
                        thread.start()
                        button.click()
                        page.get_by_role('status').filter(has_text='positionné').wait_for()
                        thread.join(5)
                        expected = next(item for item in incidents if item.code == 'REFERENCE_ABSENT').first_line
                        self.assertEqual(received[0]['line'], expected)
                    else:
                        self.assertTrue(button.is_disabled())
                    with page.expect_download() as download:
                        page.get_by_role('button', name='Exporter PDF').click()
                    pdf_path = output / ('references-react.pdf' if local else 'references-secours.pdf')
                    download.value.save_as(pdf_path)
                    document = pdfium.PdfDocument(pdf_path)
                    contents = '\n'.join(p.get_textpage().get_text_range() for p in document)
                    self.assertIn('chargement manuel requis', contents)
                    self.assertIn('Lecture et exploitation', contents)
                    self.assertNotIn('refus_2', contents)
                    document[0].render(scale=1.3).to_pil().save(output / 'references-pdf.png')
                    document.close()
                    group.screenshot(path=str(output / 'references-carte.png'))
                    self.assertFalse(errors, errors)
                browser.close()
        finally:
            bridge.close()

    def test_header_priority_alignment_and_progressive_distributions(self):
        from playwright.sync_api import sync_playwright
        import pypdfium2 as pdfium
        fields={'length':'measured_t4_length_mm','width':'measured_t5_width_mm','height':'measured_t5_height_mm'}
        distributions={
            'length':[(1,398),(2,315),(3,149),(0,147),(-1,33),(-2,25),(4,14),(-3,8),(5,8),(-11,2),(77,2)]+[(delta,1) for delta in (-4,6,-9,-10,-12,-14,-21,78,79,111,136)],
            'width':[(-3,368),(-4,305),(-2,215),(-5,155),(-1,44),(-6,14),(0,5),(1,4),(-7,1),(16,1)],
            'height':[(0,622),(1,248),(-1,195),(3,30),(2,11),(-2,6)]}
        frames=samples(1112,0)
        for axis,values in distributions.items():
            deltas=[delta for delta,count in values for _ in range(count)]
            self.assertEqual(len(deltas),1112)
            for frame,delta in zip(frames,deltas):
                box=frame.boxes_on_T5[0]
                setattr(box,fields[axis],getattr(box,fields[axis])+delta)
        incidents=build_diagnostics(frames,[])
        incidents.append(DiagnosticIncident(title='Carte Alpha - Reset fictif',code='ALPHA_CARD_RESET',belt='ALPHA',severity='error',count=1))
        payload=build_report_payload(incidents,frames,source_name='PRESENTATION FICTIVE')
        self.assertGreaterEqual(len(payload['priority']),3)
        for group,text in zip(payload['priority'][:3],('Vérifier quelques boîtes et comparer leurs dimensions physiques. '*3,'Contrôle court.','Contrôle détaillé avec une explication plus longue pour vérifier le début du bloc. '*5)):
            group['field_action']=text
        output=ROOT/'build'/'report-validation'
        output.mkdir(parents=True,exist_ok=True)
        with patch('Models.diagnostic_report.build_report_payload',return_value=payload):
            report=write_diagnostic_report(incidents,output,frames)
            fallback=output/'secours-presentation.html'
            fallback.write_text(build_diagnostic_report_html(incidents,frames),encoding='utf-8')
        with sync_playwright() as playwright:
            browser=playwright.chromium.launch(channel='msedge',headless=True)
            page=browser.new_page(viewport={'width':1440,'height':1600})
            for path in (report,fallback):
                page.goto(path.as_uri())
                self.assertEqual(page.locator('.hero-title').evaluate('(node)=>getComputedStyle(node).textAlign'),'center')
                self.assertEqual(page.locator('.hero-meta .meta-item').count(),3)
                for width in (2560,1920,1440,1280):
                    page.set_viewport_size({'width':width,'height':1600})
                    self.assertAlmostEqual(page.locator('.report').bounding_box()['width'],
                                           page.evaluate('document.documentElement.clientWidth'), delta=2)
                    title=page.locator('.hero-title').bounding_box()
                    footer=page.locator('.hero-footer').bounding_box()
                    self.assertGreaterEqual(footer['y'],title['y']+title['height'])
                    positions=page.locator('.priority-grid .priority-action').evaluate_all('(nodes)=>nodes.map(node=>node.getBoundingClientRect().top)')
                    self.assertLess(max(positions)-min(positions),1)
                page.set_viewport_size({'width':1440,'height':1600})
                self.assertEqual(page.locator('.report-nav').count(),0)
                index=page.locator('.diagnostic-index')
                self.assertLess(index.bounding_box()['x'],page.locator('.diagnostic-pane').bounding_box()['x'])
                second=index.locator('button').nth(1)
                second.press('Enter')
                current=page.locator('.diagnostic-pane details.group[open]')
                self.assertEqual(current.get_attribute('data-group'),second.get_attribute('data-diagnostic-select'))
                self.assertTrue(current.locator('.group-body').is_visible())
                for axis,values in distributions.items():
                    table=page.locator(f'[data-axis={axis}] .measurement-distribution')
                    self.assertEqual(table.locator('tbody tr').count(),5)
                    button=page.locator(f'[data-distribution-axis={axis}]')
                    self.assertEqual(button.get_attribute('aria-expanded'),'false')
                    button.focus()
                    page.keyboard.press('Enter')
                    self.assertEqual(table.locator('tbody tr').count(),len(values))
                    self.assertEqual(button.get_attribute('aria-expanded'),'true')
                    self.assertTrue(button.evaluate('(node)=>document.activeElement===node'))
                page.locator('[data-measure-axis=length][data-measure-side=over]').click()
                self.assertEqual(page.locator('[data-axis=length] .measurement-distribution tbody tr').count(),22)
                page.locator('[data-measure-close]').click()
                for axis in fields:
                    page.locator(f'[data-distribution-axis={axis}]').click()
                    self.assertEqual(page.locator(f'[data-axis={axis}] .measurement-distribution tbody tr').count(),5)
                for width in (850,390):
                    page.set_viewport_size({'width':width,'height':1600})
                    self.assertTrue(page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                page.screenshot(path=str(output/'rapport-presentation-mobile.png'))
                page.set_viewport_size({'width':1440,'height':1600})
                page.screenshot(path=str(output/'rapport-presentation-ensemble.png'))
                page.locator('.hero').screenshot(path=str(output/'rapport-presentation-entete.png'))
                page.locator('.priority-grid').screenshot(path=str(output/'rapport-presentation-priorites.png'))
                with page.expect_download() as download:page.get_by_role('button',name='Exporter PDF').click()
                pdf=output/'rapport-presentation.pdf'
                download.value.save_as(pdf)
                document=pdfium.PdfDocument(pdf)
                content=' '.join(' '.join(p.get_textpage().get_text_range() for p in document).split())
                for text in ('Mesures et présentation','Longueur','Largeur','Hauteur'):
                    self.assertIn(text,content)
                document.close()
            browser.close()

    def test_orientation_products_pagination_full_frame_and_offline_details(self):
        from playwright.sync_api import sync_playwright
        import pypdfium2 as pdfium
        from Models.measurement_navigation import measurement_box_in_frame
        frames=orientation_samples()
        extra=samples(26*20,0)
        for i,frame in enumerate(extra):
            box=frame.boxes_on_T5[0]
            box.barcode=box.identified_barcode=box.bdd_reference=f'RARE-ORIENTATION-{i//20:02d}'
            box.name=box.identified_name='PRODUIT FICTIF RARE'
            box.bdd_width_mm,box.bdd_height_mm,box.bdd_length_mm=50,40,100
            box.measured_t5_width_mm,box.measured_t5_height_mm,box.measured_t4_length_mm=(100,40,50) if i%20==0 else (50,40,100)
            frame.line_num+=30
            box.measured_t4_line=box.measured_t5_line=box.measured_height_line=frame.line_num
            box.camera_identity_line=box.bdd_source_line=frame.line_num
            frame.timestamp=i+7
            frame.timestamp_str=f'09:{(i+7)//60:02d}:{(i+7)%60:02d}'
            frame.raw_lines=[(frame.line_num,'ROTATION FICTIVE OU PRESENTATION NORMALE')]
        frames+=extra
        incidents=build_diagnostics(frames,[])
        output=ROOT/'build'/'report-validation'
        output.mkdir(parents=True,exist_ok=True)
        legacy=build_report_payload(incidents,frames,source_name='ORIENTATIONS FICTIVES')
        legacy.pop('orientation_categories',None)
        with patch('Models.diagnostic_report.build_report_payload',return_value=legacy):
            report=write_diagnostic_report(incidents,output,frames,source_name='ORIENTATIONS FICTIVES')
            fallback=output/'secours-orientations.html'
            fallback.write_text(build_diagnostic_report_html(incidents,frames),encoding='utf-8')
        bridge=ReportBridge()
        try:
            with sync_playwright() as playwright:
                browser=playwright.chromium.launch(channel='msedge',headless=True)
                page=browser.new_page(viewport={'width':1440,'height':1080})
                for url in (bridge.register(report),fallback.as_uri()):
                    local=url.startswith('http:')
                    page.goto(url)
                    if local:page.locator('[data-connected="true"]').wait_for()
                    section=page.locator('.orientations')
                    self.assertIn('Orientation probable d’après les dimensions',section.inner_text())
                    self.assertEqual(page.locator('details[data-group]').filter(has_text='ORIENTATION').count(),0)
                    panel=section.locator('[data-orientation-list=probable]')
                    self.assertEqual(section.locator('.orientation-preview tbody tr').count(),4)
                    self.assertFalse(section.locator('.orientation-all').evaluate('node=>node.open'))
                    section.locator('.orientation-all>summary').click()
                    self.assertFalse(section.locator('.orientation-preview').is_visible())
                    self.assertEqual(panel.locator('tbody tr').count(),25)
                    self.assertIn('5,0 %',panel.inner_text())
                    panel.get_by_role('button',name='Suivants',exact=True).click()
                    self.assertEqual(panel.locator('tbody tr').count(),2)
                    panel.get_by_role('button',name='Précédents',exact=True).click()
                    target=self._open_reference(page,panel,'ORIENTATION-FICTIVE',bridge if local else None,keyboard=True)
                    self.assertEqual(panel.locator('.orientation-proofs > .sample').count(),3)
                    self.assertIn('3/7',panel.inner_text())
                    self.assertEqual(panel.locator('.box-measurements').first.locator('thead th').count(),3)
                    self.assertIn('Écart cumulé',panel.inner_text())
                    self.assertIn('50 mm',panel.locator('.orientation-matches').first.inner_text())
                    self.assertEqual(panel.locator('.measure-bad').count(),0)
                    if local:
                        self.assertEqual(target['frame_index'],3)
                        self.assertEqual(measurement_box_in_frame(frames[3],target['sample']).id_alpha,103)
                        received=[]
                        def navigate_box():
                            command,done,result=bridge.commands.get(timeout=10)
                            received.append(command)
                            result.update(ok=True,line=command['line'])
                            done.set()
                        thread=threading.Thread(target=navigate_box)
                        thread.start()
                        panel.locator('.orientation-proofs > .sample').nth(1).locator('[data-navigate]').click()
                        page.get_by_role('status').filter(has_text='positionné').wait_for()
                        thread.join(5)
                        self.assertEqual(received[0]['frame_index'],2)
                        self.assertEqual(measurement_box_in_frame(frames[2],received[0]['sample']).id_alpha,102)
                    section.locator('.orientation-uncertain > summary').click()
                    unsure=section.locator('[data-orientation-list=uncertain]')
                    self._open_reference(page,unsure,'ORIENTATION-FICTIVE',bridge if local else None)
                    self.assertIn('Orientation indécidable',unsure.inner_text())
                    self.assertEqual(unsure.locator('.orientation-matches tbody tr').count(),2)
                    page.set_viewport_size({'width':390,'height':1080})
                    self.assertTrue(page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                    page.set_viewport_size({'width':1440,'height':1080})
                    with page.expect_download() as download:page.get_by_role('button',name='Exporter PDF').click()
                    pdf=output/'rapport-orientations.pdf'
                    download.value.save_as(pdf)
                    document=pdfium.PdfDocument(pdf)
                    content=' '.join(' '.join(p.get_textpage().get_text_range() for p in document).split())
                    for text in ('Présentation des boîtes','Orientations indécidables','3/7','Sens physique à vérifier'):
                        self.assertIn(text,content)
                    document.close()
                page.goto(bridge.register(report))
                page.locator('[data-connected="true"]').wait_for()
                bridge.close()
                self._open_reference(page,page.locator('.orientation-preview'),'ORIENTATION-FICTIVE')
                self.assertTrue(page.locator('.orientation-all').evaluate('node=>node.open'))
                page.get_by_role('status').filter(has_text='fermée').wait_for()
                self.assertEqual(page.locator('.orientation-proofs > .sample').count(),3)
                browser.close()
        finally:bridge.close()

    def test_frequent_products_rare_pagination_navigation_and_pdf(self):
        from playwright.sync_api import sync_playwright
        import pypdfium2 as pdfium
        groups=[('RARE',[136]*2+[0]*251),('JUSTE-SOUS',[4]*25+[0]*228),
                ('RETENU',[4]*26+[0]*227),('LIMITE',[4]*10+[0]*90)]
        groups += [(f'RARE-PAGE-{i:02d}',[136]+[0]*10) for i in range(26)]
        frames=product_samples(groups)
        incidents=build_diagnostics(frames,[])
        output=ROOT/'build'/'report-validation'
        output.mkdir(parents=True,exist_ok=True)
        report=write_diagnostic_report(incidents,output,frames,source_name='PRODUITS FREQUENTS FICTIFS')
        fallback=output/'secours-cas-rares.html'
        fallback.write_text(build_diagnostic_report_html(incidents,frames),encoding='utf-8')
        bridge=ReportBridge()
        try:
            with sync_playwright() as playwright:
                browser=playwright.chromium.launch(channel='msedge',headless=True)
                page=browser.new_page(viewport={'width':1440,'height':1080})
                for url in (bridge.register(report),fallback.as_uri()):
                    local=url.startswith('http:')
                    page.goto(url)
                    if local:page.locator('[data-connected="true"]').wait_for()
                    button=page.locator('[data-measure-axis=length][data-measure-side=over]')
                    self.assertIn('+4,0 mm',button.inner_text())
                    self.assertNotIn('136',button.inner_text())
                    axis=page.locator('[data-axis=length]')
                    self.assertTrue(axis.locator('.measurement-distribution').is_visible())
                    self.assertEqual(axis.locator('.measurement-distribution').count(),1)
                    self.assertEqual(axis.locator('.measure-details .measurement-distribution').count(),0)
                    self.assertIn('+136,0 mm',axis.locator('.measurement-distribution').inner_text())
                    self.assertEqual(axis.locator('.measure-details').count(),0)
                    button.click()
                    panel=page.locator('.measurement-reference-list')
                    main=panel.locator(':scope > .table-wrap')
                    self.assertEqual(main.locator('tbody tr').count(),2)
                    self.assertNotIn('RARE',main.inner_text())
                    rare=panel.locator('.rare-products')
                    self.assertFalse(rare.evaluate('(node)=>node.open'))
                    rare.locator(':scope > summary').focus()
                    page.keyboard.press('Enter')
                    self.assertEqual(rare.locator('tbody tr').count(),25)
                    self.assertIn('2 sur 253',rare.inner_text())
                    target=self._open_reference(page,panel,'RARE',bridge if local else None,keyboard=True)
                    self.assertEqual(panel.locator('.reference-proofs > .sample').count(),2)
                    self.assertIn('+136,0 mm',panel.inner_text())
                    if local:self.assertEqual(target['frame_index'],1)
                    panel.get_by_role('button',name='Retour aux références').click()
                    rare=panel.locator('.rare-products')
                    self.assertTrue(rare.evaluate('(node)=>node.open'))
                    rare.get_by_role('button',name='Suivants',exact=True).click()
                    self.assertEqual(rare.locator('tbody tr').count(),3)
                    self.assertIn('Page 2/2',rare.inner_text())
                    page.set_viewport_size({'width':390,'height':1080})
                    self.assertTrue(page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                    page.set_viewport_size({'width':1440,'height':1080})
                    with page.expect_download() as download:page.get_by_role('button',name='Exporter PDF').click()
                    pdf=output/'rapport-cas-rares.pdf'
                    download.value.save_as(pdf)
                    document=pdfium.PdfDocument(pdf)
                    content=' '.join(' '.join(p.get_textpage().get_text_range() for p in document).split())
                    self.assertIn('cas rares restent inclus',content)
                    self.assertIn('Hors tolérance / comparables',content)
                    self.assertNotIn('Répartition de toutes les mesures comparables',content)
                    self.assertNotIn('Statistiques et explications',content)
                    document[0].render(scale=1.2).to_pil().save(output/'pdf-cas-rares-page-1.png')
                    document.close()
                browser.close()
        finally:bridge.close()

    def test_dimension_priority_and_recurrences_sorted_by_affected_boxes(self):
        from playwright.sync_api import sync_playwright
        frames=samples(1112,0)
        changes=[('measured_t5_width_mm',-4)]*460+[('measured_t5_width_mm',16)]+[('measured_t4_length_mm',-11)]*4+[('measured_t4_length_mm',4)]*22+[('measured_t5_height_mm',3)]*30
        for frame,(field,delta) in zip(frames,changes):
            box=frame.boxes_on_T5[0]
            setattr(box,field,getattr(box,field)+delta)
        incidents=build_diagnostics(frames,[])
        incidents.extend([DiagnosticIncident(title='Reset fictif',code='ALPHA_CARD_RESET',belt='ALPHA',severity='error',count=1),
                          DiagnosticIncident(title='Dimensions globales fictives',code='GLOBAL',belt='T5',severity='warning',count=1)])
        output=ROOT/'build'/'report-validation'
        output.mkdir(parents=True,exist_ok=True)
        report=write_diagnostic_report(incidents,output,frames,source_name='PRIORITES MESURE FICTIVES')
        fallback=output/'secours-priorites.html'
        fallback.write_text(build_diagnostic_report_html(incidents,frames),encoding='utf-8')
        with sync_playwright() as playwright:
            browser=playwright.chromium.launch(channel='msedge',headless=True)
            page=browser.new_page(viewport={'width':1440,'height':1080})
            for path in (report,fallback):
                page.goto(path.as_uri())
                self.assertIn('T5_WIDTH',page.locator('[data-priority]').first.get_attribute('data-priority'))
                self.assertIn('T5_WIDTH',page.locator('details[data-group]').first.get_attribute('data-group'))
                self.assertIn('Critique',page.locator('details[data-group]').first.locator(':scope > summary').inner_text())
                page.locator('[data-diagnostic-select]').filter(has_text='Dimensions globales fictives').click()
                group=page.locator('.diagnostic-pane details.group')
                rows=group.locator('.group-recurrence')
                self.assertEqual(rows.count(),4)
                for i,count in enumerate((460,22,4,1)):self.assertIn(f'{count} boîtes',rows.nth(i).inner_text())
                self.assertTrue(page.locator('.hero').evaluate("(node)=>getComputedStyle(node).backgroundImage.includes('linear-gradient')"))
                page.screenshot(path=str(output/'rapport-priorites-distribution.png'),full_page=True)
            browser.close()

    def test_height_threshold_colors_exports_and_legacy_report(self):
        from playwright.sync_api import sync_playwright
        import pypdfium2 as pdfium
        frames=samples(8,0)
        deltas=(-4,-3,-2,-1,1,2,3,4)
        for frame,delta in zip(frames,deltas):
            box=frame.boxes_on_T5[0]
            box.barcode=box.identified_barcode=box.bdd_reference='HAUTEUR'
            box.measured_t5_height_mm+=delta
        output=ROOT/'build'/'report-validation'
        output.mkdir(parents=True,exist_ok=True)
        incidents=build_diagnostics(frames,[])
        report=write_diagnostic_report(incidents,output,frames,source_name='SEUIL HAUTEUR FICTIF')
        fallback=output/'secours-hauteur.html'
        fallback.write_text(build_diagnostic_report_html(incidents,frames),encoding='utf-8')
        saved=output/'ancien-seuil-explicite-hauteur.html'
        with patch.dict('Models.dimension_check.DIMENSION_TOLERANCES_MM',{'height':2}):
            saved.write_text(build_diagnostic_report_html(build_diagnostics(frames,[]),frames),encoding='utf-8')
        with patch.dict('Models.dimension_check.DIMENSION_TOLERANCES_MM',{'height':3}):
            old=analyze_measurements(frames)
            old_incidents=build_diagnostics(frames,[])
        old['summary'].pop('tolerances_mm')
        for axis in old['summary']['axes'].values():axis.pop('tolerance_mm')
        for sample in old['samples']:sample.pop('tolerances_mm')
        legacy=output/'ancien-seuil-hauteur.html'
        with patch('Models.diagnostic_report.analyze_measurements',return_value=old):
            legacy.write_text(build_diagnostic_report_html(old_incidents,frames),encoding='utf-8')
        with sync_playwright() as playwright:
            browser=playwright.chromium.launch(channel='msedge',headless=True)
            page=browser.new_page(viewport={'width':1440,'height':1080})
            for path,tolerance in ((report,3),(fallback,3),(legacy,3),(saved,2)):
                page.goto(path.as_uri())
                height=page.locator('[data-axis=height]')
                self.assertIn(f'À vérifier : écart > {tolerance} mm',height.inner_text())
                self.assertIn(f'{4 if tolerance==2 else 2} boîtes hors tolérance',height.inner_text())
                self.assertIn('longueur > 3 mm',page.locator('.measurement-intro').inner_text())
                self.assertIn('largeur > 3 mm',page.locator('.measurement-intro').inner_text())
                page.set_viewport_size({'width':390,'height':1080})
                self.assertTrue(page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                page.set_viewport_size({'width':1440,'height':1080})
                with page.expect_download() as download:
                    page.get_by_role('button',name='Exporter PDF').click()
                pdf=output/f'rapport-hauteur-{path.stem}.pdf'
                download.value.save_as(pdf)
                document=pdfium.PdfDocument(pdf)
                content=' '.join(' '.join(p.get_textpage().get_text_range() for p in document).split())
                self.assertIn(f'hauteur > {tolerance} mm',content)
                self.assertIn('Hors tolérance / comparables',content)
                document.close()
            browser.close()

    def test_no_comparables_explain_exclusions_without_zero_over_zero(self):
        from playwright.sync_api import sync_playwright
        frames=samples(2)
        for frame in frames:frame.boxes_on_T5[0].camera_identity_line=0
        incidents=build_diagnostics(frames,[])
        output=ROOT/'build'/'report-validation'
        output.mkdir(parents=True,exist_ok=True)
        report=write_diagnostic_report(incidents,output,frames,source_name='CAMERA NON CONFIRMEE FICTIVE')
        with sync_playwright() as playwright:
            browser=playwright.chromium.launch(channel='msedge',headless=True)
            page=browser.new_page()
            page.goto(report.as_uri())
            content=page.locator('[data-open=measurements]').inner_text()
            self.assertIn('Aucune boîte ne réunit',content)
            self.assertIn('Comparaison indisponible',content)
            self.assertNotIn('0/0',content)
            page.locator('.measurement-exclusions > summary').click()
            self.assertIn('Lecture caméra à confirmer',page.locator('.measurement-exclusions').inner_text())
            self.assertTrue(page.locator('[data-measure-axis=length][data-measure-side=under]').is_disabled())
            browser.close()

    def test_legacy_measurement_report_keeps_details_and_requires_regeneration(self):
        from playwright.sync_api import sync_playwright
        frames=phased_samples()
        analysis=deepcopy(analyze_measurements(frames))
        for sample in analysis['samples']:
            sample.pop('display_frame_index',None)
            sample.pop('display_line',None)
        incidents=build_diagnostics(frames,[])
        output=ROOT/'build'/'report-validation'
        output.mkdir(parents=True,exist_ok=True)
        with patch('Models.diagnostic_report.analyze_measurements',return_value=analysis):
            report=write_diagnostic_report(incidents,output,frames,source_name='ANCIEN RAPPORT FICTIF')
        bridge=ReportBridge()
        try:
            with sync_playwright() as playwright:
                browser=playwright.chromium.launch(channel='msedge',headless=True)
                page=browser.new_page()
                page.goto(bridge.register(report))
                page.locator('[data-connected="true"]').wait_for()
                page.locator('[data-measure-axis=length][data-measure-side=under]').click()
                panel=page.locator('.measurement-reference-list')
                panel.get_by_role('button',name='DEMO-0',exact=True).click()
                self.assertIn('régénérer',page.get_by_role('status').inner_text())
                self.assertIn('93 mm',panel.inner_text())
                self.assertTrue(panel.locator('.reference-proofs [data-navigate]').is_disabled())
                self.assertTrue(bridge.commands.empty())
                browser.close()
        finally:
            bridge.close()

    def _open_reference(self,page,panel,barcode,bridge=None,keyboard=False):
        received=[]
        if bridge:
            def navigate():
                target,done,result=bridge.commands.get(timeout=10)
                received.append(target)
                result.update(ok=True,line=target['line'])
                done.set()
            thread=threading.Thread(target=navigate)
            thread.start()
        button=panel.get_by_role('button',name=barcode,exact=True)
        if keyboard:
            button.focus()
            page.keyboard.press('Enter')
        else:
            button.click()
        if bridge:
            page.get_by_role('status').filter(has_text='positionné').wait_for()
            thread.join(5)
            self.assertEqual(len(received),1)
            return received[0]

    def test_guided_report_hierarchy_keyboard_and_complete_box_details(self):
        from playwright.sync_api import sync_playwright
        frames=phased_samples()
        incidents=build_diagnostics(frames,[])
        incidents.extend(DiagnosticIncident(title=f'PROBLEME FICTIF {i}',code=f'FICTIF-{i}',belt='T2',
            severity='error',count=1,first_line=1,last_line=1,event_lines=[1]) for i in range(5))
        output=ROOT/'build'/'report-validation'
        output.mkdir(parents=True,exist_ok=True)
        report=write_diagnostic_report(incidents,output,frames,source_name='LECTURE GUIDEE FICTIVE')
        fallback=output/'secours-guide.html'
        fallback.write_text(build_diagnostic_report_html(incidents,frames),encoding='utf-8')
        bridge=ReportBridge()
        try:
            with sync_playwright() as playwright:
                browser=playwright.chromium.launch(channel='msedge',headless=True)
                page=browser.new_page(viewport={'width':1440,'height':1080})
                for url in (bridge.register(report),fallback.as_uri()):
                    local=url.startswith('http:')
                    page.goto(url)
                    if local:page.locator('[data-connected="true"]').wait_for()
                    self.assertEqual(page.locator('[data-priority]').count(),3)
                    self.assertEqual(page.locator('.axis-grid > .axis').count(),3)
                    self.assertNotIn('Décalage moyen',page.locator('.axis-grid').inner_text())
                    self.assertFalse(page.locator('.measurement-exclusions').evaluate('(node)=>node.open'))
                    page.get_by_role('button',name='Exporter PDF').focus()
                    page.keyboard.press('Tab')
                    if page.locator('a.good-box-counter').count():
                        self.assertTrue(page.evaluate('document.activeElement.matches("a.good-box-counter")'))
                        page.keyboard.press('Tab')
                    self.assertTrue(page.evaluate('document.activeElement.hasAttribute("data-priority")'))
                    page.keyboard.press('Enter')
                    self.assertTrue(page.locator('details[data-group][open]').count())
                    page.locator('[data-measure-axis=length][data-measure-side=under]').click()
                    panel=page.locator('.measurement-reference-list')
                    target=self._open_reference(page,panel,'DEMO-0',bridge if local else None,keyboard=True)
                    self.assertEqual(page.locator('.measure-details').count(),0)
                    self.assertEqual(panel.locator('.reference-proofs .box-measurements tbody > tr').count(),3)
                    for value in ('93 mm','102 mm','64 mm','60 mm','30 mm','09:00:04'):
                        self.assertIn(value,panel.inner_text())
                    self.assertNotIn('ETAPE FICTIVE',panel.inner_text())
                    if local:self.assertEqual((target['frame_index'],target['line']),(3,4))
                    for width in (1920,1280,850,390):
                        page.set_viewport_size({'width':width,'height':1080})
                        self.assertTrue(page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                    page.screenshot(path=str(output/'rapport-guide-mobile.png'),full_page=True)
                    page.set_viewport_size({'width':1440,'height':1080})
                    page.screenshot(path=str(output/'rapport-guide-detail.png'),full_page=True)
                browser.close()
        finally:
            bridge.close()

    def test_reference_clicks_all_axes_sides_missing_sources_and_closed_viewer(self):
        from playwright.sync_api import sync_playwright
        import pypdfium2 as pdfium
        frames=samples(13,0)
        fields={'length':'measured_t4_length_mm','width':'measured_t5_width_mm','height':'measured_t5_height_mm'}
        expected_lines={}
        for i,(axis,side,delta) in enumerate((axis,side,delta*sign)
                for axis in fields for side,sign in (('under',-1),('over',1)) for delta in (4,5)):
            frame=frames[i]
            box=frame.boxes_on_T5[0]
            barcode=f'{axis}-{side}'
            box.barcode=box.identified_barcode=box.bdd_reference=barcode
            setattr(box,fields[axis],getattr(box,fields[axis])+delta)
            line=frame.line_num
            box.measured_t4_line=line
            box.measured_t5_line=line+1
            box.measured_height_line=line+2
            frame.line_num=line+2
            frame.raw_lines=[(line,'T4C FICTIF'),(line+1,'C9 FICTIF'),(line+2,'HAUTEUR FICTIVE')]
            if abs(delta)==5:expected_lines[barcode]=line+2
        missing=frames[-1].boxes_on_T5[0]
        missing.barcode=missing.identified_barcode=missing.bdd_reference='SOURCE-ABSENTE'
        missing.measured_t5_width_mm+=6
        missing.measured_t5_line=0
        output=ROOT/'build'/'report-validation'
        output.mkdir(parents=True,exist_ok=True)
        incidents=build_diagnostics(frames,[])
        report=write_diagnostic_report(incidents,output,frames,source_name='NAVIGATION FICTIVE')
        fallback=output/'secours-navigation.html'
        fallback.write_text(build_diagnostic_report_html(incidents,frames),encoding='utf-8')
        data=report.with_name(report.name.replace('diagnostic_report_','report_data_')).with_suffix('.json')
        shutil.copyfile(data,fallback.with_suffix('.json'))
        bridge=ReportBridge()
        try:
            with sync_playwright() as playwright:
                browser=playwright.chromium.launch(channel='msedge',headless=True)
                page=browser.new_page(viewport={'width':1440,'height':1080})
                for url in (bridge.register(report),bridge.register(fallback),fallback.as_uri()):
                    local=url.startswith('http:')
                    page.goto(url)
                    if local:page.locator('[data-connected="true"]').wait_for()
                    for axis in fields:
                        for side in ('under','over'):
                            page.locator(f'[data-measure-axis={axis}][data-measure-side={side}]').click()
                            panel=page.locator('.measurement-reference-list')
                            barcode=f'{axis}-{side}'
                            target=self._open_reference(page,panel,barcode,bridge if local else None)
                            self.assertEqual(panel.locator('.reference-proofs > .sample').count(),2)
                            self.assertIn('4,0 mm',panel.inner_text())
                            if local:
                                self.assertEqual((target['axis'],target['line']),(axis,expected_lines[barcode]))
                            else:
                                self.assertTrue(panel.locator('[data-navigate]').first.is_disabled())
                                self.assertIn('détail reste consultable',page.get_by_role('status').inner_text())
                    page.locator('[data-measure-axis=width][data-measure-side=over]').click()
                    panel.get_by_role('button',name='SOURCE-ABSENTE',exact=True).click()
                    self.assertIn('État complet indisponible',page.get_by_role('status').inner_text())
                    self.assertTrue(panel.locator('.reference-proofs [data-navigate]').is_disabled())
                    self.assertTrue(bridge.commands.empty())
                    with page.expect_download() as download:
                        page.get_by_role('button',name='Exporter PDF').click()
                    pdf=output/'rapport-navigation.pdf'
                    download.value.save_as(pdf)
                    document=pdfium.PdfDocument(pdf)
                    pages=[p.get_textpage().get_text_range() for p in document]
                    contents=' '.join('\n'.join(pages).split())
                    for page_text in pages:
                        lines=[line.strip() for line in page_text.splitlines() if line.strip() and not line.startswith('TraceAlphaViewer')]
                        if lines:
                            self.assertNotIn('les 3 plus grands',lines[-1])
                    for text in ('> 3 mm','Mesures et présentation'):
                        self.assertIn(text,contents)
                    document.close()
                page.goto(bridge.register(report))
                page.locator('[data-connected="true"]').wait_for()
                page.locator('[data-measure-axis=length][data-measure-side=under]').click()
                bridge.close()
                page.locator('.measurement-reference-list').get_by_role('button',name='length-under',exact=True).click()
                page.get_by_role('status').filter(has_text='fermée').wait_for()
                self.assertEqual(page.locator('.reference-proofs > .sample').count(),2)
                self.assertTrue(page.locator('.reference-proofs [data-navigate]').first.is_disabled())
                browser.close()
        finally:
            bridge.close()

    def test_neighboring_good_measurements_and_bdd_variants_remain_visible(self):
        from playwright.sync_api import sync_playwright
        import pypdfium2 as pdfium
        frames=product_samples([
            ('PRODUIT-A',[-4,-4,-4,-4,-3,-3]),
            ('PRODUIT-A',[4,4,5,5],(60,30,120)),
            ('PRODUIT-B',[-4,-4,-3]),
            ('PRODUIT-C',[-3,-3]),
        ])
        output=ROOT/'build'/'report-validation'
        output.mkdir(parents=True,exist_ok=True)
        incidents=build_diagnostics(frames,[])
        report=write_diagnostic_report(incidents,output,frames,source_name='VARIANTES FICTIVES')
        fallback=output/'secours-variantes.html'
        fallback.write_text(build_diagnostic_report_html(incidents,frames),encoding='utf-8')
        bridge=ReportBridge()
        try:
            with sync_playwright() as playwright:
                browser=playwright.chromium.launch(channel='msedge',headless=True)
                page=browser.new_page(viewport={'width':1440,'height':1080})
                for url in (bridge.register(report),fallback.as_uri()):
                    local=url.startswith('http:')
                    page.goto(url)
                    page.locator('[data-measure-axis=length][data-measure-side=under]').click()
                    panel=page.locator('.measurement-reference-list')
                    self.assertIn('Plusieurs variantes BdD',panel.inner_text())
                    self._open_reference(page,panel,'PRODUIT-A',bridge if local else None)
                    observation=panel.locator('.product-observations')
                    observation.locator(':scope > summary').click()
                    for expected in ('variantes sont analysées séparément','100 × 60 × 30','120 × 60 × 30','6/6','0/4'):
                        self.assertIn(expected,observation.inner_text())
                    self.assertEqual(panel.locator('.reference-proofs > .sample').count(),4)
                    observation.locator('.comparison-examples > summary').click()
                    example=observation.locator('.sample').filter(has_text='-4,0 mm').first
                    self.assertTrue(example.is_visible())
                    if local:
                        received=[]
                        def navigate():
                            target,done,result=bridge.commands.get(timeout=10)
                            received.append(target)
                            result.update(ok=True,line=target['line'])
                            done.set()
                        thread=threading.Thread(target=navigate)
                        thread.start()
                        page.wait_for_function("!document.querySelector('.comparison-examples [data-navigate]').disabled")
                        example.locator('[data-navigate]').click()
                        page.get_by_role('status').filter(has_text='positionné').wait_for()
                        thread.join(5)
                        self.assertEqual(received[0]['line'],10)
                        self.assertEqual(received[0]['axis'],'length')
                    else:
                        self.assertTrue(example.locator('[data-navigate]').is_disabled())
                    with page.expect_download() as download:
                        page.get_by_role('button',name='Exporter PDF').click()
                    pdf_path=output/'rapport-variantes.pdf'
                    download.value.save_as(pdf_path)
                    document=pdfium.PdfDocument(pdf_path)
                    pages=[p.get_textpage().get_text_range() for p in document]
                    contents=' '.join('\n'.join(pages).split())
                    for page_text in pages:
                        lines=[line.strip() for line in page_text.splitlines() if line.strip() and not line.startswith('TraceAlphaViewer')]
                        if lines:
                            self.assertNotIn('les 3 plus grands',lines[-1])
                    for expected in ('PRODUIT-A','Produits à contrôler en priorité','Mesures et présentation'):
                        self.assertIn(expected,contents)
                    document.close()
                browser.close()
        finally:
            bridge.close()

    def test_repeated_offsets_visible_in_closed_cards_fallback_and_pdf(self):
        from playwright.sync_api import sync_playwright
        import pypdfium2 as pdfium
        output = ROOT / 'build' / 'report-validation'
        output.mkdir(parents=True,exist_ok=True)
        frames = recurring_samples()
        incidents = build_diagnostics(frames,[])
        report = write_diagnostic_report(incidents,output,frames,source_name='DECALAGES FICTIFS')
        fallback = output / 'secours-decalages.html'
        fallback.write_text(build_diagnostic_report_html(incidents,frames),encoding='utf-8')
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel='msedge',headless=True)
            page = browser.new_page(viewport={'width':1440,'height':1080})
            for path in (report,fallback):
                page.goto(path.as_uri())
                axis = page.locator('[data-axis=length]')
                self.assertEqual(axis.locator('.measure-details').count(),0)
                self.assertTrue(axis.locator('.measurement-distribution').is_visible())
                distribution = axis.locator('.measurement-distribution')
                self.assertEqual(distribution.locator('tbody tr').count(),4)
                self.assertIn('80',distribution.inner_text())
                self.assertIn('0,0 mm',distribution.inner_text())
                card = page.locator('details[data-group]').first
                self.assertTrue(card.locator('.group-body .group-recurrence').is_visible())
                self.assertIn('boîtes en défaut',card.locator('.group-body .group-recurrence').inner_text())
                self.assertIn('18',card.locator('.group-body .group-recurrence').inner_text())
                self.assertNotIn('aucun decalage regulier',page.locator('main').inner_text())
                with page.expect_download() as download:
                    page.get_by_role('button',name='Exporter PDF').click()
                pdf_path = output / 'rapport-decalages.pdf'
                download.value.save_as(pdf_path)
                document = pdfium.PdfDocument(pdf_path)
                contents = ' '.join('\n'.join(p.get_textpage().get_text_range() for p in document).split())
                for expected in ('Mesures et présentation','Hors tolérance / comparables','-20,0 mm','20 / 100'):
                    self.assertIn(expected,contents)
                document[0].render(scale=1.2).to_pil().save(output/'pdf-decalages-page-1.png')
                document.close()
            page.screenshot(path=str(output/'rapport-decalages.png'),full_page=True)
            browser.close()

    def test_reference_lists_sort_paging_details_and_axis_navigation(self):
        from playwright.sync_api import sync_playwright
        frames=samples(90)
        for i,frame in enumerate(frames):
            box=frame.boxes_on_T5[0]
            barcode='REF-MULTI' if i < 60 else f'REF-{i:03d}'
            box.barcode=box.identified_barcode=box.bdd_reference=barcode
            box.measured_t4_length_mm=95 if i==59 else 105 if i<60 else 106+i-60
            box.measured_t4t_length_mm=box.measured_t4_length_mm+2
            box.measured_t4_diff_mm=-2
        frames[0].boxes_on_T5[0].measured_t5_line=2
        frames[0].raw_lines.append((2,'MAJ FICTIVE largeur et hauteur'))
        output=ROOT/'build'/'report-validation'
        output.mkdir(parents=True,exist_ok=True)
        incidents=build_diagnostics(frames,[])
        report=write_diagnostic_report(incidents,output,frames,source_name='LISTES FICTIVES')
        fallback=output/'secours-listes.html'
        fallback.write_text(build_diagnostic_report_html(incidents,frames),encoding='utf-8')
        bridge=ReportBridge()
        try:
            with sync_playwright() as playwright:
                browser=playwright.chromium.launch(channel='msedge',headless=True)
                page=browser.new_page(viewport={'width':1440,'height':1080})
                for url in (bridge.register(report),fallback.as_uri()):
                    local=url.startswith('http:')
                    page.goto(url)
                    page.locator('[data-measure-axis=length][data-measure-side=over]').click()
                    panel=page.locator('.measurement-reference-list')
                    self.assertEqual(panel.locator('tbody tr').count(),25)
                    self.assertIn('REF-089',panel.locator('tbody tr').first.inner_text())
                    panel.get_by_role('button',name='Suivants').click()
                    self.assertEqual(panel.locator('tbody tr').count(),6)
                    self._open_reference(page,panel,'REF-MULTI',bridge if local else None)
                    proofs=panel.locator('.reference-proofs > .sample')
                    self.assertEqual(proofs.count(),25)
                    proofs.first.locator('.sample-technical > summary').click()
                    self.assertIn('T4T (complément)',proofs.first.inner_text())
                    self.assertIn('Répétitions et variantes de ce produit',panel.locator('.product-observations').inner_text())
                    panel.get_by_role('button',name='Suivants').click()
                    self.assertEqual(proofs.count(),25)
                    panel.get_by_role('button',name='Suivants').click()
                    self.assertEqual(proofs.count(),9)
                    if local:
                        panel.get_by_role('button',name='Précédents').click()
                        panel.get_by_role('button',name='Précédents').click()
                        received=[]
                        def navigate():
                            target,done,result=bridge.commands.get(timeout=10)
                            received.append(target)
                            result.update(ok=True,line=target['line'])
                            done.set()
                        thread=threading.Thread(target=navigate)
                        thread.start()
                        page.wait_for_function("!document.querySelector('.reference-proofs [data-navigate]').disabled")
                        proofs.locator('[data-navigate]').first.click()
                        page.get_by_role('status').filter(has_text='positionné').wait_for()
                        thread.join(5)
                        self.assertEqual(received[0]['line'],175)
                        self.assertEqual(received[0]['axis'],'length')
                    else:
                        self.assertTrue(proofs.locator('[data-navigate]').first.is_disabled())
                    page.locator('[data-measure-axis=length][data-measure-side=under]').click()
                    self.assertEqual(panel.locator('tbody tr').count(),1)
                    panel.locator('.rare-products > summary').click()
                    self.assertIn('REF-MULTI',panel.inner_text())
                    if not local:
                        import pypdfium2 as pdfium
                        with page.expect_download() as download:
                            page.get_by_role('button',name='Exporter PDF').click()
                        pdf_path=output/'rapport-listes.pdf'
                        download.value.save_as(pdf_path)
                        document=pdfium.PdfDocument(pdf_path)
                        contents='\n'.join(p.get_textpage().get_text_range() for p in document)
                        for expected in ('REF-089','REF-MULTI','Produits à contrôler en priorité','Mesures et présentation'):
                            self.assertIn(expected,contents)
                        document[0].render(scale=1.2).to_pil().save(output/'pdf-listes-page-1.png')
                        document.close()
                    for width in (1920,1280,850):
                        page.set_viewport_size({'width':width,'height':1080})
                        self.assertTrue(page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                    page.screenshot(path=str(output/'rapport-listes.png'),full_page=True)
                browser.close()
        finally:
            bridge.close()

    def test_signed_ranges_counts_and_plain_explanations_visible(self):
        from playwright.sync_api import sync_playwright
        import pypdfium2 as pdfium
        output = ROOT / 'build' / 'report-validation'
        output.mkdir(parents=True,exist_ok=True)
        frames = samples(5,0)
        for frame,delta in zip(frames,(6,-4,9,2,-2)):
            frame.boxes_on_T5[0].measured_t4_length_mm += delta
        incidents = build_diagnostics(frames,[])
        incidents.append(DiagnosticIncident(title='T2 eT:-88 - Err: boite deja C4',code='-88',belt='T2',
            severity='warning',count=1,first_line=1,last_line=1,event_lines=[1]))
        report = write_diagnostic_report(incidents,output,frames,source_name='ECARTS FICTIFS')
        fallback = output / 'secours-ecarts.html'
        fallback.write_text(build_diagnostic_report_html(incidents,frames),encoding='utf-8')
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel='msedge',headless=True)
            page = browser.new_page(viewport={'width':1440,'height':1080})
            for path in (report,fallback):
                page.goto(path.as_uri())
                axis = page.locator('[data-open=measurements] [data-axis=length]')
                axis.wait_for(state='visible')
                text = axis.inner_text()
                for expected in ('3 bo'+'\u00eetes hors tol\u00e9rance','sur 5 comparables','-4,0','+9,0'):
                    self.assertIn(expected,text)
                self.assertEqual(axis.locator('.measure-details').count(),0)
                self.assertIn('0 boîtes hors tolérance',page.locator('[data-open=measurements] [data-axis=width]').inner_text())
                page.locator('[data-diagnostic-select]').filter(has_text='T2 eT:-88').click()
                card = page.locator('.diagnostic-pane details.group')
                self.assertTrue(card.locator('.group-body .plain-explanation').is_visible())
                self.assertIn('capteur C4',card.locator('.group-body .plain-explanation').inner_text())
                self.assertIn('À vérifier en premier',page.locator('main').inner_text())
                pdf_path = output / 'rapport-ecarts.pdf'
                with page.expect_download() as download:
                    page.get_by_role('button',name='Exporter PDF').click()
                download.value.save_as(pdf_path)
                document = pdfium.PdfDocument(pdf_path)
                contents = '\n'.join(p.get_textpage().get_text_range() for p in document)
                self.assertNotIn('Statistiques et explications',contents)
                for expected in ('-4,0','+9,0','Hors tolérance / comparables','capteur C4'):
                    self.assertIn(expected,contents)
                document[0].render(scale=1.4).to_pil().save(output / 'pdf-ecarts-page-1.png')
                document.close()
            page.screenshot(path=str(output / 'rapport-ecarts.png'),full_page=True)
            browser.close()

    def test_react_fallback_navigation_pagination_and_pdf(self):
        from playwright.sync_api import sync_playwright
        import pypdfium2 as pdfium
        output = ROOT / 'build' / 'report-validation'
        output.mkdir(parents=True, exist_ok=True)
        frames = samples()
        incidents = build_diagnostics(frames, [])
        report = write_diagnostic_report(incidents, output, frames, source_name='DEMONSTRATION FICTIVE')
        fallback = output / 'secours.html'
        fallback.write_text(build_diagnostic_report_html(incidents, frames), encoding='utf-8')
        bridge = ReportBridge()
        try:
            url = bridge.register(report)
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(channel='msedge', headless=True)
                page = browser.new_page(viewport={'width': 1440, 'height': 1080})
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto(url)
                page.get_by_role('heading', name='Rapport d’analyse Alpha').wait_for()
                button = page.locator('[data-navigate]').first
                page.wait_for_function("!document.querySelector('[data-navigate]').disabled")
                received = []
                def navigate():
                    target, done, result = bridge.commands.get(timeout=10)
                    received.append(target)
                    result.update(ok=True, line=target['line'])
                    done.set()
                thread = threading.Thread(target=navigate)
                thread.start()
                button.click()
                page.get_by_role('status').filter(has_text='positionné').wait_for()
                thread.join(5)
                self.assertEqual(received[0]['line'], 103)
                self.assertEqual(page.locator('.evidence .sample').count(), 3)
                page.get_by_role('button', name='Voir les 35 exemples').click()
                self.assertEqual(page.locator('.evidence .sample').count(), 25)
                page.get_by_role('button', name='Suivants').click()
                self.assertEqual(page.locator('.evidence .sample').count(), 10)
                self.assertEqual(page.locator('.diagnostic-list').get_by_role('searchbox').count(), 0)
                with page.expect_download() as download:
                    page.get_by_role('button', name='Exporter PDF').click()
                pdf_path = output / 'rapport.pdf'
                download.value.save_as(pdf_path)
                document = pdfium.PdfDocument(pdf_path)
                contents = '\n'.join(p.get_textpage().get_text_range() for p in document)
                self.assertIn('35', contents)
                self.assertIn('5,0', contents)
                self.assertIn('calibrage', contents)
                document[0].render(scale=1.4).to_pil().save(output / 'pdf-page-1.png')
                document[len(document)-1].render(scale=1.4).to_pil().save(output / 'pdf-derniere-page.png')
                document.close()
                page.locator('[data-open=measurements]').evaluate('(node) => node.open = true')
                page.screenshot(path=str(output / 'rapport-react.png'), full_page=True)
                for width in (1920, 1280, 850):
                    page.set_viewport_size({'width':width,'height':1080})
                    self.assertTrue(page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                bridge.close()
                page.locator('details[data-group]').first.evaluate('(node) => node.open = true')
                page.locator('[data-navigate]').first.click()
                page.get_by_role('status').filter(has_text='fermée').wait_for()
                page.goto(report.as_uri())
                page.get_by_role('heading',name='Rapport d’analyse Alpha').wait_for()
                page.goto(fallback.as_uri())
                page.get_by_role('heading', name='Rapport d’analyse Alpha').wait_for()
                self.assertTrue(page.locator('[data-navigate]').first.is_disabled())
                page.locator('[data-open=measurements]').evaluate('(node) => node.open = true')
                self.assertIn('35', page.locator('[data-open=measurements]').inner_text())
                self.assertFalse(errors, errors)
                browser.close()
        finally:
            bridge.close()


if __name__ == '__main__':
    unittest.main(verbosity=2)
