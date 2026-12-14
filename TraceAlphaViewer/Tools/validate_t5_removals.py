"""Valide les suppressions T5 sans ouvrir de fenêtre."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Models.diagnostic import DiagnosticState, build_diagnostics
from Models.diagnostic_summary import normalize_summary_incidents
from Models.diagnostic_report import build_report_payload, build_diagnostic_report_html, _field_severity_for
from Models.t5_removal_analysis import CODE, build_removal_incidents
from Tools.validate_c2_signal import frames_for


REASON = 'T5: Suppr. dern. boite chargée car largeur lue sur T5 < 2mm (et C9=0) ...'


def detect(times):
    return build_removal_incidents([
        (i, REASON, DiagnosticState(time, '12:00:00', 0)) for i, time in enumerate(times, 1)])


class RemovalTests(unittest.TestCase):
    def test_window(self):
        for times, expected, maximum in [([0], 'warning', 1),
                ([0, 1, 2, 3], 'warning', 4),
                ([0, 1800, 3600, 5400, 7200], 'error', 5),
                ([0, 1800, 3600, 5400, 7200.01], 'warning', 4),
                ([day * 86400 for day in range(10)], 'warning', 1)]:
            with self.subTest(times=times):
                row, = detect(times)
                self.assertEqual((row.severity, row.metrics['max_2h_count']), (expected, maximum))

    def test_boundaries_and_confirmation(self):
        rows = [(i, REASON, DiagnosticState(i, '12:00:00', 0)) for i in range(1, 5)]
        rows += [(5, 'version logiciel VBalpha: v1.0', DiagnosticState(5, '12:00:00', 0)),
                 (6, REASON, DiagnosticState(6, '12:00:00', 0)),
                 (7, 'Suppr. dernière boite transférer (IdBdD:123 IdT5:123 Ref:PRODUIT)', DiagnosticState(7, '12:00:00', 0)),
                 (8, REASON.replace('C9=0', 'C9=1'), DiagnosticState(8, '12:00:00', 0))]
        row, = build_removal_incidents(rows)
        self.assertEqual((row.count, row.severity, row.metrics['max_2h_count']), (5, 'warning', 4))
        self.assertEqual(row.event_lines, [1, 2, 3, 4, 6])
        self.assertTrue(all(sample['line'] and sample['detail'] for sample in row.examples))

    def test_segments_and_report(self):
        rows = detect([0, 1, 2]) + detect([3, 4, 5])
        for index, row in enumerate(rows):
            row.metrics['source_segment'] = index
        merged = normalize_summary_incidents(rows)
        self.assertEqual((merged[0].count, merged[0].severity, merged[0].metrics['max_2h_count']), (6, 'warning', 3))
        self.assertEqual(normalize_summary_incidents(merged), merged)
        payload = build_report_payload(merged, [])
        group = next(row for row in payload['groups'] if row['code'] == CODE)
        self.assertEqual((group['occurrence_count'], group['field_severity']), (6, 'warning'))
        self.assertIn('maximum 3', group['metric'])
        self.assertIn(CODE, build_diagnostic_report_html(merged, []))
        self.assertEqual(_field_severity_for(group, 0, False), merged[0].severity)

    def test_full_entrypoint_zero_length(self):
        frames = frames_for([(0, 'tT3/T4: transfert T3->T4 terminé, longueur=0 mm (idB=1)')]
                            + [(i + 1, REASON) for i in range(5)])
        found = [row for row in build_diagnostics(frames, []) if row.code == CODE]
        self.assertEqual((len(found), found[0].count, found[0].severity), (1, 5, 'error'))
        payload = build_report_payload(found, frames)
        self.assertEqual(payload['groups'][0]['field_severity'], 'error')

    def test_explicit_identity_only(self):
        texts = ["photoCamT5 'AjoutBtT5.idA123.idB7'", REASON,
                 'Suppr. dernière boite transférer (IdBdD:123 IdT5:123 Ref:ALPHA-DET-003[Lz])']
        rows = [(i, text, DiagnosticState(i, '12:00:00', 0)) for i, text in enumerate(texts, 1)]
        row, = build_removal_incidents(rows)
        self.assertEqual((row.count, row.examples[0]['id_alpha'], row.examples[0]['id_b']), (1, 123, 7))
        rows[-1] = (3, texts[-1].replace('IdT5:123', 'IdT5:999'), rows[-1][2])
        row, = build_removal_incidents(rows)
        self.assertNotIn('id_alpha', row.examples[0])

    def test_folder_files(self):
        from Tools.validate_folder_groups import FolderGroupsTests
        from Models.group_analysis import analyze_group
        fixture = FolderGroupsTests()
        fixture.setUp()
        try:
            sources = [fixture.source(name, start, [REASON] * 3) for name, start in
                       [('premier', '2026-11-12T10:00:00'), ('second', '2026-11-12T10:01:00')]]
            result = analyze_group(sources, fixture.root / 'resultat')
            rows = normalize_summary_incidents(result['diagnostics'])
            row, = [row for row in rows if row.code == CODE]
            self.assertEqual((row.count, row.severity, row.metrics['max_2h_count']), (6, 'warning', 3))
            self.assertEqual(len(set(row.event_lines)), 6)
        finally:
            fixture.tearDown()

    def test_viewer_without_window(self):
        from types import SimpleNamespace
        from Widgets.diagnostic_panel import DiagnosticPanel

        class Text:
            value = ''
            def configure(self, **kwargs):
                pass
            def delete(self, *args):
                self.value = ''
            def insert(self, position, value, *args):
                self.value += value

        frames = frames_for([(i, REASON) for i in range(5)])
        details = Text()
        panel = SimpleNamespace(_incidents=build_diagnostics(frames, []), _frames=frames,
            _details=details, _measurement_summary={}, _cancel_measurement_task=lambda: None,
            _clear_current_selection=lambda: None, _line_label=lambda line: f'L.{line}')
        DiagnosticPanel._show_global_summary(panel)
        self.assertIn('[CRITIQUE] T5 ' + CODE, details.value)
        self.assertIn('maximum 5 sur 2 heures', details.value)


if __name__ == '__main__':
    unittest.main()
