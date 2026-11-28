from collections import Counter
from math import fsum

from ..settings import HIGH_FIRST, TARGET_MAX, EXPOSURE_LIMIT
from .contracts import Readout


def dock_stay_estimate_observed_risk(value):
    return value if HIGH_FIRST else TARGET_MAX - value


def balance_tidal_berth_sheet(tidal_berth_sheet, tidal_berth_sheet_capacity):
    count = Counter(row.status for row in tidal_berth_sheet.rows)
    if set(count) - {'scheduled', 'held', 'queued'}:
        raise ValueError('invalid_decision_status')
    accepted = tidal_berth_sheet.tidal_berth_sheet_selected()
    planned_units = sum(row.propose_tidal_berth_sheet_line.shift_slots for row in accepted)
    if planned_units + tidal_berth_sheet.remaining != tidal_berth_sheet_capacity.total or tidal_berth_sheet.remaining < 0:
        raise ValueError('dispatch_capacity_mismatch')
    tidal_berth_sheet_consumed = tuple(sum(row.propose_tidal_berth_sheet_line.tidal_berth_sheet_resource_units[index] for row in accepted) for index in range(len(tidal_berth_sheet_capacity.tidal_berth_sheet_channels)))
    for idx, opening in enumerate(tidal_berth_sheet_capacity.tidal_berth_sheet_channels):
        left = tidal_berth_sheet.tidal_berth_sheet_unused_channels[idx]
        if left < 0 or tidal_berth_sheet_consumed[idx] + left + tidal_berth_sheet.tidal_berth_sheet_protected_units[idx] != opening:
            raise ValueError(f'channel_balance_mismatch:{idx}')
    by_area = Counter(row.propose_tidal_berth_sheet_line.wharf_sector for row in accepted)
    if any(used > tidal_berth_sheet_capacity.area_limit for used in by_area.values()):
        raise ValueError('area_cap_mismatch')
    return {
        'counts': {status: count[status] for status in ('scheduled', 'held', 'queued')},
        'capacity': tidal_berth_sheet_capacity.total, 'spent': planned_units, 'unused': tidal_berth_sheet.remaining,
        'channels_used': tidal_berth_sheet_consumed, 'channels_remaining': tidal_berth_sheet.tidal_berth_sheet_unused_channels,
        'reserved': tidal_berth_sheet.tidal_berth_sheet_protected_units, 'opening': tidal_berth_sheet_capacity.tidal_berth_sheet_channels,
    }


def settle_tidal_berth_sheet(schedule, berthing_receipt_outcomes):
    values = []
    exposed = missed = held = 0
    groups = {}
    for action in schedule.rows:
        item = action.propose_tidal_berth_sheet_line
        group = groups.setdefault(item.hull_class, {'observed': 0, 'high_risk': 0, 'caught': 0})
        group['observed'] += 1
        if item.key not in berthing_receipt_outcomes:
            raise ValueError('outcome_not_matched')
        risk = dock_stay_estimate_observed_risk(berthing_receipt_outcomes[item.key])
        if risk < EXPOSURE_LIMIT:
            continue
        group['high_risk'] += 1
        exposed += 1
        if action.status == 'scheduled':
            values.append(risk * item.dredge_rank)
            group['caught'] += 1
        else:
            missed += 1
            held += int(action.status == 'held')
    return Readout(len(schedule.tidal_berth_sheet_selected()), exposed, missed, held, round(fsum(values), 4), groups)


def tidal_berth_sheet_totals(tidal_berth_sheet):
    districts = {}
    for row in tidal_berth_sheet.rows:
        ticket = row.propose_tidal_berth_sheet_line
        item = districts.setdefault(ticket.wharf_sector, {'scheduled': 0, 'held': 0, 'queued': 0, 'unserved_priority': 0.0,
                                                 'spent': 0, 'channel_use': [0] * len(ticket.tidal_berth_sheet_resource_units)})
        item[row.status] += 1
        if row.status == 'scheduled':
            item['spent'] += ticket.shift_slots
            for index, cost in enumerate(ticket.tidal_berth_sheet_resource_units):
                item['channel_use'][index] += cost
        elif row.status == 'queued':
            item['unserved_priority'] += ticket.tidal_berth_sheet_priority
    for item in districts.values():
        item['unserved_priority'] = round(item['unserved_priority'], 4)
    return dict(sorted(districts.items()))
