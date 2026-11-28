from collections import defaultdict
from math import fsum


def tidal_berth_sheet_channel_summary(tidal_berth_sheet):
    opening = tidal_berth_sheet.tidal_berth_sheet_unused_channels
    if len(opening) != 3:
        raise ValueError('unexpected_channel_count')
    accepted = tidal_berth_sheet.tidal_berth_sheet_selected()
    used = [sum(row.propose_tidal_berth_sheet_line.tidal_berth_sheet_resource_units[index] for row in accepted) for index in range(3)]
    result = []
    for index, name in enumerate(('primary', 'secondary', 'transport')):
        left = opening[index]
        result.append({'channel': name, 'used': used[index], 'reserved': tidal_berth_sheet.tidal_berth_sheet_protected_units[index],
                       'remaining': left, 'opening': used[index] + left + tidal_berth_sheet.tidal_berth_sheet_protected_units[index]})
    return result


def order_key(tidal_berth_sheet_priority, hours, key):
    if hours < 0:
        raise ValueError('negative_dispatch_window')
    return (-tidal_berth_sheet_priority, hours, key)


def dock_stay_estimate_exposure_by_group(rows, berthing_receipt_outcomes):
    groups = defaultdict(list)
    for row in rows:
        if row.propose_tidal_berth_sheet_line.key not in berthing_receipt_outcomes:
            raise ValueError('outcome_not_matched')
        groups[row.propose_tidal_berth_sheet_line.hull_class].append((row.status, berthing_receipt_outcomes[row.propose_tidal_berth_sheet_line.key], row.propose_tidal_berth_sheet_line.dredge_rank))
    result = {}
    for name, values in groups.items():
        total = len(values)
        accepted = sum(status == 'scheduled' for status, _, _ in values)
        weighted = fsum(risk * dredge_rank for status, risk, dredge_rank in values if status == 'scheduled')
        result[name] = {'orders': total, 'accepted': accepted,
                        'share': round(accepted / total, 5),
                        'weighted_risk': round(weighted, 3)}
    return result


def decision_lag(first_available, released_at):
    if released_at < first_available:
        raise ValueError('release_before_availability')
    return round((released_at - first_available).total_seconds() / 3600, 4)
