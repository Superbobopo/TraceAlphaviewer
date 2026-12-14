"""Reproduit les captures fictives et le PDF du manuel, sans modifier le viewer."""
from __future__ import annotations

import argparse
import copy
import csv
import json
import os
from pathlib import Path
import subprocess
import struct
import sys
import tempfile
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
APP_ROOT = ROOT / 'TraceAlphaViewer'
MANUAL = ROOT / 'docs' / 'manuel-utilisateur'
sys.path.insert(0, str(APP_ROOT))


def fictive_period(frames):
    from datetime import datetime, timedelta
    from Models.robot_drain import trace_period
    start = datetime(2026,2,13,9)
    return trace_period(start, start + timedelta(seconds=frames[-1].timestamp))


def browser_path():
    candidates = [
        Path(os.environ.get('PROGRAMFILES(X86)', 'C:/Program Files (x86)')) / 'Microsoft/Edge/Application/msedge.exe',
        Path(os.environ.get('PROGRAMFILES', 'C:/Program Files')) / 'Microsoft/Edge/Application/msedge.exe',
        Path(os.environ.get('PROGRAMFILES', 'C:/Program Files')) / 'Google/Chrome/Application/chrome.exe',
    ]
    return next((path for path in candidates if path.exists()), None)


def run_browser(browser, url, *arguments):
    from playwright.sync_api import sync_playwright
    options = dict(argument[2:].split('=', 1) for argument in arguments if '=' in argument)
    width, height = map(int, options.get('window-size', '1440,850').split(','))
    with sync_playwright() as playwright:
        preview = playwright.chromium.launch(executable_path=str(browser), headless=True)
        page = preview.new_page(viewport={'width': width, 'height': height})
        try:
            page.goto(url)
            page.evaluate('document.fonts.ready')
            if 'screenshot' in options:
                page.locator('.priorities').wait_for()
                page.screenshot(path=options['screenshot'])
            if 'print-to-pdf' in options:
                page.pdf(path=options['print-to-pdf'], print_background=True,
                         prefer_css_page_size=True, display_header_footer=False)
        finally:
            preview.close()


