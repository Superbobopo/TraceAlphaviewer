"""Controle les transitions du rapport sans ouvrir de navigateur."""
from pathlib import Path
from queue import Queue
from threading import Event
from types import SimpleNamespace, MethodType
from unittest.mock import Mock, patch
import sys
import unittest
import json

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Widgets.diagnostic_panel import DiagnosticPanel
from Models.frame_store import FrameStore
from Models.resource_policy import Resources, ResourceGovernor, GIB


class PreparationTests(unittest.TestCase):
    def test_real_worker_and_session_cleanup(self):
        from Models.loading_client import LoadingSession
        from Models.frame_store import write_frame_store
        from Models.state import MachineState
        from Models.diagnostic_report import build_report_payload, report_files_available
        governor = ResourceGovernor(probe=lambda: Resources(4 * GIB, GIB // 4, 2, True), monitor=False)
        self.assertEqual(governor.budget, 0)
        session = LoadingSession(resource_governor=governor)
        try:
            directory = session.directory / 'store'
            frames = [MachineState(line_num=1, timestamp_str='12:00:00')]
            write_frame_store(frames, directory)
            output = session.directory / 'prepared'
            task = session.start('report', store=str(directory), incidents=[],
                                 source_name='FICTIF', output_dir=str(output))
            result = None
            while True:
                kind, payload = task.results.get(timeout=30)
                if kind == 'result':
                    result = Path(payload)
                elif kind == 'error':
                    self.fail(payload)
                elif kind == 'done':
                    break
            self.assertTrue(report_files_available(result))
            data = next(output.glob('report_data_*.json'))
            actual = json.loads(data.read_text(encoding='utf-8'))
            with FrameStore(directory) as store:
                expected = build_report_payload([], frames=store, source_name='FICTIF')
            actual.pop('generated_at', None)
            expected.pop('generated_at', None)
            self.assertEqual(actual, json.loads(json.dumps(expected)))
        finally:
            session.close()
            self.assertTrue(session.cleaned.wait(10))
            self.assertIsNone(session.cleanup_error)
            self.assertFalse(session.directory.exists())

    def test_horodatage_repris_identique_a_la_lecture_complete(self):
        """Le préfixe d'une seconde est réutilisé sans changer jour, tick ni segment."""
        from Models import robot_trace
        opening = 'OUVERTURE DE LA TRACE le {}'
        lines = [
            ' 05|10:00:00.1 avant tout en-tête', opening.format('30/11/2026'), ' 30|10:00:00.1 a', ' 30|10:00:00.1 b',
            ' 30|10:00:00.9 c', 'sans horodatage', ' 30|10:00:00.² chiffre refusé', ' 30|10:00:00.', ' 30|10:00:00.3 d',
            # Le jour change entre deux lignes de même préfixe.
            opening.format('01/12/2026'), ' 30|10:00:00.4 e', 'suite', opening.format('32/13/2026'), ' 30|10:00:00.5 f',
            opening.format('30/11/2026'), ' 30|23:59:59.9 g', '* 01|00:00:00.0 h', '* 01|00:00:00.7 i',
            '* 01|00:00:00.7 @relayé', '* 01|00:00:00.8 UDP relayé', '* 01|00:00:01.0 OMEGA:relayé', '* 01|00:00:01.2 j',
            '* 01|00:00:01.3 version logiciel VBalpha: 1', '* 01|00:00:01.4 k', ' 01|00:00:01.4 l',
            '* 01|00:00:01.5 FERMETURE DE LA TRACE', '* 01|00:00:01.6 m', '* 04|00:00:01.6 n', '* 02|00:00:01.6 o']

        def complete(native_only, exceptions):
            """Lecture de référence : chaque horodatage est relu, sans préfixe mémorisé."""
            class Forgetful(dict):
                def get(self, key, default=None):
                    return None
            with patch.object(robot_trace, '_TENTHS', Forgetful()):
                return list(robot_trace.dated_rows('fictif', native_only=native_only, native_exceptions=exceptions))

        rows = [(number, text, 0) for number, text in enumerate(lines, 1)]
        with patch.object(robot_trace, 'canonical_lines', lambda path: iter(rows)):
            for native_only, exceptions in ((False, ()), (True, ()), (True, (19,))):
                actual = list(robot_trace.dated_rows('fictif', native_only=native_only, native_exceptions=exceptions))
                self.assertEqual(actual, complete(native_only, exceptions))
                self.assertEqual(len(actual), len(lines) - (3 - len(exceptions) if native_only else 0))
        ticks = {text: tick for _, text, tick, _ in actual}
        self.assertEqual(ticks[' 30|10:00:00.9 c'] - ticks[' 30|10:00:00.1 b'], 8)
        self.assertEqual(ticks['* 01|00:00:00.0 h'] - ticks[' 30|23:59:59.9 g'], 1)
        self.assertIsNone(ticks[' 30|10:00:00.5 f'])

    def test_preuves_lues_sans_restaurer_tout_le_bloc(self):
        from tempfile import TemporaryDirectory
        from Models.frame_store import write_frame_store_iter
        from Models.state import BoxInfo, MachineState
        with TemporaryDirectory() as directory:
            write_frame_store_iter((MachineState(line_num=i + 1, timestamp=i, box_on_T4=BoxInfo(id_alpha=i),
                boxes_on_T5=[BoxInfo(id_alpha=i + 1)], raw_lines=[(i + 1, f'Ligne {i}', False)])
                for i in range(1200)), Path(directory), parser_frames=True)
            wanted = [1, 2, 499, 500, 501, 1200, 0, 99999]
            with FrameStore(directory) as store, FrameStore(directory) as reference:
                self.assertEqual(list(store.frames_for_lines(wanted)),
                                 [reference[i] for i in (0, 1, 498, 499, 500, 1199)])
                # Un bloc partiel ne doit jamais servir de bloc complet.
                self.assertFalse(store._cache)
                self.assertEqual(store[250], reference[250])
                self.assertEqual(next(iter(store.frames_for_lines([3]))), reference[2])
            with self.assertRaises(OSError):
                next(iter(store.frames_for_lines([1])))

    def omega_files(self, directory):
        """Trois traces fictives : deux avec prise, une sans."""
        files = []
        for number in range(3):
            path = Path(directory) / f'TracOmega00{number}.old'
            pick = (f"15|10:00:0{number}.3 UDPalpha(1): msg vers ALPHA @T{number}@OMEGA:T5-DEL-PACK@Ok@{number + 7}\n"
                    if number != 1 else '')
            path.write_text("OUVERTURE DE LA TRACE le 15/12/2026\n"
                            f"15|10:00:0{number}.1 'ChargeBoitesDansGripperMB' IDb:{number + 40}(3400930000000)\n"
                            f"15|10:00:0{number}.2 IdA=1-{number + 7} IdB={number + 40}\n" + pick +
                            f"15|10:00:0{number}.5 GRIPPER PUTE 1x face:1 A12\n"
                            f"15|10:00:0{number}.9 rep = 'OK'\n", encoding='latin-1')
            files.append((path, path.name))
        return files

    def test_omega_reparti_identique_a_la_lecture_simple(self):
        from tempfile import TemporaryDirectory
        from Models import omega_parallel
        from Models.omega_analysis import read_companion
        with TemporaryDirectory() as directory:
            files = self.omega_files(directory)
            files.append((Path(directory) / 'absent.old', 'absent.old'))
            expected = [read_companion(path, name) for path, name in files]
            self.assertEqual([len(data[1]) if data else 0 for _, data, _ in expected], [1, 0, 1, 0])
            self.assertEqual([state for state, *_ in expected], ['read'] * 3 + ['unreadable'])
            with patch.object(omega_parallel, 'FILE_OVERLAP_MIN_BYTES', 0), \
                    patch.object(omega_parallel, 'launch_capacity', return_value=2):
                with omega_parallel.OmegaReading(directory, {'max_workers': 3}) as reading:
                    reading.start(files)
                    self.assertEqual(len(reading.tasks), 2)
                    # Laisser les auxiliaires réserver leur part avant la lecture locale.
                    for task in reading.tasks:
                        self.assertTrue(task.finished.wait(30))
                    self.assertTrue(list(reading.directory.glob('omega-*.pkl')))
                    self.assertEqual(list(reading.results()), expected)
                self.assertFalse(reading.directory.exists())

                class Broken:
                    """Auxiliaire arrêté après avoir réservé un fichier, sans résultat."""
                    def __init__(self, job, request):
                        self.finished = Event()
                        self.finished.set()
                        omega_parallel._claim_trace_part(Path(request['session']), 'omega-2')

                with patch('Models.loading_client.WorkerTask', Broken), \
                        omega_parallel.OmegaReading(directory, {'max_workers': 2}) as reading:
                    reading.start(files)
                    self.assertEqual(list(reading.results()), expected)

    def test_omega_sans_auxiliaire_inutile(self):
        from tempfile import TemporaryDirectory
        from Models import omega_parallel
        from Models.resource_policy import execution_policy
        with TemporaryDirectory() as directory, patch('Models.loading_client.WorkerTask') as task:
            files = self.omega_files(directory)
            for session, policy, minimum in ((directory, {'max_workers': 3}, 10 ** 9), (directory, {'max_workers': 1}, 0),
                                             (directory, None, 0), (None, {'max_workers': 3}, 0)):
                with patch.object(omega_parallel, 'FILE_OVERLAP_MIN_BYTES', minimum), \
                        patch.object(omega_parallel, 'launch_capacity', return_value=2), \
                        omega_parallel.OmegaReading(session, policy) as reading:
                    reading.start(files)
                    self.assertEqual(len(list(reading.results())), 3)
            task.assert_not_called()
        # Une place reste libre pour ouvrir une autre trace.
        big = Resources(32 * GIB, 16 * GIB, 16, True)
        self.assertEqual(execution_policy(big, 8 * GIB, 'report')['max_workers'], 3)
        self.assertEqual(execution_policy(big, 0, 'report')['max_workers'], 1)
        self.assertEqual(execution_policy(big, 8 * GIB, 'retain_report')['max_workers'], 1)

    def panel(self):
        store = object.__new__(FrameStore)
        store.directory = Path('fictif')
        store.source_metadata = {'filepath': str(Path('fictif/TracAlpha1.old'))}
        task = SimpleNamespace(results=Queue())
        session = SimpleNamespace(directory=Path('session'), start=Mock(return_value=task))
        panel = SimpleNamespace(_frames=store, _report_directory=None,
            _report_prepare_job=None, _report_task=None, _report_path=None,
            _report_requested=False, _report_retained=False, _report_promoting=False,
            _report_btn=Mock(), _load_session=session, _incidents=[], _source_name='FICTIF',
            _omega_paths=(), _omega_btn=None, _host=None,
            after=Mock(return_value='callback'), after_cancel=Mock(), _launch_report=Mock())
        panel._report_btn.cget.return_value = SimpleNamespace(measure=lambda text: len(text) * 7)
        for name in ('prepare_web_report', '_prepare_web_report', '_start_report',
                     '_set_report_button', '_report_failed', '_retain_report', '_open_web_report', '_poll_report',
                     '_attach_omega'):
            setattr(panel, name, MethodType(getattr(DiagnosticPanel, name), panel))
        return panel, task

    @patch('Widgets.diagnostic_panel.filedialog.askopenfilenames', return_value=('TracOmega01.old', 'TracOmega02.txt'))
    def test_joindre_omega_remplace_la_preparation_differee(self, selection):
        panel, _ = self.panel()
        panel.prepare_web_report()
        panel._attach_omega()
        panel.after_cancel.assert_called_once_with('callback')
        self.assertTrue(panel._report_requested)
        self.assertIsNone(panel._report_prepare_job)
        self.assertEqual(panel._load_session.start.call_args.kwargs['omega_paths'], selection.return_value)

    def complete(self, panel, task, path):
        task.results.put(('result', str(path)))
        task.results.put(('done', {}))
        panel._poll_report()

    @patch('Widgets.diagnostic_panel.report_files_available', return_value=True)
    def test_click_during_preparation_and_reuse(self, available):
        panel, task = self.panel()
        panel._start_report()
        panel._open_web_report()
        panel._open_web_report()
        self.assertEqual(panel._load_session.start.call_count, 1)
        self.complete(panel, task, Path('session/report.html'))
        self.assertEqual(panel._load_session.start.call_args.args, ('retain_report',))
        panel._launch_report.assert_not_called()
        self.complete(panel, task, Path('permanent/report.html'))
        self.assertTrue(panel._report_retained)
        panel._open_web_report()
        self.assertEqual(panel._launch_report.call_count, 2)
        self.assertEqual(panel._load_session.start.call_count, 2)

    @patch('Widgets.diagnostic_panel.report_files_available', return_value=True)
    def test_preparation_without_click_is_retained_without_opening(self, available):
        panel, task = self.panel()
        panel._start_report()
        self.complete(panel, task, Path('session/report.html'))
        panel._launch_report.assert_not_called()
        self.assertEqual(panel._load_session.start.call_args.args, ('retain_report',))
        self.complete(panel, task, Path('permanent/report.html'))
        self.assertTrue(panel._report_retained)
        panel._launch_report.assert_not_called()
        panel._open_web_report()
        panel._launch_report.assert_called_once_with(Path('permanent/report.html'))
        self.assertEqual(panel._load_session.start.call_count, 2)

    @patch('Widgets.diagnostic_panel.report_files_available', return_value=True)
    def test_click_during_automatic_retention(self, available):
        panel, task = self.panel()
        panel._start_report()
        self.complete(panel, task, Path('session/report.html'))
        panel._open_web_report()
        panel._open_web_report()
        self.assertEqual(panel._load_session.start.call_count, 2)
        panel._launch_report.assert_not_called()
        self.complete(panel, task, Path('permanent/report.html'))
        panel._launch_report.assert_called_once_with(Path('permanent/report.html'))

    @patch('Widgets.diagnostic_panel.messagebox.showerror')
    @patch('Widgets.diagnostic_panel.report_files_available', return_value=True)
    def test_automatic_retention_failure_can_be_retried_on_click(self, available, error):
        panel, task = self.panel()
        panel._start_report()
        self.complete(panel, task, Path('session/report.html'))
        task.results.put(('error', 'Echec de copie fictif'))
        panel._poll_report()
        error.assert_not_called()
        self.assertFalse(panel._report_retained)
        panel._open_web_report()
        self.assertEqual(panel._load_session.start.call_args.args, ('retain_report',))
        self.complete(panel, task, Path('permanent/report.html'))
        panel._launch_report.assert_called_once_with(Path('permanent/report.html'))

    @patch('Widgets.diagnostic_panel.messagebox.showerror')
    def test_failure_is_silent_until_requested_and_retry(self, error):
        panel, task = self.panel()
        panel._start_report()
        task.results.put(('error', 'Echec fictif'))
        panel._poll_report()
        error.assert_not_called()
        panel._open_web_report()
        self.assertEqual(panel._load_session.start.call_count, 2)
        task.results.put(('error', 'Echec demande'))
        panel._poll_report()
        error.assert_called_once()

    def test_preparation_starts_under_memory_pressure_without_click(self):
        for resources in (Resources(4 * GIB, GIB // 4, 2, True),
                          Resources(32 * GIB, 4 * GIB, 16, True), Resources()):
            with self.subTest(resources=resources):
                panel, _ = self.panel()
                with patch('Models.resource_policy.detect_resources', return_value=resources):
                    panel.prepare_web_report()
                    panel.after.assert_called_once_with(500, panel._prepare_web_report)
                    panel._prepare_web_report()
                panel._load_session.start.assert_called_once()
                self.assertEqual(panel._load_session.start.call_args.args, ('report',))
                self.assertIsNone(panel._report_prepare_job)
                self.assertFalse(panel._report_requested)

    def test_click_before_scheduled_preparation_starts_only_one_worker(self):
        panel, _ = self.panel()
        panel.prepare_web_report()
        panel._open_web_report()
        panel.after_cancel.assert_called_once_with('callback')
        self.assertIsNone(panel._report_prepare_job)
        panel._prepare_web_report()
        panel._load_session.start.assert_called_once()


if __name__ == '__main__':
    unittest.main(verbosity=2)
