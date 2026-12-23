"""Extraction sélective des archives reçues et découverte de leurs compagnons."""
import ctypes
import os
from pathlib import Path
import re
import stat
import sys
from tempfile import TemporaryDirectory, gettempdir
from time import monotonic
from zipfile import ZipFile

from Models.report_storage import pharmacy_directory
from Models.trace_import import (check_cancelled, import_work_directory, publish_recovery,
                                 recovery_root, validate_windows_name)


ARCHIVE_SUFFIXES = {'.zip', '.rar'}
TRACE_SUFFIXES = {'.old', '.txt'}
_ALPHA_DATABASE = re.compile(r'BASEALPHA.*\.MDB', re.I)
_PREFIX = 'TraceAlphaViewer-extraction-'
_READY = '.archive-validee'
_BLOCK = 1024 * 1024
_retained = {}


def archive_root(path):
    if recovery := recovery_root(path):
        return recovery
    base = Path(gettempdir()).resolve()
    resolved = Path(path).resolve()
    parts = resolved.relative_to(base).parts if resolved.is_relative_to(base) else ()
    if parts and parts[0].startswith(_PREFIX):
        root = base / parts[0]
        if (root / _READY).is_file():
            return root
    return None


def discard_archive(path):
    root = archive_root(path)
    temporary = _retained.get(root)
    if temporary is not None:
        try:
            temporary.cleanup()
        except OSError:
            # Un lecteur en fermeture peut encore tenir un fichier ouvert.
            return
        _retained.pop(root, None)


def _write_entry(root, seen, name, directory, regular, read, cancel, advance):
    check_cancelled(cancel)
    parts = name.replace('\\', '/').removesuffix('/').split('/')
    for part in parts:
        validate_windows_name(part)
    key = tuple(part.casefold() for part in parts)
    for depth in range(1, len(parts) + 1):
        prefix = tuple(parts[:depth])
        prefix_key = key[:depth]
        is_directory = depth < len(parts) or directory
        previous = seen.get(prefix_key)
        if previous is not None and (previous != (prefix, is_directory) or not is_directory):
            raise ValueError('Plusieurs entrées de l’archive ont la même destination Windows.')
        seen[prefix_key] = prefix, is_directory
    if not directory and not regular:
        raise ValueError('L’archive contient un lien ou un fichier spécial.')
    if directory or not (Path(parts[-1]).suffix.casefold() in TRACE_SUFFIXES
                         or _ALPHA_DATABASE.fullmatch(parts[-1])):
        return
    path = root.joinpath(*parts)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('xb') as output:
        while True:
            check_cancelled(cancel)
            block = read(_BLOCK)
            if not block:
                break
            output.write(block)
            advance(len(block))


def _extract_zip(path, root, cancel, advance):
    seen = {}
    with ZipFile(path) as archive:
        for entry in archive.infolist():
            if entry.flag_bits & 1:
                raise ValueError('Les archives chiffrées ne sont pas prises en charge.')
            kind = stat.S_IFMT(entry.external_attr >> 16)
            if kind not in (0, stat.S_IFDIR, stat.S_IFREG):
                raise ValueError('L’archive contient un lien ou un fichier spécial.')
            directory = entry.is_dir() or kind == stat.S_IFDIR
            with archive.open(entry) as stream:
                _write_entry(root, seen, entry.orig_filename, directory,
                             kind in (0, stat.S_IFREG), stream.read, cancel, advance)


def _rar_library():
    if sys.platform != 'win32':
        raise OSError('Le lecteur RAR est disponible sous Windows.')
    bundled = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[2])) / 'archive.dll'
    system = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32' / 'archiveint.dll'
    try:
        lib = ctypes.CDLL(str(bundled if bundled.is_file() else system))
        pointer = ctypes.c_void_p
        for name, result, arguments in (
            ('archive_read_new', pointer, ()),
            ('archive_read_support_format_rar', ctypes.c_int, (pointer,)),
            ('archive_read_support_format_rar5', ctypes.c_int, (pointer,)),
            ('archive_read_open_filename_w', ctypes.c_int, (pointer, ctypes.c_wchar_p, ctypes.c_size_t)),
            ('archive_read_next_header', ctypes.c_int, (pointer, ctypes.POINTER(pointer))),
            ('archive_entry_pathname_w', ctypes.c_wchar_p, (pointer,)),
            ('archive_entry_filetype', ctypes.c_uint, (pointer,)),
            ('archive_entry_hardlink_w', pointer, (pointer,)),
            ('archive_entry_symlink_w', pointer, (pointer,)),
            ('archive_entry_is_encrypted', ctypes.c_int, (pointer,)),
            ('archive_read_data', ctypes.c_ssize_t, (pointer, pointer, ctypes.c_size_t)),
            ('archive_read_free', ctypes.c_int, (pointer,)),
        ):
            function = getattr(lib, name)
            function.restype, function.argtypes = result, arguments
    except (OSError, AttributeError) as exc:
        raise OSError('Lecteur RAR indisponible sur ce poste.') from exc
    return lib


