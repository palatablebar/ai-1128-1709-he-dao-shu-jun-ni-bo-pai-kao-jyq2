def freshness(readings):
    """Mooring data uses the time the dredge barge reports, not the next tide bulletin."""
    result = {'within_hour': [], 'late': []}
    for row in readings:
        if row.phase != 'current':
            continue
        lag = (row.received_at - row.observed_at).total_seconds() / 3600
        bucket = 'within_hour' if lag <= 1 else 'late'
        result[bucket].append({'key': row.key, 'lag_hours': round(lag, 3)})
    return result


def dock_ledger(rows):
    """Dock windows are consumed by berth hours; retained barge capacity must not look spent."""
    ledger = {}
    for item in rows:
        area = ledger.setdefault(item['area'], {'scheduled': 0, 'held': 0, 'queued': 0, 'units': 0})
        area[item['status']] += 1
        if item['status'] == 'scheduled':
            area['units'] += item['demand']
    return ledger
