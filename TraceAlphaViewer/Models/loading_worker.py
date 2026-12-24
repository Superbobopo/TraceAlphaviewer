"""Worker autonome : aucun import de Tk ni de module Views."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import pickle
import os
import sys
import time
from contextlib import ExitStack

from Models.diagnostic import build_diagnostics
from Models.folder_report import _collect_events, find_trace_files
from Models.frame_store import FrameStore, write_frame_store_iter, update_store_metadata
from Models.reference_index import build_reference_records
from Models.measurement_analysis import analyze_measurements
from Models.robot_drain import read_trace_origin
from Parser.trace_parser import iter_frames
from Models.list_navigation import LineIndex, prepare_navigation
from Models.segment_collector import SegmentCollector
from Models.loading_progress import ProgressEmitter
from Models.worker_gc import loading_collections


def _send_entry(send, entry, frames, events, diagnostics, references, *, stored_entry=False):
    counts = {'frames': frames, 'events': len(events), 'diagnostics': len(diagnostics), 'references': len(references)}
    if stored_entry:
        directory = Path(entry['store'])
        temporary = directory / 'entry.tmp'
        with temporary.open('wb') as output:
            pickle.dump((entry, diagnostics, references, counts), output, protocol=pickle.HIGHEST_PROTOCOL)
        temporary.replace(directory / 'entry.pkl')
        send('stored_entry', str(directory))
        return
    send('entry', entry)
    for start in range(0, len(events), 4096):
        send('events', events[start:start + 4096])
    for key, items in (('diagnostics', diagnostics), ('references', references)):
        for start in range(0, len(items), 500):
            send(key, items[start:start + 500])
    send('entry_done', counts)


def run(request, send):
    # Cette politique reste dans le worker, jamais dans le processus Tk.
    with loading_collections():
        return _run(request, send)


def _run(request, send):
    mode = request['mode']
    if mode == 'retain_report':
        from Models.report_storage import retain_prepared_report
        path = Path(request['report']).resolve()
        if not path.is_relative_to(Path(request['session']).resolve()):
            raise ValueError('Rapport hors de la session')
        send('result', str(retain_prepared_report(path, root=request.get('output_dir'))))
        send('done', {})
        return
    if mode == 'omega_reading':
        from Models.omega_parallel import read_claimed
        read_claimed(request['items'], request['session'])
        send('done', {})
        return
    if mode == 'diagnostic_family':
        from Models.diagnostic_parallel import analyze_family, read_projection, read_text_projection
        started = time.perf_counter()
        claim_directory = None
        if 'trace_source' in request:
            filepath, size, modified = request['trace_source']
            path = Path(filepath)
            before = path.stat()
            if (before.st_size, before.st_mtime_ns) != (size, modified):
                raise OSError('La trace a changé avant la lecture des diagnostics')
            origin, lines = request['trace_origin'], read_text_projection(filepath)
            after = path.stat()
            if (after.st_size, after.st_mtime_ns) != (size, modified):
                raise OSError('La trace a changé pendant la lecture des diagnostics')
            claim_directory = Path(request['session'])
        else:
            origin, lines = read_projection(request['projection'])
        loaded = time.perf_counter()
        result = analyze_family(request['family'], lines, origin, claim_directory=claim_directory)
        computed = time.perf_counter()
        if request.get('family_output'):
            destination = Path(request['family_output']).resolve()
            if not destination.is_relative_to(Path(request['session']).resolve()):
                raise OSError('Résultats diagnostiques hors de la session active')
            temporary = destination.with_suffix('.tmp')
            with temporary.open('wb') as output:
                pickle.dump(result, output, protocol=pickle.HIGHEST_PROTOCOL)
            temporary.replace(destination)
            send('stored_family_result', None)
        else:
            send('family_result', result)
        send('done', {'timings': {'lecture_projection': loaded - started,
                                 'calcul': computed - loaded,
                                 'transmission': time.perf_counter() - computed}})
        return
    if mode == 'segment_analysis':
        from Models.group_analysis import analyze_segment
        previous = [None, 0.0]
        previous_detail = [None, 0.0]

        def progress(*payload):
            now = time.perf_counter()
            if payload[:2] != previous[0] or now - previous[1] >= 0.2:
                send('segment_progress', payload)
                previous[:] = [payload[:2], now]

        def detail(phase, done, total, task):
            now = time.perf_counter()
            if phase != previous_detail[0] or done == total or now - previous_detail[1] >= .1:
                send('segment_detail', (phase, request['source_id'], done, total, task))
                previous_detail[:] = [phase, now]

        result = analyze_segment(request['store'], request['segment'], request['origin'],
            request['index'], request['total'], request['name'], progress,
            progress_detail=detail if request.get('detail_enabled') else None)
        send('segment_result', result)
        send('done', {})
        return
    if mode in ('folder_catalog', 'folder_group'):
        _run_native_folder(request, send)
        return
    if mode in ('business', 'report', 'measurement_references'):
        with FrameStore(request['store']) as frames:
            if mode == 'business':
                from Models.group_analysis import build_group_business_events
                items = build_group_business_events(frames, frames.read_events(), request['belt'])
                for start in range(0, len(items), 500):
                    send('items', items[start:start + 500])
                send('navigation', LineIndex(items))
            elif mode == 'measurement_references':
                from Models.measurement_analysis import reference_page
                page = reference_page(frames.read_measurements(), request['axis'], request['side'],
                                      request.get('page', 0), request.get('barcode', ''))
                for sample in page.get('samples', []) + page.get('representatives', []):
                    source_lines = set(sample['sources'].values()) - {0}
                    sample['context'] = []
                    for line in sorted(source_lines):
                        frame = frames[frames.frame_index_for_line(line)]
                        sample['context'].extend({'line': n, 'text': text} for n, text, *_ in frame.raw_lines if n == line)
                send('result', page)
            else:
                from Models.diagnostic_report import write_diagnostic_report
                from Models.omega_analysis import analyze_rangements
                from Models.omega_parallel import OmegaReading
                output_dir = Path(request['output_dir']) if request.get('output_dir') else None
                metadata = frames.source_metadata
                sources = metadata.get('sources') or ([metadata] if metadata.get('filepath') else [])
                from Models.alpha_database import find_database, read_database
                database = find_database(sources, metadata.get('identity'))
                with ThreadPoolExecutor(1) as pool:
                    if database:
                        from Models.worker_process_tree import own_process_tree
                        # Une annulation arrête aussi le lecteur 32 bits et libère la copie de session.
                        own_process_tree()
                        # Le lecteur Access attend dans un autre processus : Oméga avance pendant ce temps.
                        reading = pool.submit(read_database, database, request.get('session'), sources)
                    with OmegaReading(request.get('session'), request.get('resource_policy')) as omega:
                        robot_outcomes = (analyze_rangements(sources, request.get('omega_paths', ()),
                                                            include_alpha_only=False, reading=omega)
                                          if sources else None)
                    alpha_database = reading.result() if database else None
                path = write_diagnostic_report(request['incidents'], output_dir=output_dir, frames=frames,
                                               source_name=request.get('source_name', ''), robot_outcomes=robot_outcomes,
                                               alpha_database=alpha_database)
                send('result', str(path.resolve()))
        send('done', {})
        return

    path = Path(request['path']).resolve()
    files = [path] if mode == 'file' else find_trace_files(path)
    timings = {}
    segments = [{'id': str(item), 'weight': max(item.stat().st_size, 1)} for item in files]
    for number, filepath in enumerate(files):
        filename = filepath.name
        title = f'Analyse de la trace : {filename}' if mode == 'file' else f'Analyse du dossier : {path.name}'
        suffix = '' if mode == 'file' else f' ({number + 1}/{len(files)} : {filename})'

        def step(key, detail):
            send('step', (title, detail + suffix, key))

        def measure(key, operation):
            started = time.perf_counter()
            result = operation()
            timings[key] = timings.get(key, 0.0) + time.perf_counter() - started
            return result

        emitter = ProgressEmitter(send, str(filepath), segments[number]['weight'])
        emitter.emit('read', 'Lecture et construction', force=True, segments=segments)

        def progress(done, total):
            emitter.emit('read', 'Lecture et construction', done, total, 'octets')

        step('read', 'Lecture et construction...')
        stat = filepath.stat()
        entry = {'filepath': str(filepath), 'name': filename,
                 'modified_ts': stat.st_mtime, 'parse_error': '', 'store': None}
        source_metadata = {}
        directory = Path(request['session']) / f'entry-{number}'
        collector = SegmentCollector(unique_lines=True)

        policy = request.get('resource_policy') or {}
        origin = read_trace_origin(filepath)
        early = parallel = None
        with ExitStack() as scope:
            if policy.get('max_workers', 1) > 1:
                from Models.diagnostic_parallel import DiagnosticExecution
                if mode == 'file':
                    source = (str(filepath), stat.st_size, stat.st_mtime_ns)
                    early = scope.enter_context(DiagnosticExecution(
                        collector.lines, origin, directory, policy, trace_source=source))
            try:
                frames = iter_frames(str(filepath), progress_cb=progress, min_dt=0.0,
                                     source_metadata_output=source_metadata, _borrow_for_loading=True)
                count = measure('lecture_construction_stockage', lambda: write_frame_store_iter(
                    frames, directory, source_metadata=source_metadata, track_navigation=mode == 'file',
                    parser_frames=True, collect_frame=collector.consume))
            except Exception as exc:
                if mode == 'file':
                    raise
                entry['parse_error'] = str(exc)
                send('entry', entry)
                send('entry_done', {'frames': 0, 'events': 0, 'diagnostics': 0, 'references': 0})
                continue
            measurements = measure('finalisation_mesures', collector.finish)
            events = collector.events
            emitter.emit('read', 'Lecture et construction', state='done')
            step('diagnostic', 'Analyse diagnostic...')
            emitter.emit('diagnostic', 'Diagnostics', force=True)
            camera_report = {}
            trace_metadata = {}
            if early is None and policy.get('max_workers', 1) > 1:
                parallel = scope.enter_context(DiagnosticExecution(collector.lines, origin, directory, policy))
            elif early is not None and early.tasks:
                current_stat = filepath.stat()
                if (current_stat.st_size, current_stat.st_mtime_ns) == (stat.st_size, stat.st_mtime_ns):
                    parallel = early
            with FrameStore(directory) as frames:
                diagnostics = measure('diagnostics', lambda: build_diagnostics(
                    frames, events, measurements, camera_report_output=camera_report,
                    trace_origin=origin, trace_metadata_output=trace_metadata,
                    line_states=collector.lines, state_incidents=collector.states.finish(),
                    parallel_execution=parallel,
                    progress_cb=lambda task, done, total: emitter.emit(
                        'diagnostic', task, done, total, 'parcours')))
                if parallel:
                    timings['projection_parallele'] = parallel.timings['projection']
                    for family, values in parallel.timings.items():
                        if isinstance(values, dict):
                            for name, duration in values.items():
                                timings[f'parallele_{family}_{name}'] = duration
        emitter.emit('diagnostic', 'Diagnostics', state='done')
        step('references', 'Finalisation des references...')
        emitter.emit('references', 'References', force=True)
        references = measure('references', lambda: collector.references.finish(events)) if mode == 'file' else []
        health_observations = measure('radar', lambda: collector.health.finish(diagnostics, collector.lines, origin))
        emitter.emit('references', 'References', state='done')
        del collector
        step('display', 'Preparation du viewer...')
        emitter.emit('display', 'Stockage des resultats', done=0, total=4, force=True)
        from Models.folder_catalog import read_source_identity
        source_metadata['identity'] = measure('identite', lambda: read_source_identity(filepath))
        source_metadata['filepath'] = str(filepath.resolve())
        source_metadata['source_stat'] = (stat.st_size, stat.st_mtime_ns)
        started = time.perf_counter()
        update_store_metadata(directory, measurement_summary=measurements['summary'],
                              trace_period=trace_metadata, source_metadata=source_metadata,
                              health_observations=health_observations)
        with (directory / 'camera_report.pkl').open('wb') as output:
            pickle.dump(camera_report, output, protocol=pickle.HIGHEST_PROTOCOL)
        with (directory / 'measurements.pkl').open('wb') as output:
            pickle.dump(measurements, output, protocol=pickle.HIGHEST_PROTOCOL)
        del measurements
        with (directory / 'events.pkl').open('wb') as output:
            pickle.dump(events, output, protocol=pickle.HIGHEST_PROTOCOL)
        timings['stockage_resultats'] = timings.get('stockage_resultats', 0.) + time.perf_counter() - started
        entry['store'] = str(directory)
        entry['navigation'] = measure('navigation', lambda: prepare_navigation(events, diagnostics, references))
        emitter.emit('display', 'Transmission des resultats', done=1, total=4, force=True)
        measure('transmission', lambda: _send_entry(send, entry, count, events, diagnostics, references,
                                                    stored_entry=request.get('stored_entry', False)))
    send('done', {'mode': mode, 'directory': str(path), 'timings': timings})


def _run_native_folder(request, send):
    from Models.native_folder import run_native, native_frames
    from Models.frame_store import write_frame_store_iter
    from Models.worker_process_tree import own_process_tree
    own_process_tree()

    timings = {}
    native_enabled = os.environ.get('TRACE_ALPHA_FOLDER_ENGINE', 'python').lower() == 'rust'
    started = time.perf_counter()
    title = 'Identification des Alpha et pharmacies'
    catalog_emitter = ProgressEmitter(send)
    group_emitters = {}
    if request['mode'] == 'folder_catalog':
        catalog_emitter.emit('read', 'Identification des traces', force=True)

    def message(kind, payload):
        if kind == 'progress':
            value = (payload.get('ratio', payload.get('done', 0) / max(payload.get('total', 1), 1))
                     if isinstance(payload, dict) else payload)
            if request['mode'] == 'folder_catalog':
                catalog_emitter.emit('read', 'Identification des traces', value, 1, 'fichiers')
            else:
                for emitter in group_emitters.values():
                    emitter.emit('read', 'Lecture native', .4 * value, 1, 'octets')

    send('step', (title, 'Lecture et classement des traces...', 'read'))
    if request['mode'] == 'folder_catalog':
        if native_enabled:
            catalog = run_native('catalog', request['path'], request['session'], on_message=message)
        else:
            from Models.folder_catalog import catalog_folder
            catalog = catalog_folder(request['path'], lambda ratio: catalog_emitter.emit(
                'read', 'Identification des traces', ratio, 1, 'fichiers'))
        catalog_emitter.emit('read', 'Identification des traces', state='done')
        send('catalog', catalog)
        send('done', {'timings': {'catalogue': time.perf_counter() - started}})
        return

    from Models.group_analysis import analyze_group
    group = request['group']
    title = group['label']
    directory = Path(request['session']) / ('group-' + str(group['id']) + '-' + request['job_id'])
    segments = [{'id': str(Path(source.get('filepath') or source['path']).resolve()),
                 'weight': max(source.get('bytes', 1), 1)} for source in group['sources']]
    for segment in segments:
        group_emitters[segment['id']] = ProgressEmitter(send, segment['id'], segment['weight'])
    # Une seule declaration fixe le denominateur avant le premier octet traite.
    next(iter(group_emitters.values())).emit('read', 'Lecture des segments', force=True, segments=segments)
    native = (run_native('parse_group', request['path'], directory / 'native',
                         sources=group['sources'], on_message=message) if native_enabled else {'sources': group['sources']})
    timings['parsing_rust'] = time.perf_counter() - started if native_enabled else 0
    started = time.perf_counter()
    sources = []
    for index, original in enumerate(native['sources']):
        source = dict(original)
        source.setdefault('filepath', source.get('path', ''))
        source.setdefault('name', Path(source['filepath']).name)
        source['filepath'] = str(Path(source['filepath']).resolve())
        emitter = group_emitters[source['filepath']]
        store = directory / f'source-{index}'
        send('step', (title, f'Lecture trace : {index + 1}/{len(native["sources"])} · {source["name"]}', 'read'))
        if native_enabled:
            def converted_frames():
                for position, frame in enumerate(native_frames(source), 1):
                    if position % 500 == 0:
                        emitter.emit('read', 'Conversion des frames', .4 + .4 * position /
                                     max(source.get('frame_count', position), position), 1, 'frames')
                    yield frame
            count = write_frame_store_iter(converted_frames(), store,
                                          source_metadata={'duplicate_ranges': source.get('duplicate_ranges', [])})
        else:
            from Models.folder_catalog import validate_source
            validate_source(source)
            before = Path(source['filepath']).stat()
            metadata = {}
            tick = time.perf_counter()
            def parsing_progress(done, total):
                emitter.emit('read', 'Lecture et construction', .8 * done / max(total, 1), 1, 'octets')

            count = write_frame_store_iter(iter_frames(source['filepath'], min_dt=0.0,
                source_metadata_output=metadata, progress_cb=parsing_progress, _borrow_for_loading=True), store,
                source_metadata=metadata, parser_frames=True)
            timings['lecture_construction_stockage'] = timings.get('lecture_construction_stockage', 0) + time.perf_counter() - tick
            after = Path(source['filepath']).stat()
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise OSError('La trace a changé pendant sa lecture : rouvrez le dossier.')
        emitter.emit('read', 'Segment construit', .8, 1, 'octets', force=True)
        sources.append(dict(source, store=str(store), group_name=title,
                            identity=group.get('identity', {}), raw_line_count=source['line_count']))
        send('step', (title, f'Segment construit : {index + 1}/{len(native["sources"])} ({count} frames)', 'read'))
    timings['conversion'] = time.perf_counter() - started
    started = time.perf_counter()
    send('step', (title, 'Analyse commune des segments...', 'diagnostic'))
    last_step = [None, 0.0]

    def group_progress(phase, index, total, name):
        now = time.perf_counter()
        key = (phase, index)
        if key != last_step[0] or now - last_step[1] >= 0.2:
            label, stage = {'merge': ('Regroupement', 'read'),
                            'analysis': ('Evenements et mesures', 'diagnostic'),
                            'diagnostic': ('Diagnostic', 'diagnostic'),
                            'references': ('References', 'references')}[phase]
            send('step', (title, f'{label} : {index + 1}/{total} · {name}', stage))
            last_step[:] = [key, now]

    def group_detail(phase, source_id, done, total, task):
        group_emitters[source_id].emit(phase, task, done, total, 'frames' if phase == 'read' else 'parcours',
            state='done' if total and done >= total else 'running')

    data = analyze_group(sources, directory / 'analysis', group_progress, timings=timings,
                         parallel=os.name == 'nt' and len(sources) > 1, progress_detail=group_detail,
                         resource_policy=request.get('resource_policy'))
    timings['analyses_python'] = time.perf_counter() - started
    data.update(name=title, modified_ts=0.0, parse_error='')
    events, diagnostics, references = (data.pop(key) for key in ('events', 'diagnostics', 'references'))
    tick = time.perf_counter()
    data['navigation'] = prepare_navigation(events, diagnostics, references)
    timings['navigation'] = time.perf_counter() - tick
    send('step', (title, "Preparation de l'affichage...", 'display'))
    tick = time.perf_counter()
    with FrameStore(data['store']) as frames:
        _send_entry(send, data, len(frames), events, diagnostics, references,
                    stored_entry=request.get('stored_entry', False))
    timings['transmission'] = time.perf_counter() - tick
    send('done', {'timings': timings})


def main(request_path=None) -> None:
    with Path(request_path or sys.argv[1]).open('rb') as source:
        request = pickle.load(source)

    if sys.stdout is None:
        # Le mode Windows sans console conserve le pipe natif herite du parent.
        import ctypes
        from ctypes import wintypes
        import msvcrt
        import os
        get_handle = ctypes.windll.kernel32.GetStdHandle
        get_handle.argtypes = [wintypes.DWORD]
        get_handle.restype = wintypes.HANDLE
        handle = get_handle(-11)
        descriptor = msvcrt.open_osfhandle(handle, os.O_WRONLY | os.O_BINARY)
        output = os.fdopen(descriptor, 'wb', buffering=0)
    else:
        output = sys.stdout.buffer

    def send(kind, payload):
        pickle.dump((request['job_id'], kind, payload), output,
                    protocol=pickle.HIGHEST_PROTOCOL)
        output.flush()

    try:
        run(request, send)
    except Exception as exc:
        send('error', str(exc))
        raise SystemExit(1)


if __name__ == '__main__':
    main()