def _extract_rar(path, root, cancel, advance):
    lib = _rar_library()
    archive = lib.archive_read_new()
    if not archive:
        raise OSError('Impossible d’initialiser le lecteur RAR.')
    error = 'Archive RAR illisible, incomplète ou chiffrée.'
    buffer = ctypes.create_string_buffer(_BLOCK)
    seen = {}
    try:
        if (lib.archive_read_support_format_rar(archive) != 0
                or lib.archive_read_support_format_rar5(archive) != 0
                or lib.archive_read_open_filename_w(archive, str(path), _BLOCK) != 0):
            raise OSError(error)

        def read(size):
            length = lib.archive_read_data(archive, buffer, size)
            if length < 0:
                raise OSError(error)
            return buffer.raw[:length]

        entry = ctypes.c_void_p()
        while True:
            check_cancelled(cancel)
            result = lib.archive_read_next_header(archive, ctypes.byref(entry))
            if result == 1:  # ARCHIVE_EOF
                break
            if result != 0:
                raise OSError(error)
            name = lib.archive_entry_pathname_w(entry)
            if not name or lib.archive_entry_is_encrypted(entry) > 0:
                raise OSError(error)
            if lib.archive_entry_hardlink_w(entry) or lib.archive_entry_symlink_w(entry):
                raise ValueError('L’archive contient un lien.')
            kind = lib.archive_entry_filetype(entry)
            _write_entry(root, seen, name, kind == stat.S_IFDIR, kind == stat.S_IFREG, read, cancel, advance)
    finally:
        lib.archive_read_free(archive)


def extract_trace_archive(path, cancel, progress=None, *, destination=None, sav=False):
    from Models.folder_catalog import scan_source
    from Models.omega_analysis import looks_like_omega

    path = Path(path)
    work = import_work_directory(destination) if destination is not None else None
    temporary = TemporaryDirectory(prefix=_PREFIX, dir=work)
    root = Path(temporary.name).resolve()
    written = 0
    last = -float('inf')

    def advance(size):
        nonlocal written, last
        written += size
        now = monotonic()
        if progress and now - last >= .15:
            progress(f'Extraction des traces… {written / _BLOCK:.1f} Mio')
            last = now

    try:
        extract = _extract_zip if path.suffix.casefold() == '.zip' else _extract_rar
        extract(path, root, cancel, advance)
        if progress:
            progress('Identification des traces Alpha et Oméga…')
        alpha = []
        identities = {}
        for candidate in root.rglob('*'):
            check_cancelled(cancel)
            if sav and candidate.parent != root / 'Alpha':
                continue
            if candidate.suffix.casefold() == '.mdb':
                continue
            if not candidate.is_file() or looks_like_omega(candidate, include_permanent=True):
                continue
            source = scan_source(candidate, cancel_check=lambda: check_cancelled(cancel))
            if source:
                alpha.append(candidate.relative_to(root))
                if identity := source['identity']:
                    identities.setdefault(identity['pharmacy'].casefold(), identity)
        if not alpha:
            raise ValueError('L’archive ne contient aucune trace Alpha reconnue.')
        check_cancelled(cancel)
        if work is not None:
            if len(identities) > 1:
                raise ValueError('Plusieurs pharmacies sont reconnues dans cette archive. Importez leurs traces séparément.')
            identity = next(iter(identities.values()), None)
            pharmacy = pharmacy_directory(work.parent, {'source': {'identity': identity}})
            published = publish_recovery(root, pharmacy, cancel)
            temporary.cleanup()
            return published / alpha[0] if len(alpha) == 1 else published
        (root / _READY).touch()
        _retained[root] = temporary
        return root / alpha[0] if len(alpha) == 1 else root
    except BaseException:
        temporary.cleanup()
        raise