def demonstration(directory):
    from Models.state import BoxInfo, MachineEvent, MachineState
    from Models.folder_report import _collect_events
    from Models.diagnostic import build_diagnostics
    from Models.reference_index import build_reference_records

    frames = []
    known_cip = '3400000000001'
    active_t5 = []

    def add(text, kind='INFO', severity='info', **values):
        index = len(frames)
        timestamp = index * 2
        hour = f'09:{timestamp // 60:02d}:{timestamp % 60:02d}'
        state = MachineState(line_num=index + 1, timestamp=timestamp, timestamp_str=hour,
            state_T0='MODE-AUTO', state_T1='WAIT-COND', state_T2='WAIT-COND',
            state_tEA_T3='WAIT-COND', state_tT3_T4='WAIT-COND', state_tT4_T5='WAIT-COND',
            state_T5='WAIT-COND', eT0=4, eT1=44, eT2=49, eT3=49, eT4=49, eT5=89)
        state.boxes_on_T5 = copy.deepcopy(active_t5)
        for key, value in values.items():
            setattr(state, key, copy.deepcopy(value))
        raw = f'* 01|{hour}.0 {text}'
        state.raw_lines = [(index + 1, raw)]
        state.events = [MachineEvent(index + 1, timestamp, hour, severity, kind, text)]
        frames.append(state)

    add('DEMONSTRATION - DONNEES FICTIVES POUR LA FORMATION. OUVERTURE DE LA TRACE le 01/06/2026')
    for cycle in range(1, 4):
        barcode = known_cip if cycle < 3 else 'ALPHA-INC-DEMO003'
        name = 'PRODUIT DEMO' if cycle < 3 else 'REFERENCE INCONNUE'
        box = BoxInfo(barcode=barcode, name=name, id_b=100 + cycle,
            identified_barcode=barcode if cycle < 3 else '', identified_name=name if cycle < 3 else '',
            identity_line=len(frames)+1 if cycle < 3 else 0, identity_source='CB2',
            camera_identity_line=len(frames)+1 if cycle < 3 else 0, camera_identity_source='CB2',
            bdd_reference=barcode if cycle < 3 else '', bdd_source_line=len(frames)+1,
            measured_t4_line=len(frames)+1, measured_t5_line=len(frames)+1, measured_height_line=len(frames)+1,
            length_mm=70, width_mm=40, height_mm=25,
            bdd_length_mm=70, bdd_width_mm=40, bdd_height_mm=25,
            measured_t4_length_mm=70, measured_t5_width_mm=40,
            measured_t5_height_mm=25, measured_t5_length_mm=70)
        add(f'Boite idB:{box.id_b} sur EA ref:{barcode}', 'TRANSFERT', box_in_EA=box, C4=1)
        add(f'CB1: ajout Hist_LectCB pour la boite n{cycle} {1 if cycle < 3 else 0}code(s) lu(s)', 'CAMERA')
        add(f'idCB1: --> Ref:{barcode}', 'CAMERA')
        add(f"tEA-T3: demande le transfert de EA->T3 '{barcode}' ...", 'TRANSFERT', box_on_T3=box, C5=1, eT3=43)
        add(f'CB2: ajout Hist_LectCB pour la boite n{cycle} {1 if cycle < 3 else 0}code(s) lu(s)', 'CAMERA')
        add(f'idCB2: --> Ref:{barcode}', 'CAMERA')
        add(f'idCB2: (Nboite= {box.id_b})', 'CAMERA')
        add(f"tT3/T4: demande le transfert de T3->T4 '{barcode}' ...", 'T4', box_on_T4=box, C6=1, pT4=120, eT4=43)
        box.id_alpha = 200 + cycle
        box.x_pos = 942 + (cycle - 1) * 200
        box.t5_visual_x_pos = box.x_pos
        box.measurement_status = 'ok' if cycle < 3 else ''
        active_t5.append(box)
        add(f"Creation de la boite '{barcode}' {'PRODUIT DEMO' if cycle < 3 else '-unknow'} x={box.x_pos} (40x25x70) IdA:{box.id_alpha}", 'T5')
        add(f'AjoutBtT5.idA{box.id_alpha}.idB{box.id_b}', 'T5', C9=1, eT5=8)
        add(f"MAJ (APRES-MESURE-LARG) bt IdA:{box.id_alpha} '{barcode}' nvlle lxH:40x25 [x70] X:{box.x_pos}",
            'T5', C9=1, eT5=89)
    for _ in range(3):
        add('InitMachine: demande initialisation de T4 - controle C6', 'T4', 'warning', C6=1, eT4=1)
    add('T4 en erreur eT:-18 - Err: index non trouve', 'ERREUR', 'error', C6=1, eT4=-18)
    add('Robot prend IdA=201 X:942', 'BOITE')
    active_t5.pop(0)
    add('Fin de la demonstration - retour au repos', 'T5')
    path = directory / 'Demonstration - donnees fictives.old'
    path.write_text('\n'.join(frame.raw_lines[0][1] for frame in frames) + '\n', encoding='latin-1')
    events = _collect_events(frames)
    diagnostics = build_diagnostics(frames, events)
    records = build_reference_records(frames, events)
    if len([record for record in records if record.barcode == known_cip]) != 2:
        raise AssertionError('La demonstration doit distinguer deux cycles du meme CIP')
    if not any(incident.code == 'INIT-C6' for incident in diagnostics):
        raise AssertionError('La demonstration doit comporter le diagnostic INIT-C6')
    return path, frames, events, diagnostics, records


