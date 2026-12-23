"""Construit l'executable Windows autonome avec le logo et le rapport web."""
from datetime import datetime
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]


def main():
    if sys.platform != 'win32':
        raise SystemExit('La construction du .exe doit etre lancee sous Windows')
    try:
        import tkinter
        interpreter = tkinter.Tcl()
        interpreter.eval('info library')
    except Exception as exc:
        raise SystemExit(f'Tcl/Tk inaccessible : construction abandonnee pour eviter un .exe incomplet. {exc}')
    # Mot de passe FTPS du SAV, relu dans le fichier protégé de ce compte (comme MekaGyver).
    sys.path.insert(0, str(ROOT / 'TraceAlphaViewer'))
    from Models.trace_inbox import _dpapi, password_path
    try:
        password = _dpapi('CryptUnprotectData', password_path().read_bytes()).decode('utf-8')
    except (OSError, UnicodeDecodeError) as exc:
        raise SystemExit(f'Mot de passe FTPS du SAV absent de ce compte Windows ({exc}) : '
                         'lancez tools\\configure-sav-ftps.ps1 de MekaGyver.')
    if not password:
        raise SystemExit('Mot de passe FTPS du SAV vide.')
    secret = ROOT / 'TraceAlphaViewer' / '_build_secret.py'
    secret.write_text(f'PASSWORD = {password!r}\n', encoding='utf-8')
    # Version de la mise à jour : date et heure de compilation (AAAA.MM.JJ.HHMM).
    version = datetime.now().strftime('%Y.%m.%d.%H%M')
    (ROOT / 'TraceAlphaViewer' / '_build_version.py').write_text(
        f"VERSION = '{version}'\n", encoding='utf-8')
    try:
        subprocess.run([
            sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean',
            '--distpath', str(ROOT / 'dist'), '--workpath', str(ROOT / 'build'),
            str(ROOT / 'TraceAlphaViewer.spec'),
        ], cwd=ROOT, check=True)
    finally:
        secret.unlink(missing_ok=True)
    executable = ROOT / 'dist' / 'TraceAlphaViewer.exe'
    subprocess.run([str(executable), '--validate-startup'], cwd=ROOT,
                   check=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
    (ROOT / 'dist' / 'TraceAlphaViewer.version').write_text(version, encoding='utf-8')
    print(f'Executable {version} construit et demarrage masque valide : {executable}')


if __name__ == '__main__':
    main()
