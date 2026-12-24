"""Lecture facultative d'une copie de la base BASEALPHA d'un Alpha.

La base d'origine n'est jamais ouverte par un pilote : VBalpha écrit dedans.
Le fichier est copié, la copie est lue, puis supprimée. Seules les lignes de la période
des traces complètent le diagnostic ; les autres jours servent de comparaison.
"""
from __future__ import annotations

from bisect import bisect_right
from collections import Counter, defaultdict
from datetime import datetime, timedelta
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from Models.box_loops import LOOP_PASSAGES
from Models.diagnostic import _CAMERA_EXPECTED
from Models.robot_trace import TICKS_PER_DAY, dated_rows

_TIMEOUT = 90
_MUTE_EXPECTED = 10
_NEVER_SEEN_READS = 100
_MATCH_SECONDS = 60
_ANCHOR_SECONDS = 60
_READERS = {'1': 'CB1', '2': 'CB2'}
_UNREAD_CODES = ('103', '203')
_SERIAL_LENGTH = 7
# Boîte recréée sans identité sur T3 ou C5. Elle porte le code 203 ou un code T5 : seul le message la distingue.
T3_LOST_CODE = 'T3-LOST'
_T3_LOST = re.compile(r'boite sur T3 avant|boite retrouv\S+ sur C5', re.I)
_TABLES = {
    'ALPHA_Histo_LectCB': ('DateLecture', 'ID_Lecture', 'NumLecteur', 'NumCamera'),
    'ALPHA_ListeErreurs': ('DateErreur', 'ID_erreur', 'CodeErreur', 'IndexBoite', 'Ref', 'RefInitial',
                           'Libelle', 'Msg', 'SNcode'),
    'ALPHA_Param': ('CodeVariable', 'Valeur', 'DateModif'),
    'ALPHA_BoitesValidesRecues': ('DateInsersion', 'Id_Boite', 'Ref', 'Libelle', 'NumBL',
                                  'TypeLivraison', 'MsgHost'),
}
_READING_MODE = re.compile(r'Lecteur(CB\d)\.TypeCodeLuAutorise', re.I)
_ERROR_ID = re.compile(r'IdErreur=(\d+) pour erreur:(\d+)')
_NAMED_PRODUCT = re.compile(r"'(\d{7,14})' ([^']{3,}?) '")
_REFERENCES = re.compile(r"'(\d{7,14})'")
# Défauts machine sans IdErreur dans la trace : même message, à la même heure.
_MACHINE_LINES = {'23': 'idCB1: Pas de réponse sur lecture version', '24': 'idCB2: Pas de réponse sur lecture version', '27': 'T2->EA terminé sur ERREUR',
                  '28': 'pour le 2ème essai. cde', '29': 'DEFAUT de Comm. StepMotors'}

# Access 97 (Jet 3) : seul le pilote ODBC 32 bits lit ce format, d'où PowerShell 32 bits.
_SCRIPT = r'''param([string]$Base, [string]$Output)
$ErrorActionPreference = 'Stop'
$invariant = [Globalization.CultureInfo]::InvariantCulture
$utf8 = New-Object Text.UTF8Encoding($false)
$connection = $null
try {
    $connection = New-Object System.Data.Odbc.OdbcConnection("Driver={Microsoft Access Driver (*.mdb)};Dbq=$Base;ReadOnly=1;")
    $connection.Open()
    foreach ($table in @(__TABLES__)) {
        $partial = Join-Path $Output ($table + '.tmp')
        $reader = $null; $writer = $null
        try {
            $command = $connection.CreateCommand()
            $command.CommandText = "SELECT * FROM [$table]"
            $reader = $command.ExecuteReader()
            $writer = New-Object IO.StreamWriter($partial, $false, $utf8)
            $writer.NewLine = "`n"
            $names = New-Object string[] $reader.FieldCount
            for ($i = 0; $i -lt $names.Length; $i++) { $names[$i] = $reader.GetName($i) }
            $writer.WriteLine([string]::Join("`t", $names))
            $cells = New-Object string[] $names.Length
            while ($reader.Read()) {
                for ($i = 0; $i -lt $cells.Length; $i++) {
                    $value = $reader.GetValue($i)
                    if ($value -is [DBNull]) { $cells[$i] = '' }
                    elseif ($value -is [DateTime]) { $cells[$i] = $value.ToString('yyyy-MM-ddTHH:mm:ss', $invariant) }
                    elseif ($value -is [string]) { $cells[$i] = $value -replace '[\x00-\x1f]', ' ' }
                    else { $cells[$i] = [Convert]::ToString($value, $invariant) }
                }
                $writer.WriteLine([string]::Join("`t", $cells))
            }
            $writer.Close(); $writer = $null
            Move-Item -LiteralPath $partial -Destination (Join-Path $Output ($table + '.tsv'))
        } catch {
            # Une table absente selon la version ne bloque pas les autres.
        } finally {
            if ($writer) { $writer.Close() }
            if ($reader) { $reader.Close() }
        }
    }
} catch {
    [IO.File]::WriteAllText((Join-Path $Output 'erreur.txt'), $_.Exception.GetBaseException().Message, $utf8)
    exit 2
} finally {
    if ($connection) { $connection.Close() }
}
'''