def captures(viewer_only=False, loading_only=False, home_loading_only=False):
    import customtkinter as ctk
    if sys.platform != 'win32':
        raise RuntimeError('Les captures natives de ce manuel necessitent Windows')
    from PIL import ImageGrab
    from Main import TraceAlphaViewer
    from Models.loading_client import LoadingSession
    from Models.diagnostic_report import write_diagnostic_report
    from Views.traceView import TraceView
    from Views.alphaFolderView import AlphaFolderView

    assets = MANUAL / 'assets'
    assets.mkdir(parents=True, exist_ok=True)
    session = LoadingSession()
    path, frames, events, diagnostics, records = demonstration(session.directory)
    app = TraceAlphaViewer()
    # Garder la fenetre derriere les applications et sans activation.
    app.withdraw()
    app.geometry('900x860+10+10')
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL('user32')
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    hwnd = user32.GetAncestor(app.winfo_id(), 2)
    style = user32.GetWindowLongPtrW(hwnd, -20)
    user32.SetWindowLongPtrW(hwnd, -20, (style | 0x08000080) & ~0x00040000)
    user32.SetWindowPos.argtypes = [wintypes.HWND,wintypes.HWND,ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_int,wintypes.UINT]
    app.deiconify()
    user32.SetWindowPos(hwnd, 1, 0, 0, 0, 0, 0x0013)
    errors = []
    app.report_callback_exception = lambda *args: errors.append(str(args[1]))
    metadata = {}

    def pump(predicate=lambda: True, timeout=10):
        deadline = time.monotonic() + timeout
        app.update()
        while not predicate() and time.monotonic() < deadline:
            app.update()
            time.sleep(0.005)
        if not predicate() or errors:
            raise AssertionError(errors or 'La preparation de la capture ne se termine pas')

    def photograph(name, settle=True):
        if settle:
            # CTkTabview termine le changement d'onglet dans un callback a 100 ms.
            ready_at = time.monotonic() + 0.2
            pump(lambda: time.monotonic() >= ready_at)
        pump()
        app.update_idletasks()
        image = ImageGrab.grab(window=app.winfo_id())
        if image.convert('RGB').getextrema() == ((255,255),(255,255),(255,255)):
            raise AssertionError('Capture HWND vide')
        image.save(assets / f'{name}.png')
        metadata[name] = {'width': image.width, 'height': image.height}
        print(f'Capture : {name}', flush=True)

    try:
        if not loading_only:
            ready_at = time.monotonic() + 1.1
            pump(lambda: time.monotonic() >= ready_at)
            photograph('accueil')
        home = app.main_view
        with patch.object(home, '_poll_loading', return_value=None):
            home._load(str(path))
            # Retenir une vraie observation avant de laisser le viewer s'ouvrir.
            observed = [False]

            def diagnostic_started():
                from queue import Empty
                if observed[0]:
                    return True
                try:
                    kind, payload = home._load_task.results.get_nowait()
                except Empty:
                    return False
                if kind == 'progress':
                    home._accept_progress(payload)
                    observed[0] = isinstance(payload, dict) and payload.get('phase') == 'diagnostic'
                elif kind == 'step':
                    home._set_progress_text(*payload)
                elif kind == 'error':
                    raise AssertionError(payload)
                else:
                    raise AssertionError('La progression diagnostic attendue est absente')
                return observed[0]

            pump(diagnostic_started, timeout=20)
            home._render_progress(force=True)
            photograph('chargement', settle=False)
        if loading_only or home_loading_only:
            manifest = assets / 'captures.json'
            previous = json.loads(manifest.read_text(encoding='utf-8')) if manifest.exists() else {}
            previous.update(metadata)
            manifest.write_text(json.dumps(previous, indent=2), encoding='utf-8')
            return
        home._poll_loading()
        pump(lambda: isinstance(app.main_view, TraceView))
        pump(lambda: not app.main_view._trace_panel._loading)
        # Les etats fictifs sont injectes dans les vrais widgets de l'application.
        view = TraceView(app, str(path), frames, events=events, diagnostics=diagnostics, references=records)
        app.switch_view(view)
        # Conserver le cadrage des reperes du manuel, independant de la taille de demarrage.
        app.geometry('1780x1000+10+10')
        pump(lambda: not view._trace_panel._loading)
        view._go_to(24)
        photograph('vue-ensemble')
        view._analysis_tabs.set('Capteurs & Tapis')
        photograph('capteurs')
        view._analysis_tabs.set('References')
        view._reference_panel._search_var.set('3400000000001')
        pump(lambda: not view._reference_panel.loading)
        assert len(view._reference_panel._visible_records) == 2
        photograph('references')
        view._on_reference_click(view._reference_panel._visible_records[1])
        assert view._frames[view._idx].line_num == view._reference_panel._visible_records[1].first_line
        view._reference_panel._search_var.set('')
        view._reference_panel._toggle_unknown_filter()
        assert len(view._reference_panel._visible_records) == 1
        photograph('unknown')
        assert not view._trace_panel._search_visible
        assert view._slider.winfo_x() + view._slider.winfo_width() <= view._btn_search.winfo_x()
        assert view._btn_search.winfo_x() + view._btn_search.winfo_width() <= view._btn_details.winfo_x()
        controls = [view._slider, view._btn_prev_error, view._btn_next_error,
                    view._btn_search, view._btn_details, view._lbl_time]
        assert all(left.winfo_x() + left.winfo_width() <= right.winfo_x()
                   for left, right in zip(controls, controls[1:]))
        for label in ('Err◄', 'Err►'):
            assert sum(getattr(widget, 'cget', lambda key: '')('text') == label
                       for widget in view._btn_search.master.winfo_children()
                       if isinstance(widget, ctk.CTkButton)) == 1
        view._btn_search.invoke()
        assert view._trace_panel._search_visible
        view._trace_panel._search_var.set('3400000000001')
        pump(lambda: view._trace_panel._search_job is None)
        assert view._trace_panel._search_matches
        view._trace_panel._navigate_search(1)
        photograph('recherche-trace')
        view._toggle_trace_search()
        view._analysis_tabs.set('Diagnostic')
        view._diagnostic_panel._show_global_summary()
        photograph('diagnostic-global')
        incident = next(item for item in diagnostics if item.code == 'INIT-C6')
        view._on_incident_click(incident)
        view._diagnostic_panel._show_details(incident)
        photograph('diagnostic-detail')
        view._analysis_tabs.set('Erreur')
        view._go_start()
        view._btn_next_error.invoke()
        assert view._current_error_line is not None
        first_error = view._current_error_line
        view._btn_prev_error.invoke()
        assert view._current_error_line == view._error_events[-1].line_num
        view._btn_next_error.invoke()
        assert view._current_error_line == first_error
        photograph('erreurs')
        view._analysis_tabs.set('Evenements')
        view._event_panel._set_belt_filter('T5')
        pump(lambda: not view._event_panel.loading)
        assert view._event_panel._visible_events
        photograph('evenements')
        if viewer_only:
            manifest = assets / 'captures.json'
            previous = json.loads(manifest.read_text(encoding='utf-8'))
            previous.update(metadata)
            manifest.write_text(json.dumps(previous, indent=2), encoding='utf-8')
            return
        view._go_end()
        assert view._idx == len(frames) - 1
        view._go_start()
        view._set_speed(0.5)
        view._start_playback()
        pump()
        view._stop_playback()
        assert not view._playing
        view._set_speed(1)

        report_paths = []
        def report_writer(incidents, frames=None, **kwargs):
            return write_diagnostic_report(incidents, output_dir=session.directory / 'reports', frames=frames,
                                           trace_period=fictive_period(frames), **kwargs)
        with patch('Widgets.diagnostic_panel.write_diagnostic_report', side_effect=report_writer), \
             patch('Widgets.diagnostic_panel.webbrowser.open', side_effect=lambda uri, **kwargs: report_paths.append(uri)):
            view._diagnostic_panel._open_web_report()
            pump(lambda: bool(report_paths))
        report = next((session.directory / 'reports').glob('diagnostic_report_*.html'))
        browser = browser_path()
        if not browser:
            raise RuntimeError('Edge ou Chrome est requis pour capturer le rapport')
        run_browser(browser, report.as_uri(), '--window-size=1440,850',
                    f'--screenshot={assets / "rapport.png"}')
        if not (assets / 'rapport.png').exists():
            raise RuntimeError('La capture du rapport est absente')
        metadata['rapport'] = {'width': 1440, 'height': 850}
        from Tools.validate_measurement_report import product_samples
        from Models.diagnostic import build_diagnostics
        from playwright.sync_api import sync_playwright
        recurring = product_samples([('FICTIF-A',[-4]*6+[-5]*4+[-3]*3+[-8,10]),
                                     ('FICTIF-B',[-4]*6+[-5]*4+[-3]*3),
                                     ('FICTIF-C',[0]*9)])
        example = write_diagnostic_report(build_diagnostics(recurring,[]),
            output_dir=session.directory / 'recurrence',frames=recurring,source_name='DECALAGES FICTIFS')
        with sync_playwright() as playwright:
            preview = playwright.chromium.launch(channel='msedge',headless=True)
            page = preview.new_page(viewport={'width':1440,'height':1080})
            page.goto(report.as_uri())
            page.locator('.priority-grid').screenshot(path=str(assets/'priorites.png'))
            page.locator('.priority-heading').screenshot(path=str(assets/'compteur-unknown.png'))
            page.locator('[data-diagnostic-select^="INIT-C6:"]').click()
            series = page.locator('details[data-group^="INIT-C6:"]')
            series.locator('.incident-series').first.screenshot(path=str(assets/'serie-rapport.png'))
            page.goto(example.as_uri())
            page.locator('.axis-grid').screenshot(path=str(assets/'decalages.png'))
            preview.close()
        from PIL import Image
        with Image.open(assets/'priorites.png') as picture:
            metadata['priorites'] = {'width':picture.width,'height':picture.height}
        with Image.open(assets/'decalages.png') as picture:
            metadata['decalages'] = {'width':picture.width,'height':picture.height}
        for name in ('compteur-unknown', 'serie-rapport'):
            with Image.open(assets / f'{name}.png') as picture:
                metadata[name] = {'width':picture.width,'height':picture.height}
        from Tools.validate_orientation_categories import category_frames
        rotated = category_frames()[:10]
        orientation_report = write_diagnostic_report(build_diagnostics(rotated,[]),
            output_dir=session.directory/'orientations',frames=rotated,source_name='ORIENTATIONS FICTIVES')
        with sync_playwright() as playwright:
            preview = playwright.chromium.launch(channel='msedge',headless=True)
            page = preview.new_page(viewport={'width':1440,'height':1080})
            page.goto(orientation_report.as_uri())
            page.locator('.orientations').screenshot(path=str(assets/'orientations.png'))
            preview.close()
        with Image.open(assets/'orientations.png') as picture:
            metadata['orientations'] = {'width':picture.width,'height':picture.height}
        from Tools.validate_reference_absent import frames_for, cycle_lines
        fictive = frames_for(cycle_lines(1, missing=(2,)))
        reference_report = write_diagnostic_report(build_diagnostics(fictive, []),
            output_dir=session.directory/'references-absentes', frames=fictive, source_name='REFERENCE ABSENTE FICTIVE')
        with sync_playwright() as playwright:
            preview = playwright.chromium.launch(channel='msedge', headless=True)
            page = preview.new_page(viewport={'width':1440, 'height':1080})
            page.goto(reference_report.as_uri())
            page.locator('[data-diagnostic-select^="REFERENCE_ABSENT:"]').click()
            page.locator('details[data-group^="REFERENCE_ABSENT:"]').screenshot(path=str(assets/'references-absentes.png'))
            preview.close()
        with Image.open(assets/'references-absentes.png') as picture:
            metadata['references-absentes'] = {'width':picture.width,'height':picture.height}
        other_path = session.directory / 'Demonstration - autre jour.old'
        other_path.write_text(path.read_text(encoding='latin-1'), encoding='latin-1')
        groups = []
        for index, (source, number, pharmacy) in enumerate(((path, '031', 'Lahlou'), (other_path, '009', 'Motte'))):
            groups.append({'id': f'group-{index:06}', 'label': f'Alpha {number} — Pharmacie {pharmacy}',
                           'identity': {'alpha_database': f'BASEALPHA_#2025.{number}.MDB',
                                        'pharmacy_database': f'BASEFIC{pharmacy.upper()}.MDB'},
                           'sources': [{'filepath': str(source), 'line_count': len(frames)}],
                           'duplicates': [], 'start': '2026-02-13T09:00:00',
                           'end': '2026-02-13T09:01:00', 'status': 'ready', 'issues': []})
        folder = AlphaFolderView(app, 'Dossier de demonstration', {'groups': groups}, session)
        folder._cache = {index: {'filepath': str(source), 'name': groups[index]['label'],
                                'frames': frames, 'events': events, 'diagnostics': diagnostics,
                                'references': records} for index, source in enumerate((path, other_path))}
        app.switch_view(folder)
        pump(lambda: folder._prepared)
        with patch.object(folder, '_open_selected', return_value=None):
            folder._tree.selection_set('0')
            pump(lambda: folder._selected == 0)
        photograph('dossier')
        with patch('Views.alphaFolderView.filedialog.asksaveasfilename', return_value=str(session.directory / 'rapport-demo.csv')):
            folder._export_csv()
        pump(lambda: (session.directory / 'rapport-demo.csv').exists() and not folder._exporting)
        with (session.directory / 'rapport-demo.csv').open(encoding='utf-8-sig', newline='') as source:
            rows = list(csv.DictReader(source))
        assert rows and any(row['type'] == 'diagnostic' for row in rows)
        folder._open_selected()
        pump(lambda: isinstance(app.main_view, TraceView))
        app.main_view._close()
        pump(lambda: app.main_view is folder)
        (assets / 'captures.json').write_text(json.dumps(metadata, indent=2), encoding='utf-8')
        print(f'Parcours verifies : {len(frames)} frames, {len(diagnostics)} diagnostics, {len(records)} references', flush=True)
    finally:
        app.destroy()
        session.close()
        if not session.cleaned.wait(15) or session.cleanup_error:
            raise RuntimeError(f'Nettoyage incomplet : {session.cleanup_error}')


