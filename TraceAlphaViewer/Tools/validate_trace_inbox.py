"""Réception FTPS simulée, sans accès réseau ni traces client."""
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Models import trace_inbox as inbox
from Models.omega_analysis import _companion_files


def main():
    cancel = threading.Event()
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, 'w') as bundle:
        bundle.writestr('Alpha/TracAlpha1.old', '* 13|09:00:00.0 OUVERTURE DE LA TRACE le 13/12/2026\n')
        bundle.writestr('Omega/TracOmega001.old', '* 13|09:00:00.0 OUVERTURE DE LA TRACE le 13/12/2026\n')
    data = archive.getvalue()
    old = '2026-12-18_17h30'
    new = old + 'm05s_123456700'
    folders = [old]

    def exchange(password, lines, event):
        output = ''
        for line in lines:
            if line.startswith('output = '):
                Path(json.loads(line[9:])).write_bytes(data)
                return 0, ''
            if not line.startswith('url = '):
                continue
            folder = line.rstrip('"/').split('/')[-1]
            if folder in folders:
                output += f'type=file;size={len(data)}; trace.zip\n'
                output += 'type=file;size=1; autre.zip.part\n'
            else:
                for name in (['Test'] if folder == 'alpha' else folders):
                    output += f'type=dir;modify=20261218173000; {name}\n'
            output += '\n@@fin 226@@\n'
        return 0, output

    with patch.object(inbox, '_curl', exchange), tempfile.TemporaryDirectory() as dest:
        reader = inbox.Inbox()
        assert len(reader.refresh('test', cancel)) == 1
        folders.append(new)
        uploads = reader.refresh('test', cancel)
        assert [item.folder for item in uploads] == [new, old]
        alpha = inbox.fetch(uploads[0], 'test', dest, cancel)
        assert alpha.name == 'TracAlpha1.old' and alpha.is_file()
        found = list(_companion_files([{'filepath': str(alpha)}], []))
        assert [path.name for path, _ in found] == ['TracOmega001.old']
    check_purge(cancel)
    print('OK')


def check_purge(cancel):
    """Nettoyage : plus de 7 jours d'après la date d'envoi, ZIP puis dossier."""
    from datetime import datetime
    now = datetime(2026, 12, 21, 12, 0)
    kept = inbox.Upload('Test', '2026-12-14_12h00m01s_000000000', 'récent.zip', 1)
    old = inbox.Upload('Phie des Vignes', '2026-12-14_11h59', 'trace.zip', 1)
    assert inbox.expired([kept, old], now) == [old]
    sent = []

    def exchange(password, lines, event):
        sent.append(lines)
        return 0, ''

    with patch.object(inbox, '_curl', exchange):
        inbox.purge([old], 'test', cancel)
    assert sent == [['head', 'quote = "DELE alpha/Phie des Vignes/2026-12-14_11h59/trace.zip"',
                     'quote = "*RMD alpha/Phie des Vignes/2026-12-14_11h59"', 'url = "ftp://mekalab.net/"']], sent
    with patch.object(inbox, '_curl', lambda *args: (21, '')):
        try:
            inbox.purge([old], 'test', cancel)
        except inbox.InboxError as exc:
            assert 'Suppression refusée' in str(exc)
        else:
            raise AssertionError('suppression refusée non signalée')
    reader = inbox.Inbox()
    reader._pharmacies = {'Phie des Vignes': ['20261214', [old]]}
    reader.forget([old])
    assert reader._pharmacies['Phie des Vignes'][0] is None


if __name__ == '__main__':
    main()
