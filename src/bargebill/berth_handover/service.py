"""交接班计划：保留原泊位、跨班留额、赶潮优先与改排依据。"""
from dataclasses import dataclass, field
from datetime import timedelta
from math import ceil

from .contracts import HandoverLine
from .estimate import estimate_remaining_stay
from ..dock_sked.domain import tidal_berth_sheet_eligibility
from ..dock_sked.service import propose_tidal_berth_sheet_line
from ..settings import SHIFT_HOURS


@dataclass
class _Shift:
    index: int
    starts_at: object
    budget: int
    scheduled: list = field(default_factory=list)   # {'key','demand','kind','overcommit'}
    reserved: list = field(default_factory=list)    # 跨班班额保留
    preemptions: list = field(default_factory=list)
    tide_critical: list = field(default_factory=list)
    continuing: list = field(default_factory=list)

    @property
    def scheduled_demand(self):
        return sum(item['demand'] for item in self.scheduled)

    @property
    def reserved_demand(self):
        return sum(item['demand'] for item in self.reserved)

    @property
    def overcommitted(self):
        # 超出本班班额的部分；只有赶潮船在最后可行班次才允许超额。
        return max(0, self.scheduled_demand - self.budget)

    @property
    def available(self):
        return max(0, self.budget - self.scheduled_demand - self.reserved_demand)

    def present(self):
        return {
            'index': self.index, 'label': f'第{self.index + 1}班', 'starts_at': self.starts_at.isoformat(),
            'budget': self.budget,
            'scheduled': [item['key'] for item in self.scheduled],
            'scheduled_detail': [dict(item) for item in self.scheduled],
            'scheduled_demand': self.scheduled_demand,
            'reserved': [dict(item) for item in self.reserved],
            'reserved_demand': self.reserved_demand,
            'spent': self.scheduled_demand, 'remaining': self.available,
            'overcommitted': self.overcommitted,
            'preemptions': list(self.preemptions), 'tide_critical': list(self.tide_critical),
            'continuing': list(self.continuing),
        }


def last_feasible_shift(remaining_hours, shift_hours=SHIFT_HOURS):
    """最后一个能在潮窗截止前开工的班次；严格早于截止。"""
    if remaining_hours <= 0:
        return -1
    return ceil(remaining_hours / shift_hours) - 1


def occupancy_span(remaining_half_hours, shift_hours=SHIFT_HOURS):
    """剩余作业横跨几个作业班。"""
    if remaining_half_hours <= 0:
        return 1
    return max(1, ceil(remaining_half_hours / (shift_hours * 2)))


def _hold_reason(barge_manifest, forecast, freeze):
    """沿用受理与潮窗约束；在靠船不因这些告示离开泊位。"""
    return propose_tidal_berth_sheet_line(barge_manifest, forecast, freeze).tidal_berth_sheet_hold_reason


def _reserve_ahead(shifts, index, key, demand, last, kind):
    """按占用跨度把后续班额留出来；返回真正留到的班次序号。"""
    span = max(1, demand['span'])
    per_shift = max(1, ceil(demand['slots'] / span))
    placed = []
    for offset in range(1, span):
        target = index + offset
        if target >= len(shifts):
            break
        holder = shifts[target]
        amount = min(per_shift, holder.available)
        if amount <= 0:
            continue
        holder.reserved.append({'key': key, 'demand': amount, 'shift': target, 'kind': kind,
                                'soft': last > target, 'last_feasible': last})
        placed.append(target)
    return placed


def _relocate(shift, entry, shifts, reason, note):
    """把软保留挪到后面的班次，为赶潮船腾出班额。"""
    for later in shifts[shift.index + 1:]:
        if later.available >= entry['demand']:
            shift.reserved.remove(entry)
            later.reserved.append(dict(entry, shift=later.index, relocated_from=shift.index))
            shift.preemptions.append({'key': entry['key'], 'demand': entry['demand'], 'for': note,
                                      'from_shift': shift.index, 'to_shift': later.index, 'reason': reason})
            return True
    return False


