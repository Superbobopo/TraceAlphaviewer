"""Snapshots locaux, lus par blocs sans charger toute la trace dans Tk."""
from __future__ import annotations

from array import array
from bisect import bisect_right
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import fields
from itertools import groupby
from pathlib import Path
import marshal
import pickle
import operator
import sys
import threading

from Models.state import BoxInfo, MachineEvent, MachineState, _BoxForLoading


BLOCK_SIZE = 500
CACHE_BLOCKS = 2
_FRAME_FIELDS = tuple(field.name for field in fields(MachineState))
_BOX_FIELDS = tuple(field.name for field in fields(BoxInfo))
_EVENT_FIELDS = tuple(field.name for field in fields(MachineEvent))
_BOX_FIELDS_IN_FRAME = ('box_in_EA', 'box_on_T3', 'box_on_T4')
_BOX_LIST_FIELDS_IN_FRAME = ('boxes_on_T5', 't5_ghost_boxes')
_BOX_INDEXES = tuple(_FRAME_FIELDS.index(name) for name in _BOX_FIELDS_IN_FRAME)
_BOX_LIST_INDEXES = tuple(_FRAME_FIELDS.index(name) for name in _BOX_LIST_FIELDS_IN_FRAME)
_EVENT_INDEX = _FRAME_FIELDS.index('events')
_T5_BOXES_INDEX = _FRAME_FIELDS.index('boxes_on_T5')
_APPROACHING_BOXES = operator.itemgetter(*_BOX_INDEXES)


def _pack_box(box):
    return box.packed_fields() if type(box) is _BoxForLoading else tuple(vars(box).values())


def _pack_parser_frame(frame):
    # Les dataclasses du parser initialisent leur dictionnaire dans l'ordre déclaré.
    row = list(vars(frame).values())
    for index in _BOX_INDEXES:
        box = row[index]
        if box is not None:
            row[index] = _pack_box(box)
    for index in _BOX_LIST_INDEXES:
        boxes = row[index]
        row[index] = [_pack_box(box) for box in boxes] if boxes else ()
    events = row[_EVENT_INDEX]
    row[_EVENT_INDEX] = [tuple(vars(event).values()) for event in events] if events else ()
    return row


def _restore_record(cls, names, values):
    if len(values) != len(names):
        raise ValueError('Champs incomplets dans le bloc')
    record = cls.__new__(cls)
    record.__dict__ = dict(zip(names, values))
    return record


def _unpack_parser_block(payload, positions=None):
    """Restaure tout le bloc, ou seulement les positions demandées ; les autres restent brutes."""
    frames = marshal.loads(payload)
    if not isinstance(frames, list):
        raise ValueError('Liste de frames invalide')
    for position in range(len(frames)) if positions is None else positions:
        row = frames[position]
        if not isinstance(row, list) or len(row) != len(_FRAME_FIELDS):
            raise ValueError('Champs incomplets dans la frame')
        for index in _BOX_INDEXES:
            if row[index] is not None:
                row[index] = _restore_record(BoxInfo, _BOX_FIELDS, row[index])
        for index in _BOX_LIST_INDEXES:
            row[index] = [_restore_record(BoxInfo, _BOX_FIELDS, values) for values in row[index]]
        row[_EVENT_INDEX] = [_restore_record(MachineEvent, _EVENT_FIELDS, values) for values in row[_EVENT_INDEX]]
        frames[position] = _restore_record(MachineState, _FRAME_FIELDS, row)
    return frames


def block_memory(frames):
    """Compte le graphe du bloc, en evitant les alias et les objets de classes."""
    pending, seen, total = [frames], set(), 0
    while pending:
        value = pending.pop()
        identifier = id(value)
        if identifier in seen:
            continue
        seen.add(identifier)
        total += sys.getsizeof(value)
        if isinstance(value, dict):
            pending.extend(value.keys())
            pending.extend(value.values())
        elif isinstance(value, (list, tuple, set, frozenset)):
            pending.extend(value)
        elif type(value).__module__ == 'Models.state':
            pending.append(vars(value))
    return total + 256


