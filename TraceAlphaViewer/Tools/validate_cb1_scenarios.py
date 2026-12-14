"""Régressions CB1 : plusieurs codes et disparition C4, tentatives distinctes."""
from pathlib import Path
import sys
import tempfile
import unittest
from copy import deepcopy
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'TraceAlphaViewer'))
from Models.camera_attempts import CB1Attempts, scenarios
from Models.alpha_storage import qualify_alpha_picks
from Models.diagnostic_report import build_report_payload, build_diagnostic_report_html
from Parser.trace_parser import parse_file
from Tools.validate_omega_analysis import log


def identify(reference='ALPHA-DIF-FICTIF', count=2):
    return ["idCB1: Lance l'identification CB (1) ...",
            'idCB1: WAIT-FIN-PHOTOS (1) C4:1',
            f'CB1: ajout Hist_LectCB (lecture n°1 boite n°1 {count}code(s) lu(s))',
            'idCB1: Plusieurs réf. diff. ont été identifiées en même temps',
            f'idCB1: --> Réf:{reference} lot: SN: DP:12/2099']


def finish(reference='ALPHA-DIF-FICTIF', identity=100):
    return [f"tEA-T3: demande le transfert de EA->T3 '{reference}' -unknow ...",
            'tEA-T3: le transfert (EA->T3) est terminé',
            f"tT3/T4: demande le transfert de T3->T4 '{reference}' -unknow ...",
            f"tT4*T5: Demande le transfert (physique) de la boite de T4 vers T5 '{reference}' -unknow ...",
            f"BdD: Création de la boite '{reference}' -unknow x=1000 (0x0x90) IdA:{identity}",
            f'-suppression de la boite ID:{identity} X1000 {reference}']


def vanished():
    return identify('ALPHA-INC-PREMIER',0)[:3] + [
        'idCB1: --> Réf:ALPHA-INC-PREMIER lot: SN: DP:12/2099',
        "tEA-T3: demande le transfert de EA->T3 'ALPHA-INC-PREMIER' -unknow ...",
        'tEA-T3: WAIT-FIN-TRSF C4:0 C5:0',
        'tEA-T3: ERREUR transfert EA->T3 -46',
        'T2: WAIT-FIN-TRSF C4:1']


def observations(rows):
    observer=CB1Attempts()
    for line,raw in enumerate(rows,1):observer.feed(line,raw,line)
    observer.finish()
    return [(kind,anchor,proofs,attempt) for attempt in observer.attempts
            for kind,anchor,proofs in scenarios(attempt)]