def _displace(shift, item, shifts, prepared_by_key, reason):
    """把还能赶上后续班次的未开工船后移，腾出最后可行班额。"""
    victims = [entry for entry in shift.scheduled if entry['kind'] == 'starting' and entry['key'] != item['key']]
    victims.sort(key=lambda entry: (-prepared_by_key[entry['key']]['last'], -entry['demand'], entry['key']))
    for victim in victims:
        other = prepared_by_key[victim['key']]
        settled = {other['assigned_shift'], *other['spills']}
        for later in shifts[shift.index + 1:]:
            if later.index > other['last'] or later.index in settled or later.available < victim['demand']:
                continue
            shift.scheduled.remove(victim)
            later.scheduled.append(victim)
            other['assigned_shift'] = later.index
            other['reason'] = 'deferred_to_last_feasible'
            other['displaced_by'].append(item['key'])
            shift.preemptions.append({'key': victim['key'], 'demand': victim['demand'], 'for': item['key'],
                                      'from_shift': shift.index, 'to_shift': later.index, 'reason': reason})
            return True
    return False


def build_handover_lines(manifests, forecasts, snapshots, cohort_medians, cohort_support,
                         freeze, budget, shift_count=4, shift_hours=SHIFT_HOURS):
    """生成每船改排结果与各班占额。"""
    shift_count = max(1, int(shift_count))
    shifts = [_Shift(index, freeze + timedelta(hours=shift_hours * index), budget) for index in range(shift_count)]
    prepared = []

    for key, barge_manifest in manifests.items():
        forecast = forecasts[key]
        snapshot = snapshots.get(key)
        stay = estimate_remaining_stay(barge_manifest, forecast.chosen, cohort_medians.get(barge_manifest.hull_class),
                                       cohort_support.get(barge_manifest.hull_class, 0), snapshot)
        remaining_hours = (barge_manifest.sail_tide_limit - freeze).total_seconds() / 3600
        last = last_feasible_shift(remaining_hours, shift_hours)
        working = snapshot is not None and snapshot.state == 'working'
        completed = snapshot is not None and snapshot.state == 'completed'
        hold = None if working or completed else _hold_reason(barge_manifest, forecast, freeze)
        if hold is None and last < 0 and not working and not completed:
            hold = 'missed_window'
        prepared.append({'key': key, 'manifest': barge_manifest, 'forecast': forecast, 'snapshot': snapshot,
                         'stay': stay, 'last': last, 'working': working, 'completed': completed, 'hold': hold,
                         'allocations': [], 'assigned_shift': None, 'unfunded': 0, 'spills': (),
                         'reason': None, 'preempted': False, 'relocated': [], 'displaced_by': [],
                         'tide_critical': last == 0})
    prepared_by_key = {entry['key']: entry for entry in prepared}

    # 已开工的船保留原泊位：第 1 班照旧，跨班部分在后续班次留出班额。
    for item in sorted((entry for entry in prepared if entry['working']),
                       key=lambda entry: (-entry['forecast'].action_risk, entry['stay'].remaining_half_hours, entry['key'])):
        demand = item['stay'].remaining_slots
        shift = shifts[0]
        funded = min(demand, shift.available)
        # 在靠船无论班额是否够都必须留在原泊位：全额记账，超出部分体现为超额。
        shift.scheduled.append({'key': item['key'], 'demand': demand, 'kind': 'continuing', 'overcommit': demand - funded})
        shift.continuing.append(item['key'])
        item['allocations'].append({'shift': 0, 'demand': demand, 'unfunded': demand - funded})
        item['unfunded'] = demand - funded
        span = occupancy_span(item['stay'].remaining_half_hours, shift_hours)
        item['spills'] = tuple(_reserve_ahead(shifts, 0, item['key'], {'slots': demand, 'span': span}, item['last'], 'started_spill'))
        item['assigned_shift'] = 0
        if item['stay'].progress_missing:
            item['reason'] = 'berth_retained_progress_missing'
        elif item['unfunded']:
            item['reason'] = 'berth_retained_quota_short'
        else:
            item['reason'] = 'berth_retained'

    # 未开工的船：赶潮班次越早截止越先排；尽量兑现原班次（第 1 班）。
    def urgency(entry):
        return (entry['last'], -entry['forecast'].action_risk, entry['stay'].remaining_half_hours, entry['key'])

    for item in sorted((entry for entry in prepared if not entry['working'] and not entry['completed'] and entry['hold'] is None), key=urgency):
        demand = item['stay'].remaining_slots if item['stay'].uses_progress else item['manifest'].shift_slots
        item['demand'] = demand
        ceiling = shift_count - 1 if item['last'] >= shift_count else item['last']
        options = list(range(max(0, ceiling) + 1))
        placed = next((index for index in options if shifts[index].available >= demand), None)
        if placed is None and item['last'] >= 0:
            # 最后可行班次不容错过：先收跨班保留，再后移还能赶上的船，最后宁可超额。
            shift = shifts[max(0, ceiling)]
            for holder in [entry for entry in shift.reserved if entry['soft']]:
                if shift.available >= demand:
                    break
                if _relocate(shift, holder, shifts, 'tide_critical_takes_last_feasible_shift', item['key']):
                    item['preempted'] = True
                    item['relocated'].append(holder['key'])
            while shift.available < demand and _displace(shift, item, shifts, prepared_by_key,
                                                         'tide_critical_takes_last_feasible_shift'):
                item['preempted'] = True
            # 只有最后一个可行班次就在本班的赶潮船才允许超额；其余顺延或候补。
            if shift.available >= demand or item['last'] == 0:
                placed = shift.index
                if shift.available < demand:
                    item['overcommitted'] = True
        if placed is None:
            item['unfunded'] = demand
            item['reason'] = 'tide_quota_exhausted' if item['last'] == 0 else 'budget_exhausted'
            continue
        shift = shifts[placed]
        overcommit = max(0, demand - shift.available) if item.get('overcommitted') else 0
        shift.scheduled.append({'key': item['key'], 'demand': demand, 'kind': 'starting', 'overcommit': overcommit})
        if item['tide_critical']:
            shift.tide_critical.append(item['key'])
        if overcommit:
            item['unfunded'] = overcommit
        item['assigned_shift'] = placed
        item['allocations'].append({'shift': placed, 'demand': demand})
        item['reason'] = 'assigned' if placed == 0 else 'deferred_to_last_feasible'
        if overcommit:
            item['reason'] = 'tide_critical_over_quota'
        span = occupancy_span(item['stay'].remaining_half_hours, shift_hours)
        extra = _reserve_ahead(shifts, placed, item['key'], {'slots': demand, 'span': span}, item['last'], 'planned_spill')
        item['spills'] = tuple(extra)
        item['allocations'].extend({'shift': index, 'demand': demand} for index in extra)

    lines = []
    for item in prepared:
        barge_manifest, stay, forecast, snapshot = item['manifest'], item['stay'], item['forecast'], item['snapshot']
        remaining_hours = (barge_manifest.sail_tide_limit - freeze).total_seconds() / 3600
        costs, _, rule, _ = tidal_berth_sheet_eligibility(barge_manifest, remaining_hours)
        if item['completed']:
            status, reason = 'completed', 'unloaded_completed'
        elif item['working']:
            status, reason = 'continuing', item['reason']
        elif item['hold']:
            status, reason = 'held', item['hold']
        elif item['assigned_shift'] is not None:
            status, reason = 'scheduled', item['reason']
        else:
            status, reason = 'queued', item['reason']
        demand = stay.remaining_slots if (item['working'] or item['completed'] or stay.uses_progress) else barge_manifest.shift_slots
        reduction = max(0, barge_manifest.shift_slots - stay.remaining_slots)
        basis = {
            'forecast_basis': stay.basis, 'total_half_hours': round(stay.total_half_hours, 4),
            'cohort_actual_half_hours': round(stay.cohort_actual_half_hours, 4),
            'remaining_fraction': round(stay.remaining_fraction, 5), 'reduction': reduction,
            'original_shift': 0, 'assigned_shift': item['assigned_shift'], 'last_feasible_shift': item['last'],
            'tide_critical': item['last'] == 0, 'allocations': list(item['allocations']),
            'spills_into': list(item['spills']), 'unfunded_demand': item['unfunded'],
            'preempted': item['preempted'], 'preempted_keys': list(item['relocated']),
            'displaced_by': list(item['displaced_by']), 'overcommitted': bool(item.get('overcommitted')),
        }
        evidence = {
            'progress': None if snapshot is None else snapshot.evidence(),
            'cohort_actual_source': 'training_receipts_median',
            'quota_rule': 'started_keeps_berth;cross_shift_reserved;tide_critical_last_feasible_first',
        }
        lines.append(HandoverLine(
            key=item['key'], area=barge_manifest.wharf_sector, cohort=barge_manifest.hull_class,
            revision=barge_manifest.manifest_revision, status=status, reason=reason,
            demand=demand, berth=snapshot.berth if snapshot else None, original_berth=snapshot.berth if snapshot else None,
            original_shift=0, assigned_shift=item['assigned_shift'], total_forecast=stay.total_half_hours,
            remaining_half_hours=stay.remaining_half_hours, costs=costs, rule=rule, remaining_hours=remaining_hours,
            tide_critical=item['last'] == 0, started=item['working'] or item['completed'],
            progress_missing=bool(snapshot and snapshot.missing_progress),
            early_release_blocked=bool(item['working'] and snapshot and snapshot.missing_progress),
            reduction=reduction, spills_into=tuple(item['spills']), basis=basis, evidence=evidence,
        ))
    return tuple(lines), tuple(shifts)


