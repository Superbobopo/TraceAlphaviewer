"""Contrôle la lecture facultative d'une copie de base Alpha, sur données fictives."""
from datetime import datetime, timedelta
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'TraceAlphaViewer'))
from Models import alpha_database as base
from Models import alpha_enrichment as enrichment
from Models.diagnostic import DiagnosticIncident
from Models.diagnostic_report import build_diagnostic_report_html, build_report_payload, write_diagnostic_report
from Models.report_bridge import ReportBridge

NAME = 'BASEALPHA_#2025.900.MDB'
DAY = datetime(2026, 3, 10, 9)
TRACE = (
    '* 10|09:00:00.0 ### OUVERTURE DE LA TRACE ### le 10/03/2026\n'
    f'  10|09:00:00.1 C:\\APOTEKA\\{NAME} C:\\APOTEKA\\BASEFIC900FICTIVE.MDB\n'
    '  10|09:01:00.0 CB1: ajout Hist_LectCB (lecture n°50 boite n°40 1code(s) lu(s))\n'
    "  10|09:01:05.0  -ajoute cette boite (id:900 3400000000001) à la liste des boites valides (TypeLiv:'RP')\n"
    "  10|09:01:06.0  -ajoute cette boite (id:901 3400000000001) à la liste des boites valides (TypeLiv:'RP')\n"
    '  10|09:02:00.0 création IdErreur=70 pour erreur:203 réf:ALPHA-INC-001\n'
    '  10|09:03:00.0 HOST IDboite(s) envoyée(s): 900 901\n'
    '  10|09:04:00.0 idCB1: Pas de réponse sur lecture version du lecteur (5000ms)\n'
    '  10|09:10:00.0 fin\n')


def stamp(moment):
    return moment.isoformat(timespec='seconds')


def read(moment, number, camera, reader='1', box=None):
    return {'DateLecture': stamp(moment), 'ID_Lecture': str(number), 'ID_Boite': str(box or number - 10),
            'NumLecteur': reader, 'NumCamera': camera}


def error(moment, code, message='', number=0, index=0, label='', initial='', reference=''):
    return {'DateErreur': stamp(moment), 'ID_erreur': str(number), 'CodeErreur': code, 'Msg': message,
            'IndexBoite': str(index), 'Libelle': label, 'RefInitial': initial, 'Ref': reference}


def box(moment, number, message, reference='3400000000001', kind='RP'):
    return {'DateInsersion': stamp(moment), 'Id_Boite': str(number), 'Ref': reference, 'Libelle': 'FICTIF',
            'NumBL': '77', 'TypeLivraison': kind, 'MsgHost': message}


def mode(reader, value):
    return {'CodeVariable': f'Lecteur{reader}.TypeCodeLuAutorise', 'Valeur': value, 'DateModif': stamp(DAY)}


def sample_tables():
    return {
        'ALPHA_Histo_LectCB': [read(DAY + timedelta(minutes=1), 50, '1'),
                               read(DAY + timedelta(minutes=1), 50, '1')],
        'ALPHA_ListeErreurs': [error(DAY + timedelta(minutes=2), '203', '/noCB1/noCB2', 70),
                               *(error(DAY + timedelta(minutes=4), '23', "Défaut CB1, pas de réponse sur 'V' ")
                                 for _ in range(3))],
        'ALPHA_Param': [mode('CB1', '1'), mode('CB2', '1'), {'CodeVariable': 'Smtp.Password', 'Valeur': 'fictif'}],
        'ALPHA_BoitesValidesRecues': [box(DAY + timedelta(minutes=1, seconds=5), 900, '01-00-refus HOST'),
                                      box(DAY + timedelta(minutes=1, seconds=6), 901, '00-00-accepté HOST')],
    }


def incident(code, belt='', count=1):
    return DiagnosticIncident(severity='warning', title=code, belt=belt, code=code, first_line=6, last_line=6,
                              start_time=0, end_time=0, start_time_str='', end_time_str='', count=count,
                              summary='', symptom='', checks=['Contrôle fictif.'], event_lines=[6])


