"""Horloge et observations brutes partagées par les bilans robot."""

from datetime import date, datetime, timedelta
import re

from Parser.trace_source import canonical_lines


STAMP = re.compile(r'^\s*[A-Za-z*]?\s*\.?\s*(\d{1,2})\|(\d{2}):(\d{2}):(\d{2})\.(\d)')
_OPENING = re.compile(r'(?:OUVERTURE DE LA TRACE|cr\S*ation de la trace).*?\ble\s+(\d{2}/\d{2}/\d{4})', re.I)
_RELAYED = ('UDP', '@', 'OMEGA:', 'ALPHA:')
_TENTHS = {str(digit): digit for digit in range(10)}
TICKS_PER_DAY = 864000
ALPHA_MEASUREMENT = re.compile(
    r"MAJ \(APRES-MESURE-LARG\) bt IdA:(\d+) '([^']*)' "
    r"\(nvlle lxH:(\d+)x(\d+) \[x(\d+)\] [^)]*\)\(BdD:(\d+)x(\d+)x(\d+)\)")
ALPHA_VALID_BOX = re.compile(r'ajoute cette boite \(id:(\d+)\s+(\S+)\).*liste des boites valides', re.I)
ALPHA_SERIAL_HISTORY = re.compile(r'Historise Lot, SN et DP pour (\S+) .*?\bsn:([A-Za-z0-9]{7,})\b', re.I)
ALPHA_CAMERA_SERIAL = re.compile(r"idCB[12]:\s*-->\s*R.f:(\S+) .*?\bSN:([A-Za-z0-9]{7,})\b", re.I)


def dated_rows(path, *, native_only=False, native_exceptions=()):
    day = None
    epoch = 0
    tick = None
    # Les lignes d'une même seconde partagent leur préfixe : seul le dixième est relu.
    prefix = base = None
    end = 0
    for line, raw, _ in canonical_lines(path):
        special = 'DE LA TRACE' in raw.upper() or 'version logiciel VBalpha:' in raw
        repeated = (_TENTHS.get(raw[end - 1:end])
                    if prefix is not None and not special and raw.startswith(prefix) else None)
        if repeated is None:
            stamp = STAMP.match(raw)
            body = stamp.end() if stamp else 0
        else:
            body = end
        if native_only and line not in native_exceptions and raw[body:].lstrip().startswith(_RELAYED):
            continue
        if repeated is not None:
            tick = base + repeated if base is not None else None
            yield line, raw, tick, epoch
            continue
        if special:
            prefix = None
            if opening := _OPENING.search(raw):
                try:
                    day = datetime.strptime(opening[1], '%d/%m/%Y').date()
                except ValueError:
                    day = None
                epoch += 1
                tick = None
            elif 'FERMETURE DE LA TRACE' in raw or 'version logiciel VBalpha:' in raw:
                epoch += 1
                tick = None
        if stamp:
            number, h, m, s, tenth = map(int, stamp.groups())
            if day is not None and number != day.day:
                try:
                    if number < day.day:
                        day = ((day.replace(day=28) + timedelta(days=4)).replace(day=number)
                               if day.day >= 28 and number <= 3 else None)
                    else:
                        day = day.replace(day=number)
                except ValueError:
                    day = None
            base = (day.toordinal() * TICKS_PER_DAY + 36000 * h + 600 * m + 10 * s
                    if day is not None else None)
            tick = base + tenth if base is not None else None
            prefix, end = raw[:body - 1], body
        yield line, raw, tick, epoch


def clock_label(tick):
    if tick is None:
        return ''
    ordinal, rest = divmod(tick, TICKS_PER_DAY)
    h, rest = divmod(rest, 36000)
    m, rest = divmod(rest, 600)
    s, tenth = divmod(rest, 10)
    return f'{date.fromordinal(ordinal):%d/%m/%Y} {h:02d}:{m:02d}:{s:02d}.{tenth}'


def source_stat(path):
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns
