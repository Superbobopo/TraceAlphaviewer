"""Contrôles du recul, du repère de boîte et de la cadence du viewer."""
import pickle
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'TraceAlphaViewer'))

from Models.diagnostic import camera_report_stats
from Models.diagnostic_report import build_report_payload, write_diagnostic_report
from Models.frame_store import FrameStore, write_frame_store_iter
from Models.report_bridge import ReportBridge
from Models.state import BoxInfo, MachineState
from Views.traceView import TraceView


def fixture():
    frames = [MachineState(line_num=i + 1, timestamp=time, raw_lines=[(i + 1, 'État fictif')])
              for i, time in enumerate((0, 0.8, 2.1, 3.15, 4.25, 5.3, 6.3))]
    anonymous = BoxInfo(barcode='ALPHA-INC-FICTIF')
    numbered = BoxInfo(barcode='ALPHA-INC-FICTIF', id_b=9, length_mm=85)
    created = BoxInfo(barcode='ALPHA-INC-FICTIF', id_b=9, id_alpha=90, x_pos=1500)
    frames[0].box_in_EA = anonymous
    frames[1].C5 = 1
    frames[1].box_on_T3 = numbered
    frames[2].C6 = 1
    frames[2].box_on_T4 = numbered
    frames[3].boxes_on_T5 = [created]
    frames[4].boxes_on_T5 = [created.clone()]
    frames[4].boxes_on_T5[0].x_pos = 1600
    frames[6].boxes_on_T5 = [created.clone()]
    return frames


