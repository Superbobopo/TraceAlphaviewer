"""Collecte commune pendant le parcours des snapshots d'un seul fichier."""
from operator import attrgetter

from Models.diagnostic import DiagnosticState, StateIncidentCollector
from Models.measurement_analysis import MeasurementCollector
from Models.reference_index import ReferenceCollector
from Models.trace_calendar import TraceLines
from Models.health_radar import HealthObservationCollector


_EVENT_ORDER = attrgetter('line_num', 'kind', 'title')


class SegmentCollector:
    def __init__(self, *, unique_lines=False):
        self.measures = MeasurementCollector()
        self.references = ReferenceCollector(ordered_frames=unique_lines)
        self.states = StateIncidentCollector()
        self.events = []
        self.lines = TraceLines()
        self.lines.strictly_ordered = unique_lines
        self.health = HealthObservationCollector()
        self.count = 0
        self._seen_events = set()
        self._seen_lines = None if unique_lines else set()

    def consume(self, frame, *, boxes_unchanged=False, t5_unchanged=False):
        self.measures.consume(self.count, frame, boxes_unchanged=t5_unchanged)
        self.references.consume(frame, boxes_unchanged=boxes_unchanged)
        seen = self._seen_lines
        self.health.observe_frame(frame, self.references, seen if seen is not None else (),
                                  count_lines=seen is None)
        self.states.consume(frame)
        if seen is None and len(frame.events) == 1:
            self.events.append(frame.events[0])
        elif frame.events:
            for event in frame.events:
                key = _EVENT_ORDER(event)
                if key not in self._seen_events:
                    self.events.append(event)
                    self._seen_events.add(key)
            if seen is None:
                # Le parser attache les événements à une ligne de la frame courante.
                self._seen_events.clear()
        state = DiagnosticState(frame.timestamp, frame.timestamp_str, frame.C6)
        if seen is None:
            for line, text, _ in frame.raw_lines:
                self.lines.append((line, text, state))
        else:
            for line, text, *_ in frame.raw_lines:
                if line not in seen:
                    self.health.consume(text)
                    self.lines.append((line, text, state))
                    seen.add(line)
        self.count += 1

    def finish(self):
        self.events.sort(key=_EVENT_ORDER)
        self._seen_events.clear()
        if self._seen_lines is not None:
            self._seen_lines.clear()
        return self.measures.finish()
