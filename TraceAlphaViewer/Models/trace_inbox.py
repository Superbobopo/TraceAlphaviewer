"""Traces déposées par MekaGyver sur le serveur FTPS du SAV.

Arborescence : alpha/<pharmacie>/<date et heure>/<trace>.zip. Le relevé et le
téléchargement passent par curl.exe de Windows. Le mot de passe lui est transmis
par l'entrée standard, jamais par les arguments ni par un fichier.
"""
from ctypes import wintypes as W
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote
import ctypes as C
import json
import os
import re
import subprocess
import threading

from Models.trace_import import check_cancelled, import_work_directory, validate_windows_name


SERVER = 'ftp://mekalab.net/'
TLS = True
USER = 'mekapharm_mekagyver'
ROOT = 'alpha'
# Les envois plus anciens sont supprimés du serveur à chaque relevé.
RETENTION = timedelta(days=7)
_END = re.compile(r'\n@@fin (\d+)@@\n')
_FOLDER = re.compile(r'(\d{4}-\d{2}-\d{2})_(\d{2})h(\d{2})(?:m(\d{2})s_\d{9})?')
_ENTROPY = b'MekaGyver SAV FTPS mekalab.net'
_REASONS = {
    6: 'Serveur SAV introuvable. Vérifiez la connexion Internet.',
    7: 'Serveur FTPS du SAV injoignable.',
    28: 'Serveur FTPS du SAV trop lent ou sans réponse.',
    21: 'Suppression refusée par le serveur FTPS du SAV.',
    35: 'Connexion sécurisée au SAV refusée.',
    60: 'Certificat du serveur SAV refusé.',
    78: 'Cet envoi n’existe plus sur le serveur.',
}


class InboxError(OSError):
    def __init__(self, code):
        super().__init__(_REASONS.get(code, f'Échange FTPS impossible (code curl {code}).'))
        self.code = code


class PasswordRefused(InboxError):
    def __init__(self):
        super().__init__(67)
        self.args = ('Mot de passe FTPS refusé.',)


@dataclass(frozen=True)
class Upload:
    pharmacy: str
    folder: str
    name: str
    size: int

    @property
    def path(self):
        return f'{ROOT}/{self.pharmacy}/{self.folder}/{self.name}'

    @property
    def moment(self):
        match = _FOLDER.fullmatch(self.folder)
        return datetime.strptime(' '.join(match.groups('00')), '%Y-%m-%d %H %M %S')


# ----- Mot de passe et suivi local -----

def _local(*parts):
    return Path(os.environ['LOCALAPPDATA']).joinpath(*parts)


def password_path():
    """Fichier partagé avec la page Publication SAV de MekaGyver sur ce poste."""
    return _local('MekaGyver', 'sav-ftps.dat')


def history_path():
    return _local('TraceAlphaViewer', 'traces-recues.json')


class _Blob(C.Structure):
    _fields_ = [('size', W.DWORD), ('data', C.c_void_p)]


def _dpapi(name, value):
    """Chiffrement lié au compte Windows, sans interface."""
    crypt, kernel = C.WinDLL('crypt32', use_last_error=True), C.WinDLL('kernel32')
    kernel.LocalFree.argtypes = [C.c_void_p]
    pointer = C.POINTER(_Blob)
    function = getattr(crypt, name)
    function.argtypes = [pointer, C.c_void_p, pointer, C.c_void_p, C.c_void_p, W.DWORD, pointer]
    function.restype = W.BOOL
    buffers = [C.create_string_buffer(item, len(item)) for item in (value, _ENTROPY)]
    source, entropy = (_Blob(len(buffer), C.cast(buffer, C.c_void_p)) for buffer in buffers)
    output = _Blob()
    if not function(C.byref(source), None, C.byref(entropy), None, None, 1, C.byref(output)):
        raise C.WinError(C.get_last_error())
    try:
        return C.string_at(output.data, output.size)
    finally:
        kernel.LocalFree(output.data)


def load_password():
    """Mot de passe mémorisé sur le poste, sinon celui intégré à l'exécutable."""
    try:
        return _dpapi('CryptUnprotectData', password_path().read_bytes()).decode('utf-8') or None
    except (OSError, KeyError, UnicodeDecodeError):
        return embedded_password()