def handover_audit(lines, shifts, budget):
    counts = {'continuing': 0, 'completed': 0, 'scheduled': 0, 'queued': 0, 'held': 0}
    for line in lines:
        counts[line.status] += 1
    shift_rows = [shift.present() for shift in shifts]
    return {
        'counts': counts, 'shift_count': len(shifts), 'budget_per_shift': budget,
        'opening': budget * len(shifts), 'capacity': budget * len(shifts),
        'scheduled': sum(row['scheduled_demand'] for row in shift_rows),
        'reserved': sum(row['reserved_demand'] for row in shift_rows),
        'remaining': sum(row['remaining'] for row in shift_rows),
        'spent': sum(row['scheduled_demand'] for row in shift_rows),
        'overcommitted': sum(row['overcommitted'] for row in shift_rows),
        # 无法排入的当班需求：在靠船超班额的部分，加上候补单的需求（留置属规则保护，不占班额）。
        'unfunded': sum(line.basis['unfunded_demand'] for line in lines) + sum(line.demand for line in lines if line.status == 'queued'),
        'early_release_blocked': sum(line.early_release_blocked for line in lines),
        'tide_critical': sum(line.tide_critical for line in lines),
        'reductions': sum(line.reduction for line in lines),
        'redistributed': sum(1 for line in lines if line.assigned_shift not in (None, 0)),
        'spills': sum(len(line.spills_into) for line in lines),
    }


