"""Publication locale d'une trace reçue, sans écrasement ni fichier partiel."""
from pathlib import Path
from datetime import date
from tempfile import TemporaryDirectory
import ctypes
from ctypes import wintypes
import os
import re

from Models.folder_catalog import read_source_identity
from Models.report_storage import pharmacy_directory


class ImportCancelled(Exception):
    pass


RECOVERY_MARKER = '.recuperation-traces'


def recovery_root(path):
    resolved = Path(path).resolve()
    for candidate in (resolved, *resolved.parents):
        if (re.fullmatch(r'Recuperation_\d{3,}', candidate.name)
                and re.fullmatch(r'\d{4}-\d{2}-\d{2}', candidate.parent.name)
                and (candidate / RECOVERY_MARKER).is_file()):
            return candidate
    return None


def check_cancelled(cancel):
    if cancel.is_set():
        raise ImportCancelled('Réception annulée.')


def validate_windows_name(name):
    name = str(name)
    if (not name or len(name) > 255 or name.rstrip(' .') != name
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
            or name.split('.')[0].rstrip(' ').upper() in {'CON', 'PRN', 'AUX', 'NUL',
                'CONIN$', 'CONOUT$', *(f'COM{i}' for i in '123456789¹²³'),
                *(f'LPT{i}' for i in '123456789¹²³')}):
        raise ValueError('Le nom du fichier reçu n’est pas un nom Windows valide.')
    return name


def validate_trace_name(name):
    name = validate_windows_name(name)
    if Path(name).suffix.lower() not in ('.old', '.txt'):
        raise ValueError('Choisissez une seule trace .old ou .txt.')
    return name


def trace_pharmacy_directory(path, root):
    """L'identité doit être cohérente sur tout le fichier, pas seulement son en-tête."""
    identity = read_source_identity(path)
    return pharmacy_directory(root, {'source': {'identity': identity}})


def hide_import_work_directory(path):
    """Masque uniquement notre répertoire, sans changer les options de l'Explorateur."""
    if os.name != 'nt':
        return
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.GetFileAttributesW.argtypes = [wintypes.LPCWSTR]
    kernel.GetFileAttributesW.restype = wintypes.DWORD
    kernel.SetFileAttributesW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
    kernel.SetFileAttributesW.restype = wintypes.BOOL
    attributes = kernel.GetFileAttributesW(str(path))
    if attributes == 0xffffffff:
        raise ctypes.WinError(ctypes.get_last_error())
    if not attributes & 2 and not kernel.SetFileAttributesW(str(path), attributes | 2):
        raise ctypes.WinError(ctypes.get_last_error())


def import_work_directory(destination):
    root = Path(destination).resolve()
    root.mkdir(parents=True, exist_ok=True)
    work = root / '.trace_work'
    work.mkdir(exist_ok=True)
    if work.resolve() != work:
        raise OSError('Le dossier temporaire de réception sort du dossier des traces.')
    hide_import_work_directory(work)
    return work


def publish_recovery(stage, pharmacy, cancel):
    """Publie un lot complet sous la date locale d’import."""
    check_cancelled(cancel)
    day = pharmacy / date.today().isoformat()
    day.mkdir(parents=True, exist_ok=True)
    if day.resolve() != day:
        raise OSError('Le dossier daté ne correspond pas au dossier de récupération.')
    (stage / RECOVERY_MARKER).touch()
    index = 1
    while True:
        check_cancelled(cancel)
        target = day / f'Recuperation_{index:03d}'
        if not target.exists():
            try:
                # Windows refuse le renommage si un autre import a déjà publié ce nom.
                stage.rename(target)
                return target
            except OSError:
                if not target.exists():
                    raise
        index += 1


def receive_trace(name, destination, copy_into, cancel, expected_size=None):
    """Le copieur termine et ferme ses fichiers avant la publication atomique."""
    name = validate_trace_name(name)
    check_cancelled(cancel)
    work = import_work_directory(destination)
    with TemporaryDirectory(prefix='import-', dir=work) as temporary:
        stage = Path(temporary)
        copy_into(stage)
        check_cancelled(cancel)
        files = list(stage.iterdir())
        received = stage / name
        if files != [received] or received.is_symlink() or not received.is_file():
            raise OSError('Le transfert n’a pas fourni un unique fichier complet.')
        if expected_size is not None and received.stat().st_size != expected_size:
            raise OSError('Le fichier reçu est incomplet : taille différente de celle annoncée.')
        pharmacy = trace_pharmacy_directory(received, work.parent)
        return publish_recovery(stage, pharmacy, cancel) / name
