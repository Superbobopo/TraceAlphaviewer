"""Vérifie l'ordre décroissant, les limites de preuves et les cibles de navigation."""
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Models.occurrence_order import recent_proofs, latest_incident_line
from Models.list_navigation import LineIndex, RecentLineItems
from Models.diagnostic import DiagnosticIncident, build_diagnostics
from Models.diagnostic_report import build_report_payload
from Models.measurement_analysis import analyze_measurements, reference_page
from Models.robot_drain import date_drain_metrics
from Models.state import MachineState, MachineEvent
from Tools.validate_measurement_report import samples
from Tools.validate_report_series import repeated_frames


class RecentOccurrencesTests(unittest.TestCase):
    def test_source_position_wins_over_clocks_and_local_lines(self):
        proofs = [dict(line=2, time_str='23:59:59', source_line=2),
                  dict(line=40, time_str='00:00:01', source_line=1),
                  dict(line=41, time_str='00:00:01', source_line=2)]
        self.assertEqual([row['line'] for row in recent_proofs(proofs)], [41, 40, 2])
        self.assertEqual([row['line'] for row in proofs], [2, 40, 41])
        tied = [dict(line=50, display_frame_index=i) for i in range(4)]
        self.assertEqual([row['display_frame_index'] for row in recent_proofs(tied, 3)], [3, 2, 1])

    def test_event_pages_and_highlights_do_not_reorder_source(self):
        events = [MachineEvent(line_num=i, timestamp=0, timestamp_str='00:00:00',
                               severity='error', kind='TEST', title='FICTIF', detail='')
                  for i in range(1, 1204)]
        view = RecentLineItems(events, LineIndex(events))
        self.assertEqual([row.line_num for row in view[:3]], [1203, 1202, 1201])
        self.assertEqual([row.line_num for row in view[500:503]], [703, 702, 701])
        self.assertEqual(view[view.position_for_line(703)].line_num, 703)
        self.assertIsNone(view.position_for_line(0))
        self.assertEqual(events[0].line_num, 1)
        self.assertEqual(view[-1].line_num, 1)

    def test_ten_latest_proofs_preserve_full_counts(self):
        frames, incident = repeated_frames(80)
        group = build_report_payload([incident], frames)['groups'][0]
        self.assertEqual([row['line'] for row in group['examples']], list(range(80, 70, -1)))
        self.assertEqual(group['occurrence_count'], 80)
        self.assertEqual(group['series'][0]['evidence_count'], 80)
        self.assertEqual(group['evidence_total'], 80)
        self.assertEqual(incident.event_lines, list(range(1, 81)))
        for proof in group['examples']:
            self.assertEqual([row['line'] for row in proof['context']], sorted(row['line'] for row in proof['context']))

    def test_episode_slices_are_rebuilt_without_merging(self):
        frames, _ = repeated_frames(108)
        incidents = [DiagnosticIncident(severity='error', title='FICTIF', code='INIT-C6', belt='T4',
            first_line=start, last_line=start + 7, count=8, event_lines=list(range(start, start + 8)))
            for start in (1, 101)]
        group = build_report_payload(incidents, frames)['groups'][0]
        self.assertEqual(group['occurrence_count'], 16)
        self.assertEqual([row['first_line'] for row in group['series']], [101, 1])
        self.assertEqual([row['example_start'] for row in group['series']], [0, 8])
        self.assertEqual([row['example_count'] for row in group['series']], [8, 2])
        self.assertEqual([row['line'] for row in group['examples']], list(range(108, 100, -1)) + [8, 7])

    def test_measurement_pages_preview_and_direct_complete_frame(self):
        frames = samples(63, 5)
        for frame in frames:
            box = frame.boxes_on_T5[0]
            box.barcode = box.identified_barcode = box.bdd_reference = 'MEME-PRODUIT'
        analysis = analyze_measurements(frames)
        row = analysis['references']['length']['over'][0]
        expected = sorted((sample['line'] for sample in row['samples']), reverse=True)
        page0 = reference_page(analysis, 'length', 'over', 0, 'MEME-PRODUIT')
        page1 = reference_page(analysis, 'length', 'over', 1, 'MEME-PRODUIT')
        self.assertEqual([sample['line'] for sample in page0['samples']], expected[:25])
        self.assertEqual([sample['line'] for sample in page1['samples']], expected[25:50])
        self.assertEqual([sample['line'] for sample in page0['representatives']], expected[:3])
        incidents = build_diagnostics(frames, [])
        payload = build_report_payload(incidents, frames)
        group = next(group for group in payload['groups'] if group['code'] == 'T4_LENGTH')
        self.assertEqual(group['occurrence_count'], 63)
        self.assertEqual([sample['line'] for sample in group['examples']], expected)
        self.assertEqual([sample['line'] for sample in group['examples'] if sample['id'] in group['representative_ids']], expected[:3])
        exported = payload['measurement_references']['length']['over'][0]
        selected = next(sample for sample in payload['measurement_examples'] if sample['id'] == exported['navigation_sample_id'])
        self.assertEqual(selected['line'], expected[0])
        from Views.traceView import TraceView
        viewer = SimpleNamespace(_on_measurement_sample=Mock())
        incident = next(row for row in incidents if row.code == 'T4_LENGTH')
        TraceView._on_incident_click(viewer, incident)
        self.assertEqual(viewer._on_measurement_sample.call_args.args[0]['line'], expected[0])
        self.assertEqual(viewer._on_measurement_sample.call_args.args[0]['display_frame_index'], 62)

    def test_robot_latest_ten_requests_and_picks_share_one_limit(self):
        origin = datetime(2026, 1, 31, 23, 59, 45)
        texts = ['OMEGA:T5-DemVidageComplet'] * 12
        texts += [f'OMEGA:T5-DEL-PACK@Ok@{identity}' for identity in range(1, 13)]
        frames = [MachineState(line_num=i + 1, timestamp=i, timestamp_str=(origin + timedelta(seconds=i)).strftime('%H:%M:%S'),
                    raw_lines=[(i + 1, text)]) for i, text in enumerate(texts)]
        incidents = build_diagnostics(frames, [], trace_origin=origin)
        robot = next(row for row in incidents if row.code == 'DemVidageComplet')
        group = next(row for row in build_report_payload(incidents, frames)['groups'] if row['code'] == 'DemVidageComplet')
        proofs = group['examples'] + group['pick_examples']
        self.assertEqual(sorted((proof['line'] for proof in proofs), reverse=True), list(range(24, 14, -1)))
        self.assertEqual(robot.count, 12)
        self.assertEqual(robot.metrics['robot_picked_boxes_count'], 12)
        self.assertEqual(group['occurrence_count'], 12)
        self.assertEqual([day['date'] for day in group['daily']], sorted((day['date'] for day in group['daily']), reverse=True))
        self.assertEqual(latest_incident_line(robot), 24)

    def test_daily_collector_keeps_last_requests_without_changing_bounds(self):
        origin = datetime(2026, 2, 1)
        dated = [(i, origin + timedelta(seconds=i)) for i in range(1, 26)]
        metrics = {}
        date_drain_metrics(metrics, dated, origin, origin + timedelta(seconds=26))
        day = metrics['daily'][0]
        self.assertEqual(day['count'], 25)
        self.assertEqual([proof['line'] for proof in day['examples']], list(range(16, 26)))
        self.assertEqual(day['first_time'], '00:00:01')
        self.assertEqual(day['last_time'], '00:00:25')


if __name__ == '__main__':
    unittest.main(verbosity=2)