def replan_basis(lines, shifts):
    """签发后解释每个改排：原班次、现班次、挪动了谁的保留、依据。"""
    moved, continued = [], []
    for line in lines:
        entry = {
            'key': line.key, 'status': line.status, 'reason': line.reason,
            'original_shift': line.original_shift, 'assigned_shift': line.assigned_shift,
            'last_feasible_shift': line.basis['last_feasible_shift'], 'tide_critical': line.tide_critical,
            'started': line.started, 'berth': line.berth, 'spills_into': list(line.spills_into),
            'allocations': list(line.basis['allocations']), 'reduction': line.reduction,
            'forecast_basis': line.basis['forecast_basis'], 'preempted_keys': line.basis['preempted_keys'],
            'displaced_by': line.basis['displaced_by'],
        }
        if line.started:
            entry['why'] = 'started_keeps_original_berth'
            continued.append(entry)
        elif line.assigned_shift not in (None, 0):
            entry['why'] = 'deferred_to_last_feasible_shift'
            moved.append(entry)
        elif line.status == 'queued':
            entry['why'] = 'no_quota_left'
            moved.append(entry)
    preemptions = [item for shift in shifts for item in shift.preemptions]
    return {'shifts': [shift.present() for shift in shifts], 'moved': moved, 'continued': continued,
            'preemptions': preemptions}
