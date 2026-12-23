"""Mise à jour de TraceAlphaViewer depuis le SAV.

Le manifeste `version.json` est signé (RSA PKCS#1 v1.5, SHA-256) par la clé de
publication de MekaGyver : le compte FTPS du dossier étant connu des postes
clients, seule la signature fait foi. L'exécutable est contrôlé par sa taille
et son SHA-256 avant d'être installé.

L'installation passe par le nouvel exécutable lui-même (`--install-update`) :
il attend la fermeture de l'ancien, réécrit son contenu au même chemin (l'icône
du Bureau garde sa place) puis le relance.
"""
from dataclasses import dataclass
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import urllib.request

from Models.update_key import MODULUS

URL = 'https://sav.mekapharm.fr/mekagyver/tracealphaviewer/'
PRODUCT = 'TraceAlphaViewer'
_FILE = re.compile(r'TraceAlphaViewer_(\d{4}\.\d{2}\.\d{2}\.\d{4})\.exe')
_VERSION = re.compile(r'\d{4}\.\d{2}\.\d{2}\.\d{4}')
_MAX_MANIFEST = 65536
_MAX_EXE = 300 * 1048576
# Préfixe DER DigestInfo de SHA-256 (RFC 8017, §9.2).
_SHA256_INFO = bytes.fromhex('3031300d060960864801650304020105000420')


def current_version():
    """Version de l'exécutable construit, None en développement."""
    if not getattr(sys, 'frozen', False):
        return None
    try:
        from _build_version import VERSION
    except ImportError:
        return None
    return VERSION if _VERSION.fullmatch(VERSION or '') else None


def _key(version):
    return tuple(map(int, version.split('.')))


def verify(data, signature, modulus=MODULUS, exponent=65537):
    """Signature RSA PKCS#1 v1.5 / SHA-256 : comparaison de l'encodage complet."""
    size = (modulus.bit_length() + 7) // 8
    if len(signature) != size:
        return False
    value = int.from_bytes(signature, 'big')
    if value >= modulus:
        return False
    decoded = pow(value, exponent, modulus).to_bytes(size, 'big')
    digest = _SHA256_INFO + hashlib.sha256(data).digest()
    expected = b'\x00\x01' + b'\xff' * (size - len(digest) - 3) + b'\x00' + digest
    return decoded == expected


@dataclass(frozen=True)
class Offer:
    version: str
    file: str
    size: int
    sha256: str
    notes: str = ''


def _get(url, limit, timeout=15):
    request = urllib.request.Request(url, headers={'User-Agent': 'TraceAlphaViewer', 'Cache-Control': 'no-cache'})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise OSError('Réponse du SAV trop volumineuse.')
    return data


def parse(data, signature, current):
    """Offre plus récente que `current`, None sinon ; ValueError si le manifeste est invalide."""
    if not verify(data, signature):
        raise ValueError('signature du manifeste TraceAlphaViewer invalide')
    manifest = json.loads(data.decode('utf-8'))
    match = _FILE.fullmatch(str(manifest.get('file', '')))
    version = str(manifest.get('version', ''))
    size = manifest.get('size')
    sha256 = str(manifest.get('sha256', ''))
    if (manifest.get('product') != PRODUCT or not match or match.group(1) != version
            or not isinstance(size, int) or not 0 < size <= _MAX_EXE
            or not re.fullmatch(r'[0-9A-Fa-f]{64}', sha256)):
        raise ValueError('manifeste TraceAlphaViewer incomplet')
    if _key(version) <= _key(current):
        return None
    return Offer(version, match.group(0), size, sha256.upper(), str(manifest.get('notes', ''))[:500])


def check():
    """Offre disponible pour l'exécutable courant, ou None."""
    current = current_version()
    if current is None:
        return None
    data = _get(URL + 'version.json', _MAX_MANIFEST)
    signature = _get(URL + 'version.json.sig', 4096)
    return parse(data, signature, current)


def _work():
    folder = Path(os.environ['LOCALAPPDATA']) / 'TraceAlphaViewer' / 'mise-a-jour'
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def download(offer, progress=None, cancel=None):
    """Télécharge et contrôle l'exécutable ; rend son chemin local."""
    target = _work() / offer.file
    partial = target.with_name(target.name + '.part')
    digest, received = hashlib.sha256(), 0
    request = urllib.request.Request(URL + offer.file, headers={'User-Agent': 'TraceAlphaViewer'})
    with urllib.request.urlopen(request, timeout=30) as response, open(partial, 'wb') as output:
        while True:
            if cancel is not None and cancel.is_set():
                raise InterruptedError('Mise à jour annulée.')
            block = response.read(1048576)
            if not block:
                break
            received += len(block)
            if received > offer.size:
                break
            digest.update(block)
            output.write(block)
            if progress:
                progress(received, offer.size)
    if received != offer.size or digest.hexdigest().upper() != offer.sha256:
        partial.unlink(missing_ok=True)
        raise OSError('Fichier téléchargé incomplet ou modifié : mise à jour abandonnée.')
    os.replace(partial, target)
    return target


def launch_install(downloaded):
    """Lance l'installation par le nouvel exécutable ; l'appelant ferme ensuite l'application."""
    subprocess.Popen([str(downloaded), '--install-update', sys.executable, str(os.getpid())],
                     close_fds=True, creationflags=getattr(subprocess, 'DETACHED_PROCESS', 0))


def _wait_process(pid, seconds=60):
    kernel = ctypes.windll.kernel32
    handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if handle:
        try:
            kernel.WaitForSingleObject(handle, seconds * 1000)
        finally:
            kernel.CloseHandle(handle)


def install(target, pid):
    """Exécuté par le nouvel exe : remplace `target` en place, puis le relance."""
    target = Path(target)
    if target.suffix.lower() != '.exe' or not target.is_file():
        return
    _wait_process(pid)
    backup = _work() / 'precedent.exe'
    for attempt in range(30):
        try:
            shutil.copyfile(target, backup)
            break
        except OSError:
            time.sleep(1)
    else:
        return
    try:
        # Réécriture du même fichier : l'icône du Bureau ne bouge pas.
        shutil.copyfile(sys.executable, target)
    except OSError:
        shutil.copyfile(backup, target)
    subprocess.Popen([str(target)], close_fds=True, creationflags=getattr(subprocess, 'DETACHED_PROCESS', 0))


def cleanup():
    """Supprime les téléchargements d'une mise à jour terminée."""
    folder = Path(os.environ.get('LOCALAPPDATA', '')) / 'TraceAlphaViewer' / 'mise-a-jour'
    if not folder.is_dir() or Path(sys.executable).resolve().parent == folder.resolve():
        return
    for item in folder.iterdir():
        try:
            item.unlink()
        except OSError:
            pass
