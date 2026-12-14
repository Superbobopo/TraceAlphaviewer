"""Familles independantes sur une projection privee de la session."""
from pathlib import Path
from queue import Empty
import pickle
import time
from typing import NamedTuple
import uuid


GROUPS = ('signals', 'c5', 'communication')
KEYS = ('C2', 'C3', 'cubestop', 't5_drive', 'C5', 'communication', 'resets', 'stale')
PROJECTION_BLOCK_SIZE = 8192
# C2 et C3 gardent le même lecteur pour partager les faits capteurs.
_TRACE_PARTS = {
    'camera': ('camera', 'calendar'), 'c5': ('C5',), 'sensors': ('C2', 'C3'),
    't5_drive': ('t5_drive',), 'motor_camera': ('communication',), 'stale': ('stale',),
    'messages': ('messages',), 'cubestop': ('cubestop',), 'c9': ('c9',), 'resets': ('resets',),
}
_PROJECTION_PARTS = {'signals': ('sensors', 'cubestop', 't5_drive'), 'c5': ('c5',),
                     'communication': ('motor_camera', 'resets', 'stale')}


class TextState(NamedTuple):
    timestamp: float
    timestamp_str: str


def read_text_projection(filepath):
    """Les familles détachées lisent les lignes et les temps, sans reconstruire les boîtes."""
    from Models.trace_calendar import TraceLines
    from Parser.trace_parser import timestamped_lines

    rows = TraceLines()
    rows.strictly_ordered = True
    first = previous = None
    for line, timestamp, label, text in timestamped_lines(filepath):
        if first is None:
            first = timestamp
        if timestamp != previous:
            state = TextState(timestamp - first, label)
            previous = timestamp
        rows.append((line, text.rstrip(), state))
    return rows


def pack_projection(lines):
    previous, compact = None, None
    rows = []
    for number, text, state in lines:
        if state is not previous:
            compact = (state.timestamp, state.timestamp_str, state.C6)
            previous = state
        rows.append((number, text, compact))
    return rows


def unpack_projection(rows):
    from Models.diagnostic import DiagnosticState
    from Models.trace_calendar import TraceLines
    previous, state = None, None
    result = TraceLines()
    for number, text, compact in rows:
        if compact is not previous:
            state = DiagnosticState(*compact)
            previous = compact
        result.append((number, text, state))
    return result


def write_projection(path, lines, origin):
    # Borner les tuples temporaires et le memo pickle au bloc courant.
    with Path(path).open('wb') as output:
        pickle.dump((3, origin), output, protocol=pickle.HIGHEST_PROTOCOL)
        for start in range(0, len(lines), PROJECTION_BLOCK_SIZE):
            rows = pack_projection(lines[start:start + PROJECTION_BLOCK_SIZE])
            pickle.dump(rows, output, protocol=pickle.HIGHEST_PROTOCOL)
        pickle.dump(None, output, protocol=pickle.HIGHEST_PROTOCOL)


def read_projection(path):
    from Models.trace_calendar import TraceLines
    lines = TraceLines()
    with Path(path).open('rb') as source:
        header = pickle.load(source)
        if not isinstance(header, tuple) or len(header) != 2 or header[0] != 3:
            raise OSError('Projection diagnostique incompatible')
        while True:
            rows = pickle.load(source)
            if rows is None:
                break
            lines.extend(unpack_projection(rows))
    return header[1], lines


def _claim_trace_part(directory, part):
    try:
        (directory / f'{part}.claim').touch(exist_ok=False)
    except FileExistsError:
        return False
    return True


def _analyze_part(part, lines, origin):
    from Models import diagnostic as model
    if part == 'camera':
        from Models.trace_calendar import trace_calendar
        return {'camera': model._camera_stats(lines), 'calendar': trace_calendar(lines)}
    if part == 'messages':
        period = {}
        return {'messages': (model._build_text_pattern_incidents(lines, origin, trace_metadata_output=period), period)}
    if part == 'c9':
        from Models.t5_removal_analysis import build_removal_incidents
        return {'c9': model._build_c9_invalid_width_incidents(lines) + build_removal_incidents(lines, origin)}
    if part == 'sensors':
        return {sensor: model._build_signal_incidents(lines, sensor) for sensor in ('C2', 'C3')}
    if part == 'cubestop':
        return {'cubestop': model._build_cubestop_c4_blocked_incidents(lines)}
    if part == 't5_drive':
        return {'t5_drive': model._build_t5_drive_incidents(lines, origin)}
    if part == 'c5':
        return {'C5': model._build_c5_incidents(lines, origin)}
    if part == 'motor_camera':
        return {'communication': model._build_communication_and_mode_incidents(lines, origin)}
    if part == 'resets':
        return {'resets': model._build_alpha_card_reset_incident(lines)}
    if part == 'stale':
        return {'stale': model._build_stale_unmeasured_t5_incidents(lines)}
    raise ValueError('Famille diagnostique inconnue')


