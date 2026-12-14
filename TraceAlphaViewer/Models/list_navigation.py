"""Index compacts de navigation des listes, prepares dans le worker."""
from array import array
from bisect import bisect_right
from collections.abc import Sequence
from Models.occurrence_order import latest_incident_line


PAGE_SIZE = 500


class LineIndex:
    def __init__(self, items, attribute='line_num'):
        order = sorted(range(len(items)), key=lambda i: (getattr(items[i], attribute), -i))
        self.lines = array('Q', (getattr(items[i], attribute) for i in order))
        self.positions = array('Q', order)

    def position_for_line(self, line):
        index = bisect_right(self.lines, line) - 1
        return self.positions[index] if index >= 0 else None


class RecentLineItems(Sequence):
    """Vue décroissante sans copie intégrale ; l'index vient du worker."""
    def __init__(self, items, index):
        self.items = items
        self.index = index

    def __len__(self):
        return len(self.index.lines)

    def __getitem__(self, position):
        if isinstance(position, slice):
            return [self[i] for i in range(*position.indices(len(self)))]
        if position < 0:
            position += len(self)
        if not 0 <= position < len(self):
            raise IndexError(position)
        return self.items[self.index.positions[len(self) - 1 - position]]

    def position_for_line(self, line):
        rank = bisect_right(self.index.lines, line) - 1
        return len(self) - 1 - rank if rank >= 0 else None


def error_events(events, diagnostics):
    from Models.state import MachineEvent
    return [event for event in events if event.severity == 'error'] + [MachineEvent(
        line_num=latest_incident_line(row), timestamp=row.end_time, timestamp_str=row.end_time_str,
        severity='error', kind='DIAG', title=f'{row.title} ({row.code})', detail=row.summary)
        for row in diagnostics if row.code == 'T5_STALE_UNMEASURED_BOX' and row.severity == 'error']


def prepare_navigation(events, diagnostics, references):
    errors = error_events(events, diagnostics)
    return {'events': LineIndex(events), 'errors': LineIndex(errors), 'error_events': errors,
            'references': LineIndex(references, 'first_line')}