def robot_capture():
    from datetime import datetime
    from Models.state import MachineState
    from Models.diagnostic import build_diagnostics
    from Models.diagnostic_report import write_diagnostic_report
    from playwright.sync_api import sync_playwright
    assets = MANUAL / 'assets'
    (ROOT / 'build').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / 'build', prefix='manual-robot-') as directory:
        frames = []
        for i in range(10):
            texts = ['OMEGA:T5-DEL-PACK@Ok@' + str(100 + i),
                     'OMEGA:T5-DemVidageComplet',
                     'T5v: Une demande de vidage complet de T5 est demandee ...',
                     'Suppression de toutes les boites/goul. en attente sur le tampon: X99 ...']
            texts += [f'- supp. de T5 la boite Id:{200 + i * 3 + j} ref:PRODUIT-FICTIF lot:DEMO' for j in range(3)]
            texts += ['envoi en UDP la liste des boites valides sur T5.  0 boite(s)']
            for offset, text in enumerate(texts):
                line = len(frames) + 1
                frames.append(MachineState(line_num=line, timestamp=i * 600 + offset / 10,
                    timestamp_str=f'13|{9 + i // 6:02d}:{i % 6 * 10:02d}:00', raw_lines=[(line, text)]))
        report = write_diagnostic_report(build_diagnostics(frames, [], trace_origin=datetime(2026,2,13,9)), Path(directory), frames,
                                         source_name='DEMONSTRATION ROBOT - DONNEES FICTIVES')
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel='msedge', headless=True)
            page = browser.new_page(viewport={'width':1200, 'height':900})
            page.goto(report.as_uri())
            page.locator('[data-diagnostic-select^="DemVidageComplet:"]').click()
            alert = page.locator('details[data-group^="DemVidageComplet:"]')
            alert.screenshot(path=str(assets / 'vidage-robot.png'))
            page.set_viewport_size({'width':1000, 'height':900})
            page.locator('.priority-grid').screenshot(path=str(assets / 'priorite-robot.png'))
            browser.close()
        metadata = json.loads((assets / 'captures.json').read_text(encoding='utf-8'))
        width, height = struct.unpack('>II', (assets / 'vidage-robot.png').read_bytes()[16:24])
        metadata['vidage-robot'] = {'width':width, 'height':height}
        width, height = struct.unpack('>II', (assets / 'priorite-robot.png').read_bytes()[16:24])
        metadata['priorite-robot'] = {'width':width, 'height':height}
        (assets / 'captures.json').write_text(json.dumps(metadata, indent=2), encoding='utf-8')