def find_database(sources, identity=None):
    """Base voisine portant exactement le nom déclaré dans les traces, sinon rien."""
    from Models.trace_archive import archive_root

    names = {str((source.get('identity') or identity or {}).get('alpha_database') or '').casefold()
             for source in sources}
    if len(names) != 1 or not (name := next(iter(names))):
        return None
    found = {}
    for path in {Path(source['filepath']).resolve() for source in sources}:
        root = archive_root(path)
        try:
            for item in (root.rglob('*') if root else path.parent.iterdir()):
                if item.name.casefold() == name and item.is_file():
                    found[item.resolve()] = item.stat().st_mtime_ns
        except OSError:
            continue
    return max(found, key=found.get) if found else None


def _copy_stable(source, target):
    """Copie d'octets partagée en lecture et en écriture, sans verrou sur l'original."""
    for _ in range(2):
        before = source.stat()
        with source.open('rb') as reader, target.open('wb') as writer:
            shutil.copyfileobj(reader, writer, 1024 * 1024)
        after = source.stat()
        if ((before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns)
                and target.stat().st_size == before.st_size):
            return before
    raise OSError('La base change pendant la copie. Fermez VBalpha, puis rouvrez la trace.')


def _run_reader(copy, output):
    script = output / 'lecture.ps1'
    tables = ', '.join(f"'{name}'" for name in _TABLES)
    script.write_text(_SCRIPT.replace('__TABLES__', tables), encoding='utf-8-sig')
    windows = Path(os.environ.get('SystemRoot', r'C:\Windows'))
    folder = windows / 'SysWOW64'
    if not folder.is_dir():
        folder = windows / 'System32'
    command = [str(folder / 'WindowsPowerShell' / 'v1.0' / 'powershell.exe'), '-NoLogo', '-NoProfile',
               '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', str(script),
               '-Base', str(copy), '-Output', str(output)]
    bundled = getattr(sys, '_MEIPASS', None)
    if bundled:
        # Les DLL 64 bits de l'exécutable ne doivent pas être proposées au processus 32 bits.
        import ctypes
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    try:
        return subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=_TIMEOUT,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).returncode
    except subprocess.TimeoutExpired as exc:
        raise OSError('La lecture de la copie dépasse le délai prévu.') from exc
    finally:
        if bundled:
            ctypes.windll.kernel32.SetDllDirectoryW(str(bundled))


def _load_table(path, columns):
    with path.open(encoding='utf-8', newline='\n') as source:
        header = source.readline().rstrip('\n').split('\t')
        positions = [(name, header.index(name)) for name in columns if name in header]
        rows = []
        for line in source:
            cells = line.rstrip('\n').split('\t')
            rows.append({name: cells[index] for name, index in positions})
    return rows


def _read_copy(copy, output):
    code = _run_reader(copy, output)
    error = output / 'erreur.txt'
    if error.is_file():
        detail = error.read_text(encoding='utf-8').strip()
        if 'IM002' in detail:
            raise OSError('Le pilote « Microsoft Access Driver (*.mdb) » 32 bits est absent de ce poste.')
        raise OSError(f'Copie illisible par le pilote Access : {detail}')
    tables = {name: _load_table(path, columns) for name, columns in _TABLES.items()
              if (path := output / f'{name}.tsv').is_file()}
    if code or not tables:
        raise OSError('Aucune table attendue n’a pu être lue dans la copie.')
    return tables


