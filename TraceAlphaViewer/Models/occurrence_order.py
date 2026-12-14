"""Ordre de présentation des preuves ; les calculs gardent leur chronologie."""


def recent_proofs(samples, limit=None):
    rows = sorted(samples, key=lambda row: (row.get('line', 0), row.get('display_frame_index', -1),
                                          row.get('display_line', 0)), reverse=True)
    return rows if limit is None else rows[:limit]


def recent_days(days):
    return sorted(days, key=lambda row: (row.get('date', ''),
        max((proof.get('line', 0) for proof in row.get('examples', []) + row.get('pick_examples', [])), default=0)),
        reverse=True)


def latest_incident_line(incident):
    lines = [incident.last_line, *incident.event_lines]
    lines.extend(proof.get('line', 0) for proof in incident.examples)
    for day in incident.metrics.get('daily', []):
        lines.extend(proof.get('line', 0) for proof in day.get('examples', []) + day.get('pick_examples', []))
    return max(lines, default=incident.first_line)


def order_group_evidence(group):
    """Rebâtit les tranches avant l'attribution des identifiants et des liens."""
    original = group['examples']
    group['incidents'] = sorted(group.get('incidents', []), key=lambda row: row['last_line'], reverse=True)
    if 'series' in group:
        rows = sorted(group['series'], key=lambda row: row['last_line'], reverse=True)
    elif 'daily' in group:
        rows = recent_days(group['daily'])
    else:
        group['examples'] = recent_proofs(original)
        return
    examples = []
    for row in rows:
        start, count = row['example_start'], row['example_count']
        proofs = recent_proofs(original[start:start + count])
        row['example_start'] = len(examples)
        examples.extend(proofs)
    group['daily' if 'daily' in group else 'series'] = rows
    group['examples'] = examples
    if 'pick_examples' in group:
        group['pick_examples'] = recent_proofs(group['pick_examples'])