def unknown_capture():
    from Models.diagnostic_report import write_diagnostic_report
    from playwright.sync_api import sync_playwright
    assets = MANUAL / 'assets'
    (ROOT / 'build').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / 'build', prefix='manual-unknown-') as directory:
        _, frames, _, incidents, _ = demonstration(Path(directory))
        class IdentifiedFrames(list):
            source_metadata = {'identity': {'alpha_database': 'BASEALPHA_#2025.031.MDB',
                'pharmacy_database': 'BASEFICDEMONSTRATION.MDB', 'alpha_number': '031',
                'pharmacy': 'Démonstration'}}
        frames = IdentifiedFrames(frames)
        report = write_diagnostic_report(incidents, Path(directory), frames,
                                         source_name='DEMONSTRATION - DONNEES FICTIVES', trace_period=fictive_period(frames))
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel='msedge', headless=True)
            page = browser.new_page(viewport={'width':1440, 'height':850})
            page.goto(report.as_uri())
            page.screenshot(path=str(assets / 'rapport.png'))
            page.locator('.priority-heading').screenshot(path=str(assets / 'compteur-unknown.png'))
            browser.close()
    metadata = json.loads((assets / 'captures.json').read_text(encoding='utf-8'))
    for name in ('rapport', 'compteur-unknown'):
        width, height = struct.unpack('>II', (assets / f'{name}.png').read_bytes()[16:24])
        metadata[name] = {'width':width, 'height':height}
    (assets / 'captures.json').write_text(json.dumps(metadata, indent=2), encoding='utf-8')