def read_database(path, work_directory=None, sources=()):
    """Faits de la base sur la période des traces, ou motif d'échec. Ne lève pas."""
    path = Path(path)
    result = {'name': path.name}
    try:
        with TemporaryDirectory(prefix='base-alpha-', dir=work_directory) as temporary:
            folder = Path(temporary)
            copy = folder / 'copie.mdb'
            stat = _copy_stable(path, copy)
            result['modified'] = datetime.fromtimestamp(stat.st_mtime).isoformat(timespec='seconds')
            tables = _read_copy(copy, folder)
        result.update(summarize(tables, sources))
    except (OSError, ValueError) as exc:
        result['error'] = str(exc)
    return result


def _date(value):
    try:
        return datetime.fromisoformat(value or '')
    except ValueError:
        return None


def _seconds(moment):
    return moment.toordinal() * TICKS_PER_DAY // 10 + moment.hour * 3600 + moment.minute * 60 + moment.second


def _moment(seconds):
    day, rest = divmod(seconds, TICKS_PER_DAY // 10)
    return datetime.fromordinal(day) + timedelta(seconds=rest)


class TraceIndex:
    """Période des traces et ligne la plus proche de chaque erreur, en un seul parcours."""

    def __init__(self, sources, moments=(), machine=()):
        self.periods, self.end_line = [], 0
        self.identified, self.machine, self.anchors = {}, defaultdict(list), []
        wanted = {second + shift for second in map(_seconds, moments) for shift in (0, 1, 2)}
        self.near = {}
        messages = [(code, text) for code, text in _MACHINE_LINES.items() if code in machine]
        for source in sources:
            self._read(Path(source['filepath']), source.get('line_offset', 0), wanted, messages)
        self.anchors.sort()

    def _read(self, path, offset, wanted, messages):
        first = last = anchor = previous = None
        searched = False
        try:
            for line, raw, tick, _ in dated_rows(path):
                if tick is None:
                    continue
                second = tick // 10
                if second != previous:
                    previous = second
                    if first is None or second < first:
                        first = second
                    if anchor is None or second - anchor >= _ANCHOR_SECONDS:
                        anchor = second
                        self.anchors.append((second, offset + line))
                    if searched := second in wanted:
                        self.near.setdefault(second, offset + line)
                if last is None or second >= last:
                    last, end = second, offset + line
                if searched:
                    for code, text in messages:
                        if text in raw:
                            self.machine[code].append((second, offset + line))
                if 'IdErreur=' in raw and (match := _ERROR_ID.search(raw)):
                    self.identified[match[1]] = second, offset + line
        except OSError:
            return
        if first is not None:
            self.end_line = max([(last, end), *((_seconds(stop), self.end_line) for _, stop in self.periods)])[1]
            self.periods.append((_moment(first), _moment(last)))

    def covers(self, moment):
        return any(start <= moment <= end for start, end in self.periods)

    def line(self, moment, code='', identity=''):
        """Ligne portant l'erreur, sinon première ligne de cette seconde, sinon repère le plus proche."""
        second = _seconds(moment)
        found = self.identified.get(identity)
        if found and abs(found[0] - second) <= _MATCH_SECONDS:
            return found[1]
        for proof_second, line in self.machine.get(code, ()):
            if 0 <= proof_second - second <= 2:
                return line
        for shift in range(3):
            if second + shift in self.near:
                return self.near[second + shift]
        position = bisect_right(self.anchors, (second, float('inf'))) - 1
        return self.anchors[max(position, 0)][1] if self.anchors else 0


def _rows(tables, name, column):
    return [(moment, row) for row in tables.get(name, ()) if (moment := _date(row.get(column)))]


def _product(row):
    """Produit d'origine, même si la boîte a été renommée ALPHA-DET ou ALPHA-INC."""
    message = row.get('Msg', '')
    label = row.get('Libelle', '').split('[', 1)[0].strip()
    reference = next((value for value in (row.get('RefInitial', ''), row.get('Ref', '').split('[', 1)[0])
                      if value and not value.startswith('ALPHA-')), '')
    if label.casefold() in ('', '-unknow'):
        named = _NAMED_PRODUCT.search(message)
        label = named[2].strip() if named else ''
    if not reference:
        reference = ' et '.join(dict.fromkeys(_REFERENCES.findall(message)))
    return label, reference


def _errors(rows, index):
    """Erreurs de la période par code, historique par jour pour comparer, boîtes perdues non relues par CB2."""
    errors, history = defaultdict(list), defaultdict(Counter)
    lost, lost_unread = set(), 0
    for moment, row in rows:
        code = row.get('CodeErreur')
        if not code:
            continue
        day, box = moment.date().isoformat(), row.get('IndexBoite', '')
        covered, codes = index.covers(moment), [code]
        if _T3_LOST.search(row.get('Msg', '')):
            if code == '203':
                # Boîte déjà passée devant CB1 : ce n'est pas une non-lecture par les deux lecteurs.
                codes = []
                lost_unread += covered
            # Une boîte peut porter plusieurs erreurs ; elle n'est perdue qu'une fois.
            if (key := (day, box if box not in ('', '0') else row.get('ID_erreur'))) not in lost:
                lost.add(key)
                codes.append(T3_LOST_CODE)
        for kind in codes:
            history[kind][day] += 1
            if not covered:
                continue
            label, reference = _product(row)
            errors[kind].append({'line': index.line(moment, code, row.get('ID_erreur')), 'time': moment.timestamp(),
                                 'time_str': f'{moment:%d/%m/%Y à %H:%M:%S}', 'box': box if box != '0' else '',
                                 'label': label, 'reference': reference,
                                 'message': row.get('Msg', '').strip()})
    for events in errors.values():
        events.sort(key=lambda event: event['time'])
    return dict(errors), {code: dict(days) for code, days in history.items()}, lost_unread


def _loops(rows):
    """Boîtes refusées à répétition par jour : même produit et même numéro de série, un IdA par passage."""
    passages = defaultdict(set)
    for moment, row in rows:
        serial, box = row.get('SNcode', ''), row.get('IndexBoite', '')
        if len(serial) >= _SERIAL_LENGTH and box not in ('', '0'):
            passages[moment.date().isoformat(), _product(row)[1], serial].add(box)
    return Counter(day for (day, _, _), boxes in passages.items() if len(boxes) >= LOOP_PASSAGES)


def _cameras(rows, index):
    """Lectures par caméra sur la période, et caméra restée muette jusqu'à la fin des traces."""
    end = max(end for _, end in index.periods)
    known, boxes, during, resumed = defaultdict(dict), {}, defaultdict(set), {}
    days, daily = defaultdict(set), defaultdict(lambda: defaultdict(set))
    for moment, row in rows:
        reading = row.get('ID_Lecture')
        if not reading:
            continue
        key = (_READERS.get(row.get('NumLecteur', ''), f"Lecteur {row.get('NumLecteur') or '?'}"),
               row.get('NumCamera') or '?')
        day = moment.date().isoformat()
        # Plusieurs codes lus sur une boîte par la même caméra restent une seule lecture.
        days[day].add(reading)
        daily[day][key].add(reading)
        if moment > end:
            resumed[key] = min(moment, resumed.get(key, moment))
            continue
        known[key][reading] = max(moment, known[key].get(reading, moment))
        boxes[reading] = max(moment, boxes.get(reading, moment))
        if index.covers(moment):
            during[key].add(reading)
    expected = [(reader, camera) for reader, numbers in _CAMERA_EXPECTED.items() for camera in numbers]
    order = expected + sorted(set(known) - set(expected))
    cameras = []
    for key in order if boxes else ():
        seen = known.get(key, {})
        last = max(seen.values(), default=None)
        mute = ''
        if last is None:
            if len(boxes) >= _NEVER_SEEN_READS:
                mute = f'Aucune lecture enregistrée, pour {len(boxes)} boîtes lues par les autres caméras.'
        else:
            since = sum(moment > last for moment in boxes.values())
            missing = round(len(seen) / (len(boxes) - since) * since)
            if len(seen) >= _MUTE_EXPECTED and missing >= _MUTE_EXPECTED:
                mute = (f'Muette depuis le {last:%d/%m/%Y à %H:%M}, pour {since} boîtes lues ensuite. '
                        f'Sa part habituelle en prévoyait environ {missing}.')
        if mute and key in resumed:
            mute += f' Elle lit de nouveau depuis le {resumed[key]:%d/%m/%Y à %H:%M}, après la fin des traces.'
        cameras.append({'reader': key[0], 'camera': key[1], 'count': len(during[key]),
                        'last': last.isoformat() if last else None, 'mute': mute,
                        'line': index.line(last) if last and index.covers(last) else 0})
    read = len(set().union(*during.values())) if during else 0
    return cameras, read, [{'day': day, 'boxes': len(days[day]),
                            'cameras': [len(daily[day][key]) for key in order]} for day in sorted(days)]


def _modes(rows):
    """Seul réglage suivi : type de code autorisé par lecteur, 1 = DataMatrix."""
    return {match[1].upper(): {'value': row.get('Valeur', '').strip(), 'date': row.get('DateModif', '')[:10]}
            for row in rows if (match := _READING_MODE.fullmatch(row.get('CodeVariable', '').strip()))}


def _host(rows, index):
    result = {'accepted': 0, 'refused': []}
    for moment, row in rows:
        # Les lignes BL ouvrent ou ferment une livraison, sans boîte.
        if (row.get('TypeLivraison') == 'BL' or row.get('Id_Boite') in ('', '0', None)
                or not index.covers(moment)):
            continue
        message = row.get('MsgHost', '').casefold()
        # Sans message, la boîte n'a pas été transmise : ce n'est ni un accord ni un refus.
        if 'accept' in message:
            result['accepted'] += 1
        if 'refus' not in message:
            continue
        result['refused'].append({'box': row['Id_Boite'], 'reference': row.get('Ref', ''),
                                  'label': row.get('Libelle', '').strip(), 'order': row.get('NumBL', ''),
                                  'line': index.line(moment), 'time': moment.timestamp(),
                                  'time_str': f'{moment:%d/%m/%Y à %H:%M:%S}'})
    return result


def summarize(tables, sources=()):
    """Faits limités à la période des traces ; l'historique ne sert qu'à comparer."""
    errors = _rows(tables, 'ALPHA_ListeErreurs', 'DateErreur')
    reads = _rows(tables, 'ALPHA_Histo_LectCB', 'DateLecture')
    boxes = _rows(tables, 'ALPHA_BoitesValidesRecues', 'DateInsersion')
    index = TraceIndex(sources, [moment for rows in (errors, boxes) for moment, _ in rows],
                       {row.get('CodeErreur') for _, row in errors})
    moments = [moment for rows in (errors, reads, boxes) for moment, _ in rows]
    result = {'missing': [name for name in _TABLES if name not in tables],
              'modes': _modes(tables.get('ALPHA_Param', ())),
              'periods': [[start.isoformat(), end.isoformat()] for start, end in sorted(index.periods)],
              'end_line': index.end_line,
              'last_activity': max(moments).isoformat() if moments else None,
              'covered': any(index.covers(moment) for moment in moments)}
    if not result['covered']:
        return result
    result['errors'], result['history'], result['lost_unread'] = _errors(errors, index)
    result['cameras'], result['read'], result['days'] = _cameras(reads, index)
    result['unread'] = sum(len(result['errors'].get(code, ())) for code in _UNREAD_CODES)
    loops = _loops(errors)
    for day in result['days']:
        day['loops'] = loops[day['day']]
        day['lost'] = result['history'].get(T3_LOST_CODE, {}).get(day['day'], 0)
        day['unread'] = sum(result['history'].get(code, {}).get(day['day'], 0) for code in _UNREAD_CODES)
        moment = datetime.fromisoformat(day['day']).date()
        day['traced'] = any(start.date() <= moment <= end.date() for start, end in index.periods)
    if 'ALPHA_BoitesValidesRecues' in tables:
        result['host'] = _host(boxes, index)
    return result
