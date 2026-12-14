"""Décodage des enregistrements de la liste des boîtes T5 envoyée au robot."""

_SEPARATORS = ('<Dc2>', chr(182))


def t5_list_records(text, minimum_fields=23):
    if 'ALPHA:T5-LIST-PACK' not in text:
        return []
    chunks = text.split('@')
    for separator in _SEPARATORS:
        if separator not in text:
            continue
        records = []
        for part in chunks:
            if separator in part:
                fields = part.removeprefix(separator).split(separator)
                if len(fields) >= minimum_fields and fields[0].isdigit():
                    records.append(fields)
        if records:
            return records
    return []