def layout_captures():
    from Tools.validate_orientation_categories import category_frames
    from Models.diagnostic import build_diagnostics
    from Models.diagnostic_report import write_diagnostic_report
    from playwright.sync_api import sync_playwright
    unknown_capture()
    robot_capture()
    assets = MANUAL / 'assets'
    with tempfile.TemporaryDirectory(dir=ROOT / 'build', prefix='manual-layout-') as directory:
        frames = category_frames()[:10]
        report = write_diagnostic_report(build_diagnostics(frames, []), Path(directory), frames,
                                         source_name='ORIENTATIONS FICTIVES')
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel='msedge', headless=True)
            page = browser.new_page(viewport={'width':1440, 'height':1080})
            page.goto(report.as_uri())
            page.locator('.orientations').screenshot(path=str(assets / 'orientations.png'))
            browser.close()
    metadata = json.loads((assets / 'captures.json').read_text(encoding='utf-8'))
    width, height = struct.unpack('>II', (assets / 'orientations.png').read_bytes()[16:24])
    metadata['orientations'] = {'width':width, 'height':height}
    (assets / 'captures.json').write_text(json.dumps(metadata, indent=2), encoding='utf-8')


def pdf():
    browser = browser_path()
    if not browser:
        raise RuntimeError('Edge ou Chrome est requis pour generer le PDF')
    output = MANUAL / 'Bien-demarrer-avec-TraceAlphaViewer.pdf'
    run_browser(browser, (MANUAL / 'index.html').as_uri(),
                '--no-pdf-header-footer', f'--print-to-pdf={output}')
    if not output.is_file() or not output.read_bytes().startswith(b'%PDF-'):
        raise RuntimeError('Le PDF du manuel est absent ou invalide')
    print(f'PDF : {output.relative_to(ROOT)} ({output.stat().st_size} octets)', flush=True)