def analyze_family(group, lines, origin, *, claim_directory=None):
    parts = _TRACE_PARTS if group == 'trace' else _PROJECTION_PARTS.get(group)
    if parts is None:
        raise ValueError('Famille diagnostique inconnue')
    result = {}
    for part in parts:
        if claim_directory is None or _claim_trace_part(claim_directory, part):
            result.update(_analyze_part(part, lines, origin))
    return result


class DiagnosticExecution:
    def __init__(self, lines, origin, directory, policy, *, trace_source=None):
        self.lines, self.origin = lines, origin
        self.directory = Path(directory) / ('diagnostic-workers-' + uuid.uuid4().hex)
        self.policy = policy
        self.tasks = []
        self.trace_source = trace_source
        self.pending_groups = ['trace'] if trace_source is not None else list(GROUPS)
        self.unclaimed_parts = iter(reversed(_TRACE_PARTS)) if trace_source is not None else iter(())
        self.results = {}
        self.timings = {}

    def __enter__(self):
        self.directory.mkdir(parents=True)
        self.projection = self.directory / 'projection.pkl'
        self.timings['projection'] = 0.
        try:
            self._launch(initial=True)
        except Exception:
            self.__exit__(None, None, None)
            raise
        return self

    def _launch(self, initial=False):
        from Models.loading_client import WorkerTask
        from Models.resource_policy import launch_capacity
        capacity = launch_capacity(self.policy, additional=True)
        running = sum(not item['done'] for item in self.tasks)
        if self.trace_source is not None and initial and capacity:
            self.pending_groups = ['trace'] * capacity
        if self.pending_groups and running < capacity and not self.tasks:
            from Models.worker_process_tree import own_process_tree
            own_process_tree()
            if self.trace_source is None:
                started = time.perf_counter()
                write_projection(self.projection, self.lines, self.origin)
                self.timings['projection'] = time.perf_counter() - started
        while self.pending_groups and running < capacity:
            group = self.pending_groups.pop(0)
            arguments = ({'projection': str(self.projection)} if self.trace_source is None else
                         {'trace_source': self.trace_source, 'trace_origin': self.origin})
            name = f'{group}_{len(self.tasks) + 1}' if group == 'trace' and self.tasks else group
            directory = self.directory / name
            if self.trace_source is not None:
                arguments['family_output'] = str(directory / 'family-result.pkl')
            task = WorkerTask(directory, dict(mode='diagnostic_family',
                family=group, session=str(self.directory), **arguments))
            self.tasks.append(dict(task=task, group=group, name=name, result=None, done=False))
            running += 1

    def _publish(self, result, on_complete):
        for key, value in result.items():
            if key not in self.results:
                self.results[key] = value
                if on_complete:
                    on_complete(key)

    def _run_local_part(self, part, on_complete):
        started = time.perf_counter()
        self._publish(_analyze_part(part, self.lines, self.origin), on_complete)
        self.timings.setdefault('parent', {})[part] = time.perf_counter() - started

    def finish(self, on_complete=None):
        while self.pending_groups or any(not item['done'] for item in self.tasks):
            received = False
            for item in self.tasks:
                if item['done']:
                    continue
                task = item['task']
                try:
                    kind, payload = task.results.get_nowait()
                except Empty:
                    if not task.finished.is_set():
                        continue
                    # Le message terminal a pu arriver entre le test de la file et la fermeture.
                    try:
                        kind, payload = task.results.get_nowait()
                    except Empty:
                        kind, payload = 'error', 'Sous-worker diagnostique termine sans resultat'
                received = True
                if kind == 'family_result':
                    item['result'] = payload
                elif kind == 'error':
                    if item['group'] != 'trace':
                        raise OSError(payload)
                    # Les familles restant sans résultat seront relues depuis les frames.
                    item['result'] = {}
                    kind, payload = 'done', {}
                if kind == 'done':
                    if item['result'] is None:
                        raise OSError('Famille diagnostique incomplete')
                    item['done'] = True
                    self._publish(item['result'], on_complete)
                    self.timings[item['name']] = payload.get('timings', {})
            running = any(not item['done'] for item in self.tasks)
            if self.trace_source is None:
                self._launch()
                running = any(not item['done'] for item in self.tasks)
            if self.pending_groups and not running:
                group = self.pending_groups.pop(0)
                started = time.perf_counter()
                result = analyze_family(group, self.lines, self.origin)
                self._publish(result, on_complete)
                self.timings[group] = {'lecture_projection': 0., 'calcul': time.perf_counter() - started}
                received = True
            elif self.trace_source is not None and running:
                for part in self.unclaimed_parts:
                    if _claim_trace_part(self.directory, part):
                        self._run_local_part(part, on_complete)
                        received = True
                        break
            if not received:
                time.sleep(.005)
        if self.trace_source is not None:
            for part, keys in _TRACE_PARTS.items():
                if any(key not in self.results for key in keys):
                    self._run_local_part(part, on_complete)
        return self.results

    def __exit__(self, *_):
        for item in self.tasks:
            if not item['done'] and not item['task'].finished.is_set():
                item['task'].cancel()
        for item in self.tasks:
            if not item['task'].finished.wait(10):
                raise OSError('Le sous-worker diagnostique ne se ferme pas')
        self.projection.unlink(missing_ok=True)