class CB1ScenarioTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)

    def analyze(self,rows,total=1,offset=0):
        path=log(self.root/'TracAlpha1.old',list(enumerate(rows)))
        return qualify_alpha_picks([dict(filepath=path,line_offset=offset)],total)

    def test_multiple_codes_refines_reason_without_changing_population(self):
        result=self.analyze(identify()+finish())
        self.assertEqual(result['total'],1)
        self.assertEqual(sum(result['reasons'].values()),1)
        details=result['details']['reference_unconfirmed']
        self.assertEqual(details['camera_multiple_cb1']['count'],1)
        sample=details['camera_multiple_cb1']['occurrences'][0]
        self.assertEqual(sample['id_alpha'],100)
        self.assertTrue(any('2 codes' in row['label'] for row in sample['proofs']))
        self.assertEqual(result['camera_scenarios']['camera_multiple_cb1']['count'],1)

    def test_accepted_pair_single_code_and_generic_unknown_are_not_multiple_rejections(self):
        for rows in (identify('3400000000001',2),identify('ALPHA-DET-AUTRE-MOTIF',2),identify(count=1),
                     [row for row in identify('ALPHA-INC-FICTIF') if 'Plusieurs' not in row]):
            self.assertEqual(observations(rows),[])

    def test_failed_transfer_and_later_multiple_read_have_separate_evidence(self):
        rows=vanished()+identify()+finish()
        found=observations(rows)
        self.assertEqual([row[0] for row in found],['camera_c4_disappearance','camera_multiple_cb1'])
        self.assertEqual(found[0][3]['reference'],'ALPHA-INC-PREMIER')
        self.assertLess(found[0][1][0],found[1][3]['start'][0])
        result=self.analyze(rows,offset=500)
        self.assertEqual(result['total'],1)
        self.assertEqual(sum(result['reasons'].values()),1)
        old=result['camera_scenarios']['camera_c4_disappearance']['occurrences'][0]
        new=result['camera_scenarios']['camera_multiple_cb1']['occurrences'][0]
        self.assertNotIn('id_alpha',old)
        self.assertEqual(new['id_alpha'],100)
        self.assertEqual(old['line'],old['source_line']+500)
        self.assertLess(max(proof['line'] for proof in old['proofs']),new['attempt_start_line'])

    def test_normal_transfer_sensor_return_and_incomplete_tail_are_not_disappearances(self):
        normal=vanished()[:6]+['tEA-T3: WAIT-FIN-TRSF C4:0 C5:1',
                              'tEA-T3: le transfert (EA->T3) est terminé']
        bounce=vanished()[:6]+['idCB1: IDENTIF-TERMINEE C4:1',vanished()[6]]
        for rows in (normal,bounce,vanished()[:6]):
            self.assertEqual(observations(rows),[])

    def test_new_attempt_without_history_does_not_inherit_the_previous_codes(self):
        rows=identify()+["idCB1: Lance l'identification CB (1) ...",
                         'idCB1: --> Réf:ALPHA-INC-SUIVANT']
        found=observations(rows)
        self.assertEqual(len(found),1)
        self.assertEqual(found[0][3]['reference'],'ALPHA-DIF-FICTIF')

    def test_file_boundaries_do_not_complete_a_disappearance_from_another_source(self):
        first=log(self.root/'premier.old',list(enumerate(vanished()[:6])))
        second=log(self.root/'second.old',list(enumerate(identify()+finish())))
        result=qualify_alpha_picks([dict(filepath=first),dict(filepath=second,line_offset=100)],1)
        self.assertNotIn('camera_c4_disappearance',result['camera_scenarios'])
        sample=result['camera_scenarios']['camera_multiple_cb1']['occurrences'][0]
        self.assertEqual(sample['file'],'second.old')
        self.assertTrue(all(row['line']>100 for row in sample['proofs']))

    def test_successful_retry_of_the_transfer_cancels_the_disappearance(self):
        rows=vanished()[:7]+["tEA-T3: demande le transfert de EA->T3 'ALPHA-INC-PREMIER' ...",
                             'tEA-T3: le transfert (EA->T3) est terminé']
        self.assertEqual(observations(rows),[])

    def test_unconfirmed_drop_without_transfer_needs_an_observed_boundary(self):
        rows=identify('ALPHA-INC-FICTIF',0)[:3]+['idCB1: DECODAGE-EN-COURS C4:0']
        self.assertEqual(observations(rows),[])
        self.assertEqual(observations(rows+['T2: Transfert de T2->EA terminé']),[])
        self.assertEqual(observations(rows+["idCB1: Lance l'identification CB (1) ..."])[0][0],
                         'camera_c4_disappearance')

    def test_scenario_proofs_are_navigable_and_old_payloads_remain_valid(self):
        path=log(self.root/'TracAlpha1.old',list(enumerate(vanished()+identify()+finish())))
        class Frames(list):
            source_metadata={'filepath':str(path)}
        frames=Frames(parse_file(str(path),min_dt=0.0))
        payload=build_report_payload([],frames)
        metric=payload['alpha_qualified_picks']
        for group in metric['camera_scenarios'].values():
            for sample in group['occurrences']:
                for proof in [sample,*sample['proofs']]:
                    self.assertTrue(proof['navigation_id'])
                    self.assertIn('L.',proof['source_label'])
        self.assertNotIn('Scénarios d’identification observés',build_diagnostic_report_html([],payload=payload))
        metric.pop('camera_scenarios')
        self.assertTrue(build_diagnostic_report_html([],payload=payload))

    def test_web_pdf_pagination_and_source_navigation(self):
        from playwright.sync_api import sync_playwright
        import pypdfium2 as pdfium
        from Models.diagnostic_report import write_diagnostic_report
        from Models.report_bridge import ReportBridge
        rows=vanished()+identify()+finish()+[
            'T2: Transfert de T2->EA terminé','idCB1: --> Réf:ALPHA-INC-FICTIF']
        path=log(self.root/'TracAlpha1.old',list(enumerate(rows)))
        class Frames(list):
            source_metadata={'filepath':str(path)}
        frames=Frames(parse_file(str(path),min_dt=0.0))
        payload=build_report_payload([],frames)
        output=self.root/'rapport';output.mkdir()
        with patch('Models.diagnostic_report.build_report_payload',return_value=payload):
            report=write_diagnostic_report([],output,frames)
        offline=output/'hors-ligne.html'
        offline.write_text(build_diagnostic_report_html([],payload=payload),encoding='utf8')
        bridge=ReportBridge()
        try:
            with sync_playwright() as playwright:
                browser=playwright.chromium.launch(channel='msedge',headless=True)
                page=browser.new_page();errors=[]
                page.on('pageerror',lambda error:errors.append(str(error)))
                def open_cb1():
                    self.assertEqual(page.get_by_role('heading',name='Scénarios d’identification observés').count(),0)
                    page.locator('button[data-pick-slice=without]').click()
                    section=page.locator('#bilan-prises-robot[data-pick-view=without]')
                    self.assertEqual(section.locator('[data-pick-section=without] b').inner_text(),'1')
                    group=section.locator('[data-alpha-detail=camera_unknown_cb1]')
                    group.locator(':scope > summary').click()
                    return group

                for url in (bridge.register(report),offline.as_uri()):
                    for width in (1440,390):
                        page.set_viewport_size(dict(width=width,height=1000))
                        page.goto(url)
                        section=open_cb1()
                        self.assertEqual(section.locator('.cb1-attempts + [data-alpha-list]').count(),1)
                        self.assertTrue(page.evaluate('document.documentElement.scrollWidth<=innerWidth'))
                        for key in ('camera_multiple_cb1','camera_c4_disappearance'):
                            detail=section.locator(f'[data-alpha-detail={key}]')
                            detail.locator('summary').click()
                            detail.locator('.robot-occurrence').first.wait_for()
                            self.assertEqual(detail.locator('.robot-occurrence').count(),1)
                            self.assertTrue(detail.locator('.robot-proof-steps').inner_text())
                        if url==offline.as_uri():
                            section.screenshot(path=str(ROOT/'build'/f'cb1-scenarios-{width}.png'))
                    with page.expect_download() as downloaded:page.locator('[data-pdf]').click()
                    with pdfium.PdfDocument(downloaded.value.path()) as document:
                        text='\n'.join(item.get_textpage().get_text_range() for item in document)
                    self.assertIn('Plusieurs codes lus sur CB1',text)
                    self.assertIn('Disparition de C4',text)
                    self.assertIn('Sans prise confirmée · UNKNOWN signalé par CB1',text)
                page.goto(bridge.register(report))
                page.locator('[data-connected=true]').wait_for()
                detail=open_cb1().locator('[data-open=camera-scenarios-camera_c4_disappearance]')
                detail.locator('summary').click()
                detail.get_by_role('button',name='Présence sur C4',exact=False).click()
                target,done,response=bridge.commands.get(timeout=5)
                expected=payload['alpha_qualified_picks']['camera_scenarios']['camera_c4_disappearance']['occurrences'][0]
                expected=next(row['line'] for row in expected['proofs'] if row['label']=='Présence sur C4')
                response.update(ok=True,line=target['line']);done.set()
                self.assertEqual((target['line'],target['source_line']),(expected,True))
                paginated=deepcopy(payload)
                group=paginated['alpha_qualified_picks']['camera_scenarios']['camera_multiple_cb1']
                group['occurrences']*=21;group['count']=21
                pages=output/'pages.html'
                pages.write_text(build_diagnostic_report_html([],payload=paginated),encoding='utf8')
                page.goto(pages.as_uri())
                detail=open_cb1().locator('[data-open=camera-scenarios-camera_multiple_cb1]')
                detail.locator('summary').click()
                detail.locator('.robot-occurrence').first.wait_for()
                self.assertEqual(detail.locator('.robot-occurrence').count(),20)
                detail.get_by_role('button',name='Suivantes').click()
                self.assertEqual(detail.locator('.robot-occurrence').count(),1)
                legacy=deepcopy(payload)
                legacy['alpha_qualified_picks'].pop('camera_scenarios')
                old=output/'ancien.html'
                old.write_text(build_diagnostic_report_html([],payload=legacy),encoding='utf8')
                page.goto(old.as_uri())
                self.assertEqual(open_cb1().locator('.cb1-attempts').count(),0)
                mixed=deepcopy(payload)
                mixed['before_robot_pick']['camera_scenarios']=mixed.pop('alpha_qualified_picks')['camera_scenarios']
                mixed['before_robot_pick']['details']['uncertain'].clear()
                mixed_path=output/'mixte.html'
                mixed_path.write_text(build_diagnostic_report_html([],payload=mixed),encoding='utf8')
                page.goto(mixed_path.as_uri())
                before=page.locator('#bilan-sans-prise')
                before.locator(':scope > summary').click()
                before.locator('[data-open=before-pick-uncertain] > summary').click()
                before.locator('[data-open=cb1-scenarios] > summary').click()
                detail=before.locator('[data-open=camera-scenarios-camera_c4_disappearance]')
                detail.locator('summary').click()
                detail.locator('.robot-occurrence').first.wait_for()
                self.assertEqual(detail.locator('.robot-occurrence').count(),1)
                self.assertFalse(errors,errors)
                browser.close()
        finally:bridge.close()


if __name__=='__main__':unittest.main(verbosity=2)