def signal_capture(sensor):
    from Models.diagnostic import build_diagnostics
    from Models.diagnostic_report import write_diagnostic_report
    from Tools.validate_c2_signal import frames_for, blinking, RELAUNCH, SNAPSHOT
    if sensor == 'C3':
        from Tools.validate_c3_signal import blinking, SNAPSHOT
    from playwright.sync_api import sync_playwright
    assets = MANUAL / 'assets'
    frames = frames_for(blinking() + [(301, RELAUNCH), (302, SNAPSHOT),
        (303, 'InitMachine: demande initialisation de T2'), (304, 'T2: BOITE-LOAD')])
    if sensor == 'C5':
        from Tools.validate_c5_signal import fixture
        frames = frames_for(fixture())
    filename = f'capteur-{sensor.lower()}'
    with tempfile.TemporaryDirectory(dir=ROOT / 'build', prefix=f'manual-{sensor.lower()}-') as directory:
        report = write_diagnostic_report(build_diagnostics(frames, []), Path(directory), frames,
                                         source_name=f'DEMONSTRATION {sensor} - DONNEES FICTIVES')
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel='msedge', headless=True)
            page = browser.new_page(viewport={'width':1200, 'height':900})
            page.goto(report.as_uri())
            page.locator(f'[data-diagnostic-select^="{sensor}_SIGNAL_ANOMALY:"]').click()
            page.locator(f'details[data-group^="{sensor}_SIGNAL_ANOMALY:"] > summary').screenshot(
                path=str(assets / f'{filename}.png'))
            browser.close()
    metadata = json.loads((assets / 'captures.json').read_text(encoding='utf-8'))
    width, height = struct.unpack('>II', (assets / f'{filename}.png').read_bytes()[16:24])
    metadata[filename] = {'width':width, 'height':height}
    (assets / 'captures.json').write_text(json.dumps(metadata, indent=2), encoding='utf-8')


def observation_captures():
    from datetime import datetime
    from Tools.validate_motor_dp import fixture, frames_for
    from Models.diagnostic import build_diagnostics
    from Models.diagnostic_report import write_diagnostic_report
    from playwright.sync_api import sync_playwright
    assets=MANUAL/'assets'
    frames=frames_for(fixture())
    incidents=build_diagnostics(frames,[],trace_origin=datetime(2026,10,21,9))
    metadata=json.loads((assets/'captures.json').read_text(encoding='utf-8'))
    with tempfile.TemporaryDirectory(dir=ROOT/'build',prefix='manual-observations-') as directory:
        report=write_diagnostic_report(incidents,Path(directory),frames,source_name='DEMONSTRATION FICTIVE')
        with sync_playwright() as pw:
            browser=pw.chromium.launch(channel='msedge',headless=True)
            page=browser.new_page(viewport={'width':1200,'height':900})
            page.goto(report.as_uri())
            for code,name in (('MOTOR_COMM','communication-moteurs'),('DP_MISSING','peremption-absente'),('CAMERA_CODE_MODE','mode-lecture')):
                path=assets/f'{name}.png'
                page.locator(f'[data-diagnostic-select^="{code}:"]').click()
                page.locator(f'details[data-group^="{code}:"] > summary').screenshot(path=str(path))
                width,height=struct.unpack('>II',path.read_bytes()[16:24])
                metadata[name]={'width':width,'height':height}
            browser.close()
    (assets/'captures.json').write_text(json.dumps(metadata,indent=2),encoding='utf-8')