def update_store_metadata(directory, **values):
    """Finalise les metadonnees sans reecrire les blocs de frames."""
    directory = Path(directory)
    with (directory / 'index.pkl').open('rb') as source:
        metadata = pickle.load(source)
    metadata.update(values)
    temporary = directory / 'index.tmp'
    with temporary.open('wb') as output:
        pickle.dump(metadata, output, protocol=pickle.HIGHEST_PROTOCOL)
    temporary.replace(directory / 'index.pkl')


def write_frame_store_iter(frames, directory: Path, *, measurement_summary=None,
                           trace_period=None, source_metadata=None, track_navigation=False,
                           parser_frames=False, collect_frame=None) -> int:
    """Ecrit un flux de frames avec un seul bloc en memoire."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    lines = array('Q')
    offsets = array('Q')
    batch = []
    start_time = end_time = '--:--:--'
    previous_line = -1
    previous_approaching = previous_t5 = None
    navigation = None
    if track_navigation:
        from Models.box_navigation import BoxNavigationBuilder
        navigation = BoxNavigationBuilder((source_metadata or {}).get('sources', ()))
    with (directory / 'frames.bin').open('wb') as output:
        def write_batch(batch):
            offsets.append(output.tell())
            if parser_frames:
                output.write(marshal.dumps(batch))
            else:
                pickle.dump(batch, output, protocol=pickle.HIGHEST_PROTOCOL)

        for frame in frames:
            if frame.line_num < previous_line:
                raise ValueError('Les frames doivent suivre les lignes sources')
            previous_line = frame.line_num
            if not lines:
                start_time = frame.timestamp_str
            end_time = frame.timestamp_str
            lines.append(frame.line_num)
            row = _pack_parser_frame(frame) if parser_frames else frame
            unchanged = t5_unchanged = False
            if parser_frames and (collect_frame is not None or navigation is not None):
                # Le même relevé sert aux trois index, indépendamment des objets des blocs.
                approaching, t5 = _APPROACHING_BOXES(row), row[_T5_BOXES_INDEX]
                t5_unchanged = t5 == previous_t5
                unchanged = t5_unchanged and approaching == previous_approaching
                previous_approaching, previous_t5 = approaching, t5
            if collect_frame is not None:
                collect_frame(frame, boxes_unchanged=unchanged, t5_unchanged=t5_unchanged)
            if navigation is not None:
                navigation.consume(frame, boxes_unchanged=unchanged)
            batch.append(row)
            if len(batch) == BLOCK_SIZE:
                write_batch(batch)
                batch = []
        if batch:
            write_batch(batch)
    metadata = {'version': 1, 'block_size': BLOCK_SIZE, 'lines': lines, 'offsets': offsets,
                'start_time': start_time, 'end_time': end_time,
                'measurement_summary': measurement_summary or {}, 'trace_period': trace_period or {},
                'source_metadata': source_metadata or {}}
    if parser_frames:
        metadata['version'] = 2
        metadata['frame_fields'] = (_FRAME_FIELDS, _BOX_FIELDS, _EVENT_FIELDS)
    if navigation is not None:
        with (directory / 'box_navigation.pkl').open('wb') as output:
            pickle.dump(navigation.finish(), output, protocol=pickle.HIGHEST_PROTOCOL)
        metadata['box_navigation_id'] = navigation.navigation_id
    temporary = directory / 'index.tmp'
    with temporary.open('wb') as output:
        pickle.dump(metadata, output, protocol=pickle.HIGHEST_PROTOCOL)
    temporary.replace(directory / 'index.pkl')
    return len(lines)


def write_frame_store(frames: Sequence[MachineState], directory: Path,
                      release: bool = False, measurement_summary=None, trace_period=None,
                      source_metadata=None) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    lines = array('Q', (frame.line_num for frame in frames))
    start_time = frames[0].timestamp_str if frames else '--:--:--'
    end_time = frames[-1].timestamp_str if frames else '--:--:--'
    offsets = array('Q')
    with (directory / 'frames.bin').open('wb') as output:
        for start in range(0, len(frames), BLOCK_SIZE):
            batch = frames[start:start + BLOCK_SIZE]
            offsets.append(output.tell())
            pickle.dump(batch, output, protocol=pickle.HIGHEST_PROTOCOL)
            if release:
                frames[start:start + len(batch)] = [None] * len(batch)
    metadata = {'version': 1, 'block_size': BLOCK_SIZE, 'lines': lines, 'offsets': offsets,
                'start_time': start_time, 'end_time': end_time,
                'measurement_summary': measurement_summary or {}, 'trace_period': trace_period or {},
                'source_metadata': source_metadata or {}}
    temporary = directory / 'index.tmp'
    with temporary.open('wb') as output:
        pickle.dump(metadata, output, protocol=pickle.HIGHEST_PROTOCOL)
    # L'index n'est publie qu'apres la fermeture du fichier de frames.
    temporary.replace(directory / 'index.pkl')


class FrameStore(Sequence[MachineState]):
    def __init__(self, directory: str | Path, *, cache_governor=None):
        self.directory = Path(directory).resolve()
        try:
            with (self.directory / 'index.pkl').open('rb') as source:
                metadata = pickle.load(source)
            if not isinstance(metadata, dict) or not all(key in metadata for key in (
                    'version', 'block_size', 'lines', 'offsets', 'start_time', 'end_time')):
                raise ValueError('Index incomplet')
        except (EOFError, pickle.UnpicklingError, ValueError) as exc:
            raise OSError('Impossible de lire l\'index de la trace') from exc
        if metadata['version'] not in (1, 2) or metadata['block_size'] != BLOCK_SIZE:
            raise OSError('Format du stockage de frames incompatible')
        self._parser_frames = metadata['version'] == 2
        if self._parser_frames and metadata.get('frame_fields') != (_FRAME_FIELDS, _BOX_FIELDS, _EVENT_FIELDS):
            raise OSError('Champs du stockage de frames incompatibles')
        self.line_numbers = metadata['lines']
        self.start_time_str = metadata['start_time']
        self.end_time_str = metadata['end_time']
        self.measurement_summary = metadata.get('measurement_summary', {})
        self.trace_period = metadata.get('trace_period', {})
        self.health_observations = metadata.get('health_observations', {})
        self.source_metadata = metadata.get('source_metadata', {})
        self.box_navigation_id = metadata.get('box_navigation_id')
        self._source_starts = tuple(item['first_line'] for item in self.source_metadata.get('sources', []))
        self._segment_starts = tuple(item['first_frame'] for item in self.source_metadata.get('segments', []))
        self._offsets = metadata['offsets']
        if len(self._offsets) != (len(self) + BLOCK_SIZE - 1) // BLOCK_SIZE:
            raise OSError('Index de frames incomplet')
        frame_path = self.directory / 'frames.bin'
        self._file_size = frame_path.stat().st_size if self._parser_frames else 0
        self._file = frame_path.open('rb')
        self._cache = OrderedDict()
        self._cache_sizes = {}
        self._cache_lock = threading.RLock()
        self._cache_governor = cache_governor
        self.cache_hits = self.cache_misses = 0

    def __len__(self) -> int:
        return len(self.line_numbers)

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [self[i] for i in range(*index.indices(len(self)))]
        with self._cache_lock:
            return self._get_frame(index)

    def _get_frame(self, index):
        index = operator.index(index)
        if index < 0:
            index += len(self)
        if not 0 <= index < len(self):
            raise IndexError(index)
        if self._file.closed:
            raise OSError('Le stockage de la trace est ferme')
        block = index // BLOCK_SIZE
        if block not in self._cache:
            self._cache[block] = self._read_block(block)
        else:
            self.cache_hits += 1
        self._cache.move_to_end(block)
        self._trim_cache()
        return self._cache[block][index % BLOCK_SIZE]

    def _read_block(self, block, positions=None):
        if self._file.closed:
            raise OSError('Le stockage de la trace est ferme')
        self.cache_misses += 1
        try:
            offset = self._offsets[block]
            self._file.seek(offset)
            if self._parser_frames:
                end = self._offsets[block + 1] if block + 1 < len(self._offsets) else self._file_size
                if not offset < end <= self._file_size:
                    raise ValueError('Position du bloc hors du fichier de frames')
                payload = self._file.read(end - offset)
                if len(payload) != end - offset:
                    raise EOFError('Bloc de frames tronqué')
                frames = _unpack_parser_block(payload, positions)
            else:
                frames = pickle.load(self._file)
            expected = min(BLOCK_SIZE, len(self) - block * BLOCK_SIZE)
            if len(frames) != expected:
                raise ValueError('Bloc de frames incomplet')
        except (EOFError, pickle.UnpicklingError, ValueError, TypeError, IndexError) as exc:
            raise OSError('Impossible de lire les frames de la trace') from exc
        return frames

    def _trim_cache(self, extra_limit=None):
        if len(self._cache) <= CACHE_BLOCKS:
            return
        if self._cache_governor is None:
            while len(self._cache) > CACHE_BLOCKS:
                self._cache.popitem(last=False)
            return
        extra = 0
        for key in list(self._cache)[:-CACHE_BLOCKS]:
            size = self._cache_sizes.get(key)
            if size is None:
                size = self._cache_sizes[key] = block_memory(self._cache[key])
            extra += size
        allowance = self._cache_governor.cache_allowance(self, extra) if extra_limit is None else extra_limit
        while len(self._cache) > CACHE_BLOCKS and extra > allowance:
            key, _ = self._cache.popitem(last=False)
            extra -= self._cache_sizes.pop(key)
        self._cache_governor.cache_allowance(self, extra)

    def trim_extra_cache(self):
        with self._cache_lock:
            if not self._file.closed:
                self._trim_cache(0)

    def frame_index_for_line(self, line: int) -> int:
        from Parser.trace_source import canonical_line
        line = canonical_line(line, self.source_metadata.get('duplicate_ranges', []))
        return max(0, bisect_right(self.line_numbers, line) - 1)

    def source_location(self, line: int) -> dict:
        """Retrouve le fichier et la ligne originale d'une session de dossier."""
        from Parser.trace_source import canonical_line
        line = canonical_line(line, self.source_metadata.get('duplicate_ranges', []))
        sources = self.source_metadata.get('sources', [])
        if not sources:
            return {'line': line, 'source_line': line, 'filepath': '', 'name': ''}
        index = bisect_right(self._source_starts, line) - 1
        if index < 0 or line > sources[index]['last_line']:
            return {'line': line, 'source_line': line, 'filepath': '', 'name': ''}
        source = sources[index]
        return {'line': line, 'source_line': line - source['line_offset'],
                'filepath': source['filepath'], 'name': source['name'],
                'segment': source.get('segment', index)}

    def segment_index_for_frame(self, index: int) -> int:
        segments = self.source_metadata.get('segments', [])
        if not segments:
            return 0
        return max(0, bisect_right(self._segment_starts, index) - 1)

    def read_box_navigation(self):
        if not self.box_navigation_id:
            return None
        from Models.box_navigation import BoxNavigation
        try:
            with (self.directory / 'box_navigation.pkl').open('rb') as source:
                return BoxNavigation(pickle.load(source), self.box_navigation_id)
        except (OSError, EOFError, pickle.UnpicklingError, ValueError):
            return None

    def read_events(self):
        with (self.directory / 'events.pkl').open('rb') as source:
            return pickle.load(source)

    def read_camera_report(self):
        from Models.diagnostic import camera_report_stats
        path = self.directory / 'camera_report.pkl'
        if not path.exists():
            return camera_report_stats(self)
        with path.open('rb') as source:
            return pickle.load(source)

    def frames_for_lines(self, lines):
        """Lire une fois les frames utiles, dans l'ordre des blocs."""
        indices = {self.frame_index_for_line(line) for line in lines
                   if len(self) and line >= 1}
        for block, group in groupby(sorted(indices), key=lambda index: index // BLOCK_SIZE):
            positions = [index % BLOCK_SIZE for index in group]
            with self._cache_lock:
                frames = self._cache.get(block)
                if frames is None:
                    # Bloc partiel : ne jamais le ranger dans le cache des frames complètes.
                    frames = self._read_block(block, positions)
            for position in positions:
                yield frames[position]

    def read_measurements(self):
        from Models.measurement_analysis import analyze_measurements
        path = self.directory / 'measurements.pkl'
        if not path.exists():
            return analyze_measurements(self)
        with path.open('rb') as source:
            return pickle.load(source)

    def close(self) -> None:
        with self._cache_lock:
            self._cache.clear()
            self._cache_sizes.clear()
            if self._cache_governor is not None:
                self._cache_governor.release_cache(self)
            self._file.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