def fake_reader(tables):
    def run(copy, output):
        for name, rows in tables.items():
            columns = base._TABLES[name]
            lines = ['\t'.join(columns), *('\t'.join(row.get(key, '') for key in columns) for row in rows)]
            (output / f'{name}.tsv').write_text('\n'.join(lines) + '\n', encoding='utf-8', newline='\n')
        return 0
    return run


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.trace = self.root / 'TracAlpha1_001.old'
        self.trace.write_text(TRACE, encoding='latin-1')
        self.identity = {'alpha_database': NAME, 'pharmacy': 'Fictive'}
        self.sources = [{'filepath': str(self.trace), 'name': self.trace.name, 'identity': self.identity}]

    def test_only_the_declared_database_is_found(self):
        self.assertIsNone(base.find_database(self.sources))
        (self.root / 'BASEALPHA_#2025.901.MDB').write_bytes(b'autre')
        self.assertIsNone(base.find_database(self.sources))
        wanted = self.root / NAME.lower()
        wanted.write_bytes(b'base')
        self.assertEqual(base.find_database(self.sources), wanted)
        self.assertIsNone(base.find_database([dict(self.sources[0], identity=None)]))

    def test_original_is_only_copied_and_nothing_remains(self):
        source, work = self.root / NAME, self.root / 'travail'
        source.write_bytes(b'octets fictifs')
        work.mkdir()
        before = source.read_bytes(), source.stat().st_mtime_ns
        opened = []

        def reader(copy, output):
            opened.append(copy)
            self.assertEqual(copy.read_bytes(), before[0])
            return fake_reader(sample_tables())(copy, output)

        with patch.object(base, '_run_reader', reader):
            result = base.read_database(source, work, self.sources)
        self.assertNotIn('error', result)
        self.assertNotIn(source, opened)
        with patch.object(base, '_run_reader', side_effect=OSError('panne fictive')):
            self.assertEqual(base.read_database(source, work)['error'], 'panne fictive')
        with patch.object(base, '_run_reader', return_value=0):
            self.assertIn('Aucune table', base.read_database(source, work)['error'])
        self.assertEqual((source.read_bytes(), source.stat().st_mtime_ns), before)
        self.assertEqual(list(work.iterdir()), [])

    def summary(self, tables=None):
        return dict(base.summarize(tables or sample_tables(), self.sources), name=NAME)

    def test_only_the_trace_period_is_kept(self):
        tables = sample_tables()
        for shift in (-3, 2):
            moment = DAY + timedelta(days=shift)
            tables['ALPHA_ListeErreurs'].append(error(moment, '206', 'autre jour'))
            tables['ALPHA_Histo_LectCB'].append(read(moment, 500 + shift, '1'))
            tables['ALPHA_BoitesValidesRecues'].append(box(moment, 950 + shift, '01-00-refus HOST'))
        result = self.summary(tables)
        self.assertEqual({code: len(events) for code, events in result['errors'].items()}, {'203': 1, '23': 3})
        self.assertEqual((result['read'], result['unread'], result['host']['accepted']), (1, 1, 1))
        self.assertEqual([row['box'] for row in result['host']['refused']], ['900'])
        self.assertEqual([(day['day'], day['traced']) for day in result['days']],
                         [('2026-03-07', False), ('2026-03-10', True), ('2026-03-12', False)])
        # L'erreur s'ouvre sur sa ligne : numéro d'erreur, sinon message à la même heure.
        self.assertEqual([result['errors'][code][0]['line'] for code in ('203', '23')], [6, 8])

    def test_other_period_is_reported_without_facts(self):
        result = self.summary({'ALPHA_ListeErreurs': [error(DAY - timedelta(days=9), '203', '', 70)]})
        self.assertFalse(result['covered'])
        self.assertNotIn('errors', result)
        payload = build_report_payload([], alpha_database=result)
        self.assertEqual(payload['groups'], [])
        self.assertFalse(payload['alpha_database']['covered'])

    def test_mute_camera_needs_enough_expected_reads(self):
        index = base.TraceIndex([])
        index.periods = [(DAY, DAY + timedelta(days=2))]
        rows = [(DAY + timedelta(minutes=number), read(DAY, number + 100, '1' if number % 2 else '2')) for number in range(100)]
        rows += [(DAY + timedelta(days=1, minutes=number), read(DAY, number + 300, '1')) for number in range(40)]
        later = DAY + timedelta(days=3)

        def mute(selected):
            return {(item['reader'], item['camera']): item['mute'] for item in base._cameras(selected, index)[0]}

        found = mute(rows)
        self.assertIn('Sa part habituelle', found['CB1', '2'])
        self.assertEqual(found['CB1', '1'], '')
        self.assertIn('Aucune lecture', found['CB2', '3'])
        self.assertFalse(mute(rows[:110])['CB1', '2'])
        # Une reprise après la fin des traces est dite, sans effacer la panne observée.
        self.assertIn('lit de nouveau', mute([*rows, (later, read(later, 900, '2'))])['CB1', '2'])
        self.assertEqual(base._cameras([(DAY, read(DAY, 1, '1'))] * 2, index)[0][0]['count'], 1)

    def test_known_scenario_is_completed_and_missing_one_created(self):
        tables = sample_tables()
        tables['ALPHA_ListeErreurs'] += [
            error(DAY + timedelta(minutes=5), '206', 'Dim.', 0, 910, 'PRODUIT FICTIF', '3400000000009', 'ALPHA-INC-002'),
            error(DAY + timedelta(minutes=6), '201', "plusieurs réf.'3400000000001' '3400000000002'", 0, 911),
            error(DAY + timedelta(minutes=7), '777', 'message inconnu', 0, 912)]
        groups = {group['code']: group for group in build_report_payload(
            [incident('T5_WIDTH', 'T5')], alpha_database=self.summary(tables))['groups']}
        self.assertEqual(groups['T5_WIDTH']['base_lines'], ['1 boîte aux dimensions incohérentes (code 206).',
                                                            'Produits concernés : PRODUIT FICTIF (1).'])
        self.assertNotIn('DIMENSIONS_REFUSED', groups)
        self.assertEqual(groups['MULTIPLE_CODES']['metric'], '1 boîte avec plusieurs codes différents (code 201)')
        self.assertIn('3400000000001 et 3400000000002', groups['MULTIPLE_CODES']['base_lines'][0])
        self.assertEqual(groups['BASE-777']['title'], 'Alpha — message inconnu')
        self.assertEqual((groups['READER_SILENT']['occurrence_count'], groups['HOST_REFUSED']['occurrence_count']), (3, 1))
        # Les anciens blocs séparés et le contenu brut de la base ne sont plus exportés.
        exported = build_report_payload([], alpha_database=self.summary(tables))['alpha_database']
        self.assertFalse({'errors', 'history', 'host', 'findings', 'parameters'} & set(exported))

    def test_reading_mode_must_be_datamatrix_only(self):
        payload = build_report_payload([], alpha_database=self.summary())
        self.assertTrue(payload['alpha_database']['mode_ok'])
        self.assertNotIn(enrichment.CAMERA_SETTING, {group['code'] for group in payload['groups']})
        tables = sample_tables()
        tables['ALPHA_Param'][1] = mode('CB2', '*')
        payload = build_report_payload([], alpha_database=self.summary(tables))
        self.assertFalse(payload['alpha_database']['mode_ok'])
        group = next(group for group in payload['groups'] if group['code'] == enrichment.CAMERA_SETTING)
        self.assertIn('CB2 réglé sur « * »', group['metric'])
        self.assertEqual(group['field_severity'], 'warning')

    def test_rise_compares_the_trace_day_at_equal_volume(self):
        tables = sample_tables()
        for shift in range(1, 8):
            moment = DAY - timedelta(days=shift)
            tables['ALPHA_ListeErreurs'].append(error(moment, '206'))
            tables['ALPHA_Histo_LectCB'] += [read(moment, 1000 * shift + number, '1') for number in range(20)]
        tables['ALPHA_ListeErreurs'] += [error(DAY + timedelta(minutes=5), '206') for _ in range(12)]
        rises = build_report_payload([], alpha_database=self.summary(tables))['alpha_database']['rises']
        self.assertEqual([(rise['day'], rise['count'], rise['mean']) for rise in rises], [('2026-03-10', 12, 1.0)])
        # Douze fois plus de boîtes ce jour-là : ce n'est plus une hausse.
        tables['ALPHA_Histo_LectCB'] += [read(DAY + timedelta(minutes=5), 90000 + number, '1') for number in range(240)]
        self.assertEqual(build_report_payload([], alpha_database=self.summary(tables))['alpha_database']['rises'], [])

    def test_boxes_lost_on_t3_are_not_unread_boxes(self):
        tables = sample_tables()
        lost = 'boite sur T3 avant trsfEA/noCB2'
        for shift in range(1, 8):
            moment = DAY - timedelta(days=shift)
            tables['ALPHA_ListeErreurs'].append(error(moment, '203', lost, 0, 800 + shift))
            tables['ALPHA_Histo_LectCB'] += [read(moment, 1000 * shift + number, '1') for number in range(20)]
        tables['ALPHA_ListeErreurs'] += [error(DAY + timedelta(minutes=5), '203', lost, 0, 920 + number) for number in range(10)]
        tables['ALPHA_ListeErreurs'] += [
            error(DAY + timedelta(minutes=5), '203', 'boite retrouvée sur C5 après trsfT3-T4/noCB2', 0, 940),
            error(DAY + timedelta(minutes=6), '106', lost + '/suppr. car trop près', 0, 920),
            error(DAY + timedelta(minutes=6), '105', lost + '/suppr. boite abs. butée T5', 0, 950)]
        summary = self.summary(tables)
        # Une même boîte sous deux codes compte une fois ; ses erreurs T5 restent dans leur code.
        self.assertEqual({code: len(events) for code, events in summary['errors'].items()},
                         {'203': 1, '23': 3, base.T3_LOST_CODE: 12, '106': 1, '105': 1})
        self.assertEqual((summary['unread'], summary['lost_unread']), (1, 11))
        self.assertEqual([(day['unread'], day['lost']) for day in summary['days']][-2:], [(0, 1), (1, 12)])
        payload = build_report_payload([], alpha_database=summary)
        group = next(group for group in payload['groups'] if group['code'] == 'T3_LOST')
        self.assertEqual((group['occurrence_count'], group['field_severity']), (12, 'warning'))
        self.assertIn('En hausse le 10/03 : 12 contre 1 par jour en moyenne.', group['base_lines'])
        self.assertNotIn(base.T3_LOST_CODE, ' '.join(group['base_lines']))
        unread = next(group for group in payload['groups'] if group['code'] == 'BOXES_UNREAD')
        self.assertEqual(unread['occurrence_count'], 1)

    def test_silent_cb2_joins_the_reader_scenario(self):
        tables = sample_tables()
        tables['ALPHA_ListeErreurs'] += [error(DAY + timedelta(minutes=5), '24', "Défaut CB2, pas de réponse sur 'V' ")] * 2
        groups = {group['code']: group for group in build_report_payload([], alpha_database=self.summary(tables))['groups']}
        self.assertNotIn('BASE-24', groups)
        self.assertEqual(groups['READER_SILENT']['base_lines'][0],
                         '3 demandes sans réponse de CB1 (code 23) · 2 demandes sans réponse de CB2 (code 24).')

    def test_loops_of_other_days_only_give_a_comparison(self):
        tables = sample_tables()
        for shift, count in ((3, 6), (2, 4)):
            moment = DAY - timedelta(days=shift)
            tables['ALPHA_Histo_LectCB'].append(read(moment, 400 + shift, '1'))
            tables['ALPHA_ListeErreurs'] += [dict(error(moment, '206', 'Dim.', 0, 960 + number, 'FICTIF', '3400000000001'),
                                                  SNcode='SERIE00001') for number in range(count)]
        summary = self.summary(tables)
        self.assertEqual([(day['day'], day['loops']) for day in summary['days']],
                         [('2026-03-07', 1), ('2026-03-08', 0), ('2026-03-10', 0)])
        self.assertNotIn('BOX_LOOP', {group['code'] for group in build_report_payload([], alpha_database=summary)['groups']})
        self.assertEqual(enrichment._loop_text(summary['days']),
                         '1 boîte refusée en boucle sur les 3 jours de la base, 1 au plus le 07/03.')

    def test_box_notes_use_the_alpha_number(self):
        tables = sample_tables()
        tables['ALPHA_ListeErreurs'] += [error(DAY + timedelta(minutes=5), '106', '', 0, 900, 'PRODUIT FICTIF'),
                                         error(DAY + timedelta(minutes=5), '105', '', 0, 920),
                                         error(DAY + timedelta(minutes=6), '106', '', 0, 920)]
        notes = enrichment.box_notes(self.summary(tables), {901})
        # Un numéro porté par deux motifs différents reste sans précision.
        self.assertEqual(notes, {900: 'Base : trop proche d’une autre boîte · PRODUIT FICTIF',
                                 901: 'Refusée ensuite par le HOST'})
        samples = [{'line': 1, 'id_alpha': 900}, {'line': 2, 'box': 'IdA:901'}, {'line': 3, 'id_alpha': 902}]
        enrichment.annotate(samples, notes)
        self.assertEqual(['note' in sample for sample in samples], [True, True, False])

    def test_report_is_unchanged_without_database(self):
        plain = build_report_payload([incident('T5_WIDTH', 'T5')])
        self.assertNotIn('alpha_database', plain)
        self.assertNotIn('base_lines', plain['groups'][0])
        failed = build_report_payload([incident('T5_WIDTH', 'T5')], alpha_database={'name': NAME, 'error': 'Panne.'})
        self.assertEqual(failed.pop('alpha_database'), {'name': NAME, 'error': 'Panne.'})
        for payload in (plain, failed):
            payload.pop('generated_at')
        self.assertEqual(plain, failed)

    def test_bridge_opens_the_created_scenarios(self):
        bridge = ReportBridge()
        self.addCleanup(bridge.close)
        path = write_diagnostic_report([], output_dir=self.root / 'rapport', alpha_database=self.summary())
        examples = bridge.reports[bridge.register(path).split('/')[-2]]['examples']
        self.assertEqual({target['line'] for key, target in examples.items() if key.startswith('READER_SILENT')}, {8})

    def test_archive_keeps_the_database_beside_the_trace(self):
        from Models.trace_archive import extract_trace_archive
        archive = self.root / 'envoi.zip'
        with ZipFile(archive, 'w') as output:
            output.writestr('Alpha/TracAlpha1_001.old', TRACE.encode('latin-1'))
            output.writestr(f'Base/{NAME}', b'base fictive')
            output.writestr('Base/AUTRE.MDB', b'ignorer')
        trace = extract_trace_archive(archive, threading.Event(), destination=self.root / 'recu', sav=True)
        self.assertEqual(trace.name, 'TracAlpha1_001.old')
        found = base.find_database([dict(self.sources[0], filepath=str(trace))])
        self.assertEqual(found.read_bytes(), b'base fictive')
        self.assertEqual([item.name for item in found.parent.iterdir()], [NAME])

    def test_web_and_pdf(self):
        from playwright.sync_api import sync_playwright
        import pypdfium2 as pdfium
        tables = sample_tables()
        tables['ALPHA_ListeErreurs'].append(
            error(DAY + timedelta(minutes=5), '206', '', 0, 910, '<b>FICTIF</b>', '3400000000009'))
        tables['ALPHA_Histo_LectCB'].append(read(DAY - timedelta(days=1), 500, '1'))
        tables['ALPHA_ListeErreurs'].append(error(DAY + timedelta(minutes=5), '203', 'boite sur T3 avant trsfEA/noCB2', 0, 930))
        cases = {'absente': None, 'lue': self.summary(tables), 'illisible': {'name': NAME, 'error': 'Panne fictive.'}}
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel='msedge', headless=True)
            for label, content in cases.items():
                with self.subTest(label):
                    path = self.root / f'{label}.html'
                    payload = build_report_payload([incident('T5_WIDTH', 'T5')], alpha_database=content)
                    path.write_text(build_diagnostic_report_html([], payload=payload), encoding='utf-8')
                    page = browser.new_page(viewport={'width': 390, 'height': 900})
                    failures = []
                    page.on('pageerror', lambda exc: failures.append(str(exc)))
                    page.goto(path.as_uri())
                    self.assertEqual(page.locator('.alpha-database').count(), 0)
                    self.assertEqual(page.locator('.base-hint').count(), 0 if content is None else 1)
                    self.assertEqual(page.locator('.base-days').count(), 1 if label == 'lue' else 0)
                    with page.expect_download() as download:
                        page.locator('[data-pdf]').click()
                    with pdfium.PdfDocument(download.value.path()) as document:
                        text = ''.join(item.get_textpage().get_text_range() for item in document)
                    self.assertEqual('base de l\'Alpha' in text.replace('Base', 'base'), content is not None)
                    if label == 'lue':
                        self.assertIn('Lecteur de codes sans réponse', text)
                        self.assertIn('Boîtes perdues sur T3', page.locator('.base-facets').first.inner_text())
                        page.locator("[data-diagnostic-select^='T5_WIDTH']").click()
                        lines = page.locator('.base-lines')
                        self.assertIn('<b>FICTIF</b>', lines.inner_text())
                        self.assertEqual(lines.locator('b').count(), 0)
                        page.locator("[data-base-day='1']").first.hover()
                        self.assertIn('10/03 · 1 lues · 1 non lues · 1 perdues sur T3', page.locator('.base-readout').inner_text())
                        last = page.locator('.report-content > section').last
                        self.assertIn('base-days', last.get_attribute('class'))
                    elif label == 'illisible':
                        self.assertIn('Panne fictive.', page.locator('.base-hint').inner_text())
                    self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'), 390)
                    self.assertEqual(failures, [])
                    page.close()
            browser.close()

    def test_real_32_bit_driver_on_a_fictive_access_97_database(self):
        shell = Path(os.environ.get('SystemRoot', r'C:\Windows'), 'SysWOW64/WindowsPowerShell/v1.0/powershell.exe')
        if not shell.is_file():
            self.skipTest('PowerShell 32 bits absent')
        source = self.root / NAME
        script = self.root / 'creer.ps1'
        script.write_text(r'''param([string]$Path)
$ErrorActionPreference = 'Stop'
Add-Type -Namespace Odbc -Name Setup -MemberDefinition '[DllImport("odbccp32.dll", CharSet = CharSet.Unicode)] public static extern bool SQLConfigDataSourceW(IntPtr h, ushort r, string d, string a);'
if (-not [Odbc.Setup]::SQLConfigDataSourceW([IntPtr]::Zero, 1, 'Microsoft Access Driver (*.mdb)', "CREATE_DBV3=`"$Path`"`0")) { exit 3 }
$c = New-Object System.Data.Odbc.OdbcConnection("Driver={Microsoft Access Driver (*.mdb)};Dbq=$Path;")
$c.Open()
foreach ($sql in @(
    'CREATE TABLE ALPHA_Param (CodeVariable TEXT(50), Valeur TEXT(50), DateModif DATETIME)',
    "INSERT INTO ALPHA_Param VALUES ('LecteurCB1.TypeCodeLuAutorise', '1', #03/10/2026 09:00:00#)",
    'CREATE TABLE ALPHA_ListeErreurs (ID_erreur LONG, DateErreur DATETIME, CodeErreur LONG, Msg TEXT(100))',
    "INSERT INTO ALPHA_ListeErreurs VALUES (70, #03/10/2026 09:02:00#, 203, 'réf. fictive')")) {
    $q = $c.CreateCommand(); $q.CommandText = $sql; [void]$q.ExecuteNonQuery()
}
$c.Close()
''', encoding='utf-8-sig')
        created = subprocess.run([str(shell), '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File',
                                  str(script), '-Path', str(source)], capture_output=True, timeout=60,
                                 creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if created.returncode or not source.is_file():
            self.skipTest('Pilote Access 32 bits absent')
        before = source.read_bytes()
        work = self.root / 'travail'
        work.mkdir()
        result = base.read_database(source, work, self.sources)
        self.assertNotIn('error', result)
        self.assertEqual(result['missing'], ['ALPHA_Histo_LectCB', 'ALPHA_BoitesValidesRecues'])
        self.assertEqual([(event['message'], event['line']) for event in result['errors']['203']], [('réf. fictive', 6)])
        self.assertEqual(result['modes'], {'CB1': {'value': '1', 'date': '2026-03-10'}})
        self.assertEqual((source.read_bytes(), list(work.iterdir())), (before, []))


if __name__ == '__main__':
    unittest.main()