def health_capture():
    from Tools.validate_health_radar import NORMAL, ObservedFrames
    from Tools.validate_c2_signal import frames_for
    from Models.diagnostic import DiagnosticIncident
    from Models.diagnostic_report import write_diagnostic_report
    from Models.health_radar import HealthObservationCollector
    from playwright.sync_api import sync_playwright

    frames = ObservedFrames(frames_for([(i, text) for i, text in enumerate(NORMAL) if i != 3]))
    observed = HealthObservationCollector()
    for frame in frames:
        observed.consume(frame.raw_lines[0][1])
    frames.health_observations = dict(observed.finish(), duration_seconds=3600,
        transfers=dict(affected=1,total=100,unattributed_episodes=0,unattributed_transfers=0),
        robot=dict(box_metrics_version=1,rejected_boxes_count=25,robot_picked_boxes_count=1920))
    frames.source_metadata = {'identity': {'pharmacy': 'Démonstration fictive', 'alpha_number': '031'}}
    incidents = [
        DiagnosticIncident('error', 'Entraînement T5 suspecté — exemple fictif', 'T5', 'T5_DRIVE_SUSPECTED',
                           first_line=2, last_line=3, count=1, summary='Mesures finales absentes après transfert.',
                           metrics={'t5_drive_metrics_version': 1, 'cycle_count': 1, 'cycle': {}}),
        DiagnosticIncident('warning', 'Caméra 3 sans lecture — exemple fictif', 'IDENTIF', 'CAM-NO-READ',
                           first_line=1, last_line=1, count=1, summary='Caméra attendue sans lecture observée.'),
        DiagnosticIncident('warning', 'T4 - Index à vérifier — exemple fictif', 'T4', 'INIT-INDEX',
                           first_line=4, last_line=4, count=3, summary='Trois initialisations fictives avec index non libéré.'),
    ]
    path = MANUAL / 'assets' / 'bilan-alpha.png'
    with tempfile.TemporaryDirectory(dir=ROOT / 'build', prefix='manual-health-') as directory:
        report = write_diagnostic_report(incidents, Path(directory), frames=frames,
                                         source_name='BILAN ALPHA — DONNÉES FICTIVES',
                                         trace_period=fictive_period(frames))
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel='msedge', headless=True)
            page = browser.new_page(viewport={'width':1200, 'height':1000})
            page.goto(report.as_uri())
            page.locator('.priorities').screenshot(path=str(path))
            browser.close()
    metadata = json.loads((MANUAL / 'assets' / 'captures.json').read_text(encoding='utf-8'))
    width, height = struct.unpack('>II', path.read_bytes()[16:24])
    metadata['bilan-alpha'] = {'width':width, 'height':height}
    (MANUAL / 'assets' / 'captures.json').write_text(json.dumps(metadata, indent=2), encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--captures', action='store_true', help='Reproduire les captures et verifier les parcours')
    parser.add_argument('--viewer-captures', action='store_true', help='Actualiser uniquement les captures natives du viewer')
    parser.add_argument('--loading-capture', action='store_true', help='Actualiser uniquement la capture fictive du chargement')
    parser.add_argument('--home-loading-captures', action='store_true', help='Actualiser accueil et chargement avec des donnees fictives')
    parser.add_argument('--pdf', action='store_true', help='Generer le PDF depuis le HTML')
    parser.add_argument('--robot-capture', action='store_true', help='Actualiser uniquement la capture fictive de l alerte robot')
    parser.add_argument('--unknown-capture', action='store_true', help='Actualiser uniquement les captures fictives du compteur UNKNOWN')
    parser.add_argument('--layout-captures', action='store_true', help='Actualiser les captures web concernees par la disposition du rapport')
    parser.add_argument('--c5-capture', action='store_true', help='Actualiser la capture fictive du diagnostic C5')
    parser.add_argument('--observation-captures', action='store_true', help='Actualiser les captures fictives moteurs, DP et modes camera')
    parser.add_argument('--health-capture', action='store_true', help='Actualiser la toile fictive du bilan Alpha')
    args = parser.parse_args()
    if not any((args.captures, args.viewer_captures, args.loading_capture, args.home_loading_captures, args.pdf, args.robot_capture, args.unknown_capture, args.layout_captures, args.c5_capture, args.observation_captures, args.health_capture)):
        parser.error('Choisir --captures, --loading-capture, --robot-capture, --unknown-capture, --layout-captures et/ou --pdf')
    if args.captures:
        captures()
    elif args.viewer_captures:
        captures(viewer_only=True)
    elif args.loading_capture:
        captures(loading_only=True)
    elif args.home_loading_captures:
        captures(home_loading_only=True)
    if args.captures or args.robot_capture:
        robot_capture()
        for sensor in ('C2', 'C3'):
            signal_capture(sensor)
    if args.unknown_capture:
        unknown_capture()
    if args.captures or args.c5_capture:
        signal_capture('C5')
    if args.captures or args.observation_captures:
        observation_captures()
    if args.captures or args.health_capture:
        health_capture()
    if args.layout_captures:
        layout_captures()
    if any((args.captures, args.viewer_captures, args.loading_capture, args.home_loading_captures, args.robot_capture, args.unknown_capture, args.layout_captures, args.c5_capture, args.observation_captures)):
        import re
        metadata = json.loads((MANUAL / 'assets' / 'captures.json').read_text(encoding='utf-8'))
        document = MANUAL / 'index.html'
        text = document.read_text(encoding='utf-8')
        def image_size(match):
            tag = match[0]
            name = re.search(r'assets/([^"\s]+)\.png', tag)[1]
            if args.loading_capture and not args.captures and not args.viewer_captures and name != 'chargement':
                return tag
            size = metadata[name]
            for axis in ('width', 'height'):
                tag = re.sub(rf'{axis}="\d+"', f'{axis}="{size[axis]}"', tag)
            return tag
        text = re.sub(r'<image\b[^>]*href="assets/[^"\s]+\.png"[^>]*>', image_size, text)
        document.write_text(text, encoding='utf-8')
    if args.pdf:
        pdf()


if __name__ == '__main__':
    main()