def embedded_password():
    """Intégré par Tools/build_exe.py (décision de l'administrateur, comme MekaGyver)."""
    try:
        from _build_secret import PASSWORD
    except ImportError:
        return None
    return PASSWORD or None


def save_password(password):
    path = password_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_dpapi('CryptProtectData', password.encode('utf-8')))


def load_history():
    """Chemins distants déjà récupérés sur ce poste."""
    try:
        return set(map(str, json.loads(history_path().read_text(encoding='utf-8'))))
    except (OSError, KeyError, ValueError, TypeError):
        return set()


def remember(path):
    history = load_history() | {path}
    target = history_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix('.part')
    partial.write_text(json.dumps(sorted(history), ensure_ascii=False, indent=1), encoding='utf-8')
    partial.replace(target)


# ----- Échanges FTPS -----

def _quoted(value):
    return '"' + str(value).replace('\\', '\\\\').replace('"', '\\"') + '"'


def _url(path):
    return 'url = ' + _quoted(SERVER + quote(path))


def _curl(password, lines, cancel):
    if not password or re.search(r'[\x00-\x1f\x7f]', password):
        raise PasswordRefused()
    config = ['user = ' + _quoted(f'{USER}:{password}'), 'connect-timeout = 20', 'silent',
              *(['ssl-reqd'] if TLS else []), *lines]
    curl = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32' / 'curl.exe'
    process = subprocess.Popen([str(curl), '-q', '--config', '-'], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    finished = threading.Event()

    def watch():
        while not finished.wait(.2):
            if cancel.is_set():
                process.kill()
                return

    watcher = threading.Thread(target=watch, name='Annulation FTPS', daemon=True)
    watcher.start()
    try:
        output, _ = process.communicate('\n'.join(config).encode('utf-8'))
    finally:
        finished.set()
        watcher.join()
    check_cancelled(cancel)
    if process.returncode == 67:
        raise PasswordRefused()
    return process.returncode, output.decode('utf-8', 'replace')


def parse_listing(text):
    """Lignes MLSD, ou LIST au format Unix : (nom, dossier ?, taille, modification)."""
    rows = []
    for line in text.splitlines():
        facts, separator, name = line.partition('; ')
        if separator and '=' in facts:
            values = dict(item.lower().split('=', 1) for item in facts.split(';') if '=' in item)
            if values.get('type') in ('dir', 'file'):
                rows.append((name, values['type'] == 'dir', int(values.get('size', 0) or 0),
                             values.get('modify', '')))
            continue
        parts = line.split(None, 8)
        if len(parts) == 9 and parts[0][0] in 'd-' and parts[4].isdigit():
            rows.append((parts[8], parts[0][0] == 'd', int(parts[4]), ' '.join(parts[5:8])))
    return [row for row in rows if row[0] not in ('.', '..')]


class Inbox:
    """Relevé incrémental : seuls les dossiers modifiés sont relus."""

    def __init__(self):
        self._command = 'MLSD'
        self._pharmacies = {}

    def _list(self, password, folders, cancel):
        """Une seule connexion pour tous les dossiers."""
        result = []
        for start in range(0, len(folders), 100):
            group = folders[start:start + 100]
            lines = [f'request = "{self._command}"', 'speed-limit = 1', 'speed-time = 30',
                     r'write-out = "\n@@fin %{response_code}@@\n"', *(_url(folder + '/') for folder in group)]
            code, text = _curl(password, lines, cancel)
            parts = _END.split(text.replace('\r\n', '\n'))[:-1]
            # 550 : dossier absent, notamment avant le tout premier envoi.
            if len(parts) != 2 * len(group) or any(
                    reply != '550' and not reply.startswith('2') for reply in parts[1::2]):
                raise InboxError(code)
            result += map(parse_listing, parts[::2])
        return result

    def forget(self, uploads):
        """Relire ces pharmacies au prochain relevé, après une suppression."""
        for upload in uploads:
            if upload.pharmacy in self._pharmacies:
                self._pharmacies[upload.pharmacy][0] = None

    def refresh(self, password, cancel):
        try:
            names = self._list(password, [ROOT], cancel)[0]
        except PasswordRefused:
            raise
        except InboxError as exc:
            if self._command != 'MLSD' or exc.code in _REASONS:
                raise
            self._command = 'LIST'
            names = self._list(password, [ROOT], cancel)[0]
        current = {name: modified for name, directory, _, modified in names if directory}
        # LIST arrondit à la minute et certains serveurs omettent modify.
        stale = [name for name, modified in current.items()
                 if self._command == 'LIST' or not modified
                 or self._pharmacies.get(name, (None,))[0] != modified]
        fresh = {name: value for name, value in self._pharmacies.items() if name in current}
        dated = []
        for name, rows in zip(stale, self._list(password, [f'{ROOT}/{name}' for name in stale], cancel)):
            known = {upload.folder: upload for upload in fresh.get(name, (None, ()))[1]}
            folders = [row[0] for row in rows if row[1] and _FOLDER.fullmatch(row[0])]
            # Deux créations peuvent partager la même seconde MLSD.
            stamp = current[name] if not (set(folders) - known.keys()) else None
            fresh[name] = [stamp, [known[folder] for folder in folders if folder in known]]
            dated += [(name, folder) for folder in folders if folder not in known]
        listings = self._list(password, [f'{ROOT}/{name}/{folder}' for name, folder in dated], cancel)
        for (name, folder), rows in zip(dated, listings):
            found = [Upload(name, folder, row[0], row[2]) for row in rows
                     if not row[1] and row[0].casefold().endswith('.zip')]
            fresh[name][1] += found
            if not found:
                # Envoi encore en cours : relire cette pharmacie au prochain relevé.
                fresh[name][0] = None
        self._pharmacies = fresh
        uploads = []
        for _, items in fresh.values():
            for upload in items:
                try:
                    upload.moment
                except ValueError:
                    continue
                uploads.append(upload)
        return sorted(uploads, key=lambda upload: (upload.moment, upload.path), reverse=True)


def expired(uploads, now=None):
    """Envois de plus de RETENTION, d'après la date d'envoi, récupérés ou non."""
    limit = (now or datetime.now()) - RETENTION
    return [upload for upload in uploads if upload.moment < limit]


def purge(uploads, password, cancel):
    """Supprime les ZIP puis leur dossier d'envoi, en une connexion.

    Un DELE refusé arrête l'échange et remonte l'erreur. Le dossier reste en
    place s'il contient autre chose (préfixe `*` : échec toléré).
    """
    lines = ['head']  # « nobody » est inconnu du curl de Windows (code 2)
    for upload in uploads:
        lines += ['quote = ' + _quoted(f'DELE {upload.path}'),
                  'quote = ' + _quoted(f'*RMD {ROOT}/{upload.pharmacy}/{upload.folder}')]
    code, _ = _curl(password, [*lines, 'url = ' + _quoted(SERVER)], cancel)
    if code:
        raise InboxError(code)


def fetch(upload, password, destination, cancel, progress=None):
    """Télécharge un envoi, le range comme une archive collée et rend la trace à ouvrir."""
    from Models.trace_archive import extract_trace_archive

    name = validate_windows_name(upload.name)
    work = import_work_directory(destination)
    with TemporaryDirectory(prefix='sav-', dir=work) as temporary:
        target = Path(temporary) / name
        finished = threading.Event()

        def follow():
            while not finished.wait(.3):
                size = target.stat().st_size if target.exists() else 0
                progress(f'Téléchargement depuis le SAV… {size / 1048576:.1f} / {upload.size / 1048576:.1f} Mio')

        follower = threading.Thread(target=follow, name='Suivi FTPS', daemon=True)
        if progress:
            follower.start()
        try:
            code, _ = _curl(password, ['speed-limit = 100', 'speed-time = 60',
                                       'output = ' + _quoted(target), _url(upload.path)], cancel)
        finally:
            finished.set()
            if progress:
                follower.join()
        if code:
            raise InboxError(code)
        if target.stat().st_size != upload.size:
            raise OSError('Le fichier reçu est incomplet : taille différente de celle du serveur.')
        return extract_trace_archive(target, cancel, progress, destination=destination, sav=True)