class BoxNavigationTests(unittest.TestCase):
    def test_index_separates_reused_ids_and_trace_boundaries(self):
        states = fixture()
        states[5].raw_lines = [(6, 'version logiciel VBalpha: TEST')]
        states[2].boxes_on_T5 = [BoxInfo(barcode='ALPHA-INC-FICTIF', id_alpha=91)]
        with tempfile.TemporaryDirectory(dir=ROOT / 'build') as directory:
            write_frame_store_iter(states, Path(directory), track_navigation=True)
            with FrameStore(directory) as frames:
                navigation = frames.read_box_navigation()
                preview = navigation.for_sample({'line': 5, 'id_alpha': 90, 'id_b': 9}, frames)
                self.assertEqual((preview['preview'], preview['anchor']), (2, 4))
                self.assertEqual([span[2][0] for span in preview['spans']], ['EA', 'T3', 'T4', 'T5'])
                self.assertEqual(preview['spans'][-1][:2], [3, 4])
                later = navigation.for_sample({'line': 7, 'id_alpha': 90}, frames)
                self.assertEqual((later['preview'], later['spans'][0][:2]), (5, [6, 6]))
                self.assertIsNone(navigation.for_sample({'line': 4}, frames))
                self.assertEqual(navigation.for_sample({'line': 3, 'reference': 'ALPHA-INC-FICTIF'},
                                                       frames)['spans'], [])
            states[5].raw_lines = [(6, 'Nouvelle source fictive')]
            metadata = {'sources': [{'first_line': 1}, {'first_line': 6}]}
            write_frame_store_iter(states, Path(directory), source_metadata=metadata, track_navigation=True)
            with FrameStore(directory) as frames:
                later = frames.read_box_navigation().for_sample({'line': 7, 'id_alpha': 90}, frames)
                self.assertEqual((later['preview'], later['spans'][0][:2]), (5, [6, 6]))

    def test_report_link_previews_tracks_exact_proof_and_hides_at_end(self):
        import customtkinter as ctk
        from Widgets.diagnostic_panel import DiagnosticPanel

        states = fixture()
        with tempfile.TemporaryDirectory(dir=ROOT / 'build') as directory:
            folder = Path(directory)
            source = folder / 'fictive.old'
            source.write_text('\n'.join('État fictif' for _ in states), encoding='latin-1')
            write_frame_store_iter(states, folder, source_metadata={'filepath': str(source)}, track_navigation=True)
            camera = camera_report_stats([])
            camera['robot_pick_evidence'] = {'confirmed': {'unknown_cb2': [
                {'line': 5, 'id_alpha': 90, 'id_b': 9, 'reference': 'ALPHA-INC-FICTIF', 't5_line': 4}]}}
            with (folder / 'camera_report.pkl').open('wb') as output:
                pickle.dump(camera, output)
            with FrameStore(folder) as frames:
                payload = build_report_payload([], frames)
                sample, = payload['robot_pick_examples']['confirmed']['unknown_cb2']
                self.assertEqual(sample['t5_proof']['navigation_id'], 'source:4')
                report = write_diagnostic_report([], output_dir=folder, frames=frames)
                app = ctk.CTk()
                app.withdraw()
                view = TraceView(app, str(source), frames, events=[], diagnostics=[], references=[])
                try:
                    with patch.object(DiagnosticPanel, 'prepare_web_report'):
                        view.show()
                    button = view._omega_toolbar_btn
                    self.assertEqual(button.cget('text'), 'Joindre Oméga…')
                    self.assertEqual(button.pack_info()['side'], 'right')
                    for scale in (1., 1.25, 1.5):
                        ctk.set_widget_scaling(scale)
                        app.update_idletasks()
                        self.assertEqual(button.cget('state'), 'normal')
                        self.assertGreaterEqual(button.winfo_reqwidth(), round(134 * scale) - 1)
                    bridge = view._report_bridge = ReportBridge()
                    bridge.register(report)
                    registered, = bridge.reports.values()
                    self.assertTrue(registered['examples']['source:4']['source_line'])
                    target = registered['examples'][sample['navigation_id']]
                    done, result = threading.Event(), {}
                    bridge.commands.put((target, done, result))
                    with patch.object(app, 'deiconify'), patch.object(app, 'lift'):
                        view._poll_report_bridge()
                    self.assertTrue(done.is_set() and result.get('ok'), result)
                    self.assertEqual(view._idx, 2)
                    canvas = view._machine_canvas
                    arrow, = canvas.find_withtag('tracked_box')
                    self.assertEqual(canvas.itemcget(arrow, 'state'), 'normal')

                    def check_arrow():
                        (left, top, right, _), = canvas._tracking_hitboxes
                        x, y = canvas.coords(arrow)[:2]
                        self.assertAlmostEqual(top - y, 7)
                        self.assertAlmostEqual(x, (left + right) / 2)
                        return x

                    check_arrow()
                    view._go_to(3)
                    start_x = check_arrow()
                    view._draw_playback_state(view._interpolated_state(states[3], states[4], 0.5))
                    middle_x = check_arrow()
                    view._go_to_proof()
                    self.assertEqual(view._idx, 4)
                    self.assertEqual(canvas.find_withtag('tracked_box'), (arrow,))
                    self.assertEqual(canvas.itemcget(arrow, 'state'), 'normal')
                    self.assertGreater(start_x, middle_x)
                    self.assertGreater(middle_x, check_arrow())
                    widths = []
                    for scale in (1., 1.25, 1.5):
                        with patch.object(canvas, 'winfo_fpixels', return_value=96 * scale):
                            canvas._draw_tracking_arrow()
                        widths.append(canvas._tracking_photo.width())
                    self.assertEqual(widths, sorted(set(widths)))
                    arrow, = canvas.find_withtag('tracked_box')
                    view._go_to(6)
                    self.assertEqual(canvas.itemcget(arrow, 'state'), 'hidden')
                finally:
                    ctk.set_widget_scaling(1.)
                    view.destroy()
                    for job in app.tk.call('after', 'info'):
                        app.tk.call('after', 'cancel', job)
                    app.destroy()

    def test_monotonic_cadence_keeps_real_frames_and_rebases_speed(self):
        class Frames(list):
            reads = []

            def __getitem__(self, index):
                self.reads.append(index)
                return super().__getitem__(index)

        for delay in (300, 30):
            with self.subTest(delay=delay):
                states = fixture()[:4]
                view = TraceView.__new__(TraceView)
                view._frames, view._shown_state = Frames(states), states[0]
                view._idx, view._play_delay = 0, delay
                view._play_job, view._playing, view._panels_pending = None, False, False
                view._btn_play, view.after, view.after_cancel = Mock(), Mock(return_value='job'), Mock()
                view._lbl_speed = Mock()
                view._draw_playback_state, view._reset_error_reference = Mock(), Mock()
                committed = []

                def commit(index, state):
                    view._idx, view._shown_state = index, state
                    committed.append(index)

                view._go_to = commit
                view._frames.reads = []
                with patch('Views.traceView.time.monotonic', return_value=10) as clock:
                    view._start_playback()
                    clock.return_value += delay / 2000
                    view._play_tick()
                    self.assertEqual(committed, [])
                    view._on_speed_change(0.0 if delay == 30 else 3.321928094887362)
                    clock.return_value += view._play_delay / 1000 + 0.3
                    view._play_tick()
                    self.assertEqual(committed, [1])
                    clock.return_value += view._play_delay / 1000 + 0.001
                    view._play_tick()
                    view._stop_playback()
                self.assertEqual(committed, [1, 2])
                self.assertEqual(view._frames.reads, [1, 2, 3])
                self.assertIsNone(view._play_job)
                view._draw_playback_state.assert_called()


if __name__ == '__main__':
    unittest.main()
