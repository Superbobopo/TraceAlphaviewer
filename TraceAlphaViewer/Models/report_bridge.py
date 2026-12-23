"""Rapport local et navigation bornee vers sa vue source, sans appel Tk."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import chain
from pathlib import Path
from queue import Queue, Full, Empty
import json
import mimetypes
import secrets
import threading
from urllib.parse import urlsplit, unquote
from Models.measurement_navigation import measurement_display_target


class ReportBridge:
    def __init__(self):
        self.commands = Queue(maxsize=32)
        self.closed = threading.Event()
        self.token = secrets.token_urlsafe(32)
        self.reports = {}
        self._registration_lock = threading.Lock()
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def reply(self, code, value):
                data = json.dumps(value, ensure_ascii=False).encode('utf-8')
                self.send_response(code)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.send_header('Content-Length', str(len(data)))
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                try:
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def route(self):
                parts = unquote(urlsplit(self.path).path).split('/')
                if (len(parts) < 4 or parts[1] != bridge.token or
                        self.headers.get('Host') != bridge.address or bridge.closed.is_set()):
                    return None, None
                return bridge.reports.get(parts[2]), '/'.join(parts[3:])

            def do_GET(self):
                report, route = self.route()
                if report is None:
                    self.reply(404, {'error': 'Rapport indisponible pour cette session.'})
                    return
                if route == 'status':
                    self.reply(200, {'connected': not bridge.closed.is_set()})
                    return
                if route == 'view.html':
                    path = report['path']
                elif route.startswith('_next/'):
                    root = (report['path'].parent / '_next').resolve()
                    path = (report['path'].parent / route).resolve()
                    if not path.is_relative_to(root):
                        self.reply(404, {'error': 'Ressource inconnue.'})
                        return
                else:
                    self.reply(404, {'error': 'Ressource inconnue.'})
                    return
                if not path.is_file():
                    self.reply(404, {'error': 'Ressource absente.'})
                    return
                data = path.read_bytes()
                self.send_response(200)
                self.send_header('Content-Type', mimetypes.guess_type(path)[0] or 'application/octet-stream')
                self.send_header('Content-Length', str(len(data)))
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.end_headers()
                try:
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def do_POST(self):
                report, route = self.route()
                if (report is None or route not in ('navigate', 'copy-report') or
                        self.headers.get('Origin') != 'http://' + bridge.address):
                    self.reply(403, {'error': 'Cette liaison ne correspond pas a la session courante.'})
                    return
                if route == 'copy-report':
                    try:
                        from Models.diagnostic_report import build_diagnostic_report_html
                        from Models.report_clipboard import copy_report_file, report_filename
                        with bridge._registration_lock:
                            source = report['path']
                            data_path = source.with_name(source.name.replace('diagnostic_report_', 'report_data_')).with_suffix('.json')
                            payload = json.loads(data_path.read_text(encoding='utf-8'))
                            destination = source.with_name(report_filename(payload))
                            content = build_diagnostic_report_html([], payload=payload).encode('utf-8')
                            number = 1
                            base = destination
                            while True:
                                try:
                                    with destination.open('xb') as output:
                                        output.write(content)
                                    break
                                except FileExistsError:
                                    if destination.read_bytes() == content:
                                        break
                                    number += 1
                                    destination = base.with_stem(f'{base.stem}_{number}')
                            copy_report_file(destination)
                        self.reply(200, {'ok': True})
                    except (OSError, ValueError):
                        self.reply(409, {'error': 'Copie impossible. Vérifiez le presse-papiers et réessayez.'})
                    return
                try:
                    size = int(self.headers.get('Content-Length', '0'))
                    if not 0 < size <= 2048:
                        raise ValueError()
                    request = json.loads(self.rfile.read(size))
                    if not isinstance(request, dict):
                        raise ValueError()
                    target = report['examples'][request['sample_id']]
                    if request.get('axis') is not None:
                        axis = request['axis']
                        if axis not in ('length', 'width', 'height') or not target.get('sample'):
                            raise ValueError('Axe inconnu.')
                        target = dict(target, axis=axis)
                    if target.get('sample'):
                        index, line = measurement_display_target(target['sample'])
                        target = dict(target, frame_index=index, line=line)
                except ValueError as exc:
                    self.reply(400, {'error': str(exc) or 'Exemple inconnu.'})
                    return
                except (KeyError, TypeError):
                    self.reply(400, {'error': 'Exemple inconnu.'})
                    return
                complete = threading.Event()
                result = {}
                try:
                    bridge.commands.put_nowait((target, complete, result))
                except Full:
                    self.reply(429, {'error': 'Le viewer traite deja plusieurs demandes.'})
                    return
                if not complete.wait(5):
                    result.update(error='Le viewer ne repond plus ; rouvrir le rapport depuis la bonne trace.')
                    complete.set()
                self.reply(200 if result.get('ok') else 409, result)

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.daemon_threads = True
        self.address = f'127.0.0.1:{self.server.server_port}'
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def register(self, path):
        with self._registration_lock:
            return self._register(path)

    def _register(self, path):
        path = Path(path).resolve()
        if self.closed.is_set():
            raise RuntimeError('La vue source est fermee.')
        for key, report in self.reports.items():
            if report['path'] == path:
                return f'http://{self.address}/{self.token}/{key}/view.html'
        data_path = path.with_name(path.name.replace('diagnostic_report_', 'report_data_')).with_suffix('.json')
        payload = json.loads(data_path.read_text(encoding='utf-8'))
        examples = {}
        def register_sources(sample, code, first_line):
            for row in sample.get('context', []):
                line = row.get('line')
                key = row.get('navigation_id')
                if isinstance(line, int) and line > 0 and key == f'source:{line}':
                    examples.setdefault(key, {'line': line, 'code': code,
                                             'first_line': first_line, 'source_line': True})
        def register_preview(sample, target):
            if isinstance(sample.get('box_navigation'), dict):
                target['box_navigation'] = sample['box_navigation']
        for group in payload['groups']:
            for sample in group.get('examples', []) + group.get('pick_examples', []):
                examples[sample['id']] = {'line': sample['line'], 'code': group['code'],
                                          'first_line': sample.get('incident_line', group['first_line'])}
                if group['code'] in ('T4_LENGTH', 'T5_WIDTH', 'T5_HEIGHT', 'GLOBAL', 'ORIENTATION'):
                    examples[sample['id']]['sample'] = sample
                register_preview(sample, examples[sample['id']])
                register_sources(sample, group['code'], sample.get('incident_line', group['first_line']))
        for sample in payload.get('measurement_examples', []):
            examples[sample['id']] = {'line': sample['line'], 'code': sample['code'],
                                      'first_line': sample['incident_line'], 'sample': sample}
            register_preview(sample, examples[sample['id']])
            register_sources(sample, sample['code'], sample['incident_line'])
        for rows in chain(payload.get('measurement_exclusion_examples', {}).values(),
                          (family['examples'] for family in payload.get('technical_exclusion_families', {}).values())):
            for sample in rows:
                key = sample.get('navigation_id', '')
                if key.startswith('exclusion-example:') and isinstance(sample.get('box_navigation'), dict):
                    target = {'line': sample['line'], 'code': 'MEASUREMENT_EXCLUDED',
                              'first_line': 0, 'source_line': True}
                    register_preview(sample, target)
                    examples[key] = target
                else:
                    register_sources({'context': [sample]}, 'MEASUREMENT_EXCLUDED', 0)
        for sample in payload.get('unknown', {}).get('examples', []):
            examples[sample['id']] = {'line': sample['line'], 'code': 'UNKNOWN',
                                      'first_line': sample.get('incident_line', 0)}
            register_preview(sample, examples[sample['id']])
            register_sources(sample, 'UNKNOWN', sample.get('incident_line', 0))
        for group in payload.get('robot_pick_examples', {}).values():
            for rows in group.values():
                for sample in rows:
                    key = sample.get('navigation_id', '')
                    if key.startswith('robot-example:') and isinstance(sample.get('box_navigation'), dict):
                        target = {'line': sample['line'], 'code': 'ROBOT_PICK', 'first_line': 0, 'source_line': True}
                        register_preview(sample, target)
                        examples[key] = target
                    else:
                        register_sources({'context': [sample]}, 'ROBOT_PICK', 0)
                    register_sources({'context': sample.get('turntable_steps', [])}, 'ROBOT_PICK', 0)
                    if 't5_proof' in sample:
                        register_sources({'context': [sample['t5_proof']]}, 'ROBOT_PICK', 0)
        estimate = payload.get('alpha_qualified_picks') or payload.get('alpha_storage_estimate') or {}
        alpha_groups = (group['occurrences'] for summary in (estimate, payload.get('before_robot_pick') or {})
                        for groups in summary.get('details', {}).values() for group in groups.values())
        camera_groups = (group['occurrences'] for summary in (estimate, payload.get('before_robot_pick') or {})
                         for group in summary.get('camera_scenarios', {}).values())
        for rows in chain(estimate.get('examples', {}).values(), alpha_groups, camera_groups):
            for sample in rows:
                key = sample.get('navigation_id', '')
                if (key.startswith(('alpha-qualified:', 'alpha-estimate:', 'alpha-before-pick:')) and
                        isinstance(sample.get('box_navigation'), dict)):
                    target = {'line': sample['line'], 'code': 'ROBOT_PICK', 'first_line': 0, 'source_line': True}
                    register_preview(sample, target)
                    examples[key] = target
                else:
                    register_sources({'context': [sample]}, 'ROBOT_PICK', 0)
                register_sources({'context': sample.get('proofs', [])}, 'ROBOT_PICK', 0)
        outcomes = payload.get('robot_outcomes') or {}
        omega_examples = chain(outcomes.get('examples', {}).values(),
                               (family['examples'] for family in
                                outcomes.get('destination_breakdowns', {}).get('returned', {}).values()),
                               (family['examples'] for family in outcomes.get('unknown_followups', {}).values()))
        for rows in omega_examples:
            for sample in rows:
                key = sample.get('navigation_id', '')
                if key.startswith('omega-example:') and isinstance(sample.get('box_navigation'), dict):
                    target = {'line': sample['line'], 'code': 'ROBOT_PICK', 'first_line': 0, 'source_line': True}
                    register_preview(sample, target)
                    examples[key] = target
                else:
                    register_sources({'context': [sample]}, 'ROBOT_PICK', 0)
                line = sample['line']
                replay = {'line': line, 'code': 'ROBOT_PICK', 'first_line': 0, 'source_line': True}
                if key.startswith('omega-example:') and isinstance(sample.get('box_navigation'), dict):
                    register_preview(sample, replay)
                else:
                    replay['rewind_seconds'] = 2
                examples[f'omega-replay:{line}'] = replay
                examples.setdefault(f'source:{line}', {'line': line, 'code': 'ROBOT_PICK',
                                                      'first_line': 0, 'source_line': True})
                if repass := sample.get('repass'):
                    register_sources({'context': [repass]}, 'ROBOT_PICK', 0)
        proofs = list(outcomes.get('authorization_examples', []))
        for threshold in outcomes.get('thresholds', {}).values():
            proofs.extend(threshold.get('proofs', []))
            proofs.extend(threshold.get('valid_proofs', []))
        register_sources({'context': [dict(proof, line=proof['alpha_line']) for proof in proofs
                                     if 'alpha_line' in proof]}, 'ROBOT_PICK', 0)
        repasses = outcomes.get('repasses', {})
        steps = [step for chain in repasses.get('chains', []) for step in chain['steps']]
        steps.extend(repasses.get('unknown_examples', []))
        register_sources({'context': [dict(proof, line=proof['alpha_line']) for step in steps
                                      for proof in step.get('alpha_proof', []) if 'alpha_line' in proof]},
                         'ROBOT_PICK', 0)
        if self.closed.is_set():
            raise RuntimeError('La vue source est fermee.')
        key = secrets.token_urlsafe(12)
        self.reports[key] = {'path': path, 'examples': examples}
        return f'http://{self.address}/{self.token}/{key}/view.html'

    def close(self):
        if self.closed.is_set():
            return
        self.closed.set()
        while True:
            try:
                _, complete, result = self.commands.get_nowait()
            except Empty:
                break
            result.update(error='La trace source est fermee ou remplacee.')
            complete.set()

        def shutdown():
            self.server.shutdown()
            self.server.server_close()
        threading.Thread(target=shutdown, daemon=True).start()
