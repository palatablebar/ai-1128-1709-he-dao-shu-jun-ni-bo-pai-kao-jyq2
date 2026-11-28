from collections import Counter

from .contracts import TidalBerthSheet, TidalBerthSheetCapacity, TidalBerthSheetLine, TidalBerthSheetCandidate
from .domain import tidal_berth_sheet_eligibility, prioritize, tidal_berth_sheet_protected_units
from ..settings import MAX_AREA_SHARES


def propose_tidal_berth_sheet_line(barge_manifest, tide_clearance, manifest_correction_frozen_at, dock_stay_estimate_baseline=None):
    remaining = (barge_manifest.sail_tide_limit - manifest_correction_frozen_at).total_seconds() / 3600
    tidal_berth_sheet_resource_units, local_hold, rule, multiplier = tidal_berth_sheet_eligibility(barge_manifest, remaining)
    tidal_berth_sheet_protective_hold = ('custody_locked' if barge_manifest.water_gauge_pending else 'missing_clearance' if not barge_manifest.navigator_signed
                       else 'missed_window' if remaining <= 0 else 'requires_evidence' if tide_clearance.requires_review
                       else local_hold)
    effect = tide_clearance.action_risk if dock_stay_estimate_baseline is None else dock_stay_estimate_baseline
    tidal_berth_sheet_priority = prioritize(barge_manifest, remaining, tidal_berth_sheet_resource_units, effect, multiplier)
    return TidalBerthSheetCandidate(barge_manifest.key, barge_manifest.wharf_sector, barge_manifest.hull_class, tidal_berth_sheet_resource_units, barge_manifest.shift_slots, tidal_berth_sheet_priority,
                  tidal_berth_sheet_protective_hold, rule, round(remaining, 2), barge_manifest.dredge_rank)


class _ShiftLedger:
    def __init__(self, opening):
        self.protected = tidal_berth_sheet_protected_units(opening)
        self.balances = [limit - hold for limit, hold in zip(opening.tidal_berth_sheet_channels, self.protected, strict=True)]
        self.ticket_budget = opening.total
        self.max_area = opening.area_limit
        self.area_slots = Counter()
        self.group_slots = Counter()

    def try_assign(self, ticket):
        if ticket.shift_slots > self.ticket_budget:
            return 'budget_exhausted'
        if ticket.hull_class in MAX_AREA_SHARES and self.group_slots[ticket.hull_class] >= MAX_AREA_SHARES[ticket.hull_class]:
            return 'cohort_limit'
        if self.area_slots[ticket.wharf_sector] == self.max_area:
            return 'area_limit'
        bundle = tuple(balance - cost for balance, cost in zip(self.balances, ticket.tidal_berth_sheet_resource_units, strict=True))
        for channel, residual in enumerate(bundle):
            if residual < 0:
                return f'channel_exhausted:{channel}'
        self.balances[:] = bundle
        self.ticket_budget -= ticket.shift_slots
        self.area_slots[ticket.wharf_sector] += 1
        self.group_slots[ticket.hull_class] += 1
        return 'assigned'


def prepare_tidal_berth_sheet(tidal_berth_sheet_candidates, tidal_berth_sheet_capacity):
    tidal_berth_sheet_candidates = tuple(tidal_berth_sheet_candidates)
    candidates = {ticket.key: ticket for ticket in tidal_berth_sheet_candidates}
    if len(tidal_berth_sheet_candidates) != len(candidates):
        raise ValueError('duplicate_dispatch_key')
    ledger = _ShiftLedger(tidal_berth_sheet_capacity)
    queue = sorted(candidates.values(), key=lambda ticket: (-ticket.tidal_berth_sheet_priority, ticket.tidal_berth_sheet_hours_left, ticket.key))
    tidal_berth_sheet_items = []
    for ticket in queue:
        if ticket.tidal_berth_sheet_hold_reason:
            tidal_berth_sheet_items.append(TidalBerthSheetLine(ticket, 'held', ticket.tidal_berth_sheet_hold_reason))
            continue
        ruling = ledger.try_assign(ticket)
        tidal_berth_sheet_items.append(TidalBerthSheetLine(ticket, 'scheduled' if ruling == 'assigned' else 'queued', ruling))
    return TidalBerthSheet(tuple(tidal_berth_sheet_items), ledger.ticket_budget, tuple(ledger.balances), ledger.protected)


def scenario(tidal_berth_sheet_candidates, regular: TidalBerthSheetCapacity, amended: TidalBerthSheetCapacity):
    original, proposed = prepare_tidal_berth_sheet(tidal_berth_sheet_candidates, regular), prepare_tidal_berth_sheet(tidal_berth_sheet_candidates, amended)
    dock_stay_estimate_baseline = {row.propose_tidal_berth_sheet_line.key: row for row in original.rows}
    moved = []
    for row in proposed.rows:
        before = dock_stay_estimate_baseline[row.propose_tidal_berth_sheet_line.key]
        if (before.status, before.reason) == (row.status, row.reason):
            continue
        moved.append({'key': row.propose_tidal_berth_sheet_line.key, 'area': row.propose_tidal_berth_sheet_line.wharf_sector,
                      'was': before.status, 'now': row.status, 'before_reason': before.reason,
                      'new_reason': row.reason, 'demand': row.propose_tidal_berth_sheet_line.shift_slots})
    return {
        'initial': regular.total, 'proposed': amended.total, 'changes': moved,
        'before_scheduled': len(original.tidal_berth_sheet_selected()), 'after_scheduled': len(proposed.tidal_berth_sheet_selected()),
        'in': [row['key'] for row in moved if row['now'] == 'scheduled' and row['was'] != 'scheduled'],
        'out': [row['key'] for row in moved if row['now'] != 'scheduled' and row['was'] == 'scheduled'],
    }


def tidal_berth_sheet_unmet(tidal_berth_sheet_candidates, tidal_berth_sheet):
    accepted = {row.propose_tidal_berth_sheet_line.key: row for row in tidal_berth_sheet.rows}
    findings = []
    for item in sorted(tidal_berth_sheet_candidates, key=lambda ticket: (-ticket.tidal_berth_sheet_priority, ticket.key)):
        if accepted[item.key].status == 'scheduled':
            continue
        for nearby in tidal_berth_sheet_candidates:
            if nearby.key == item.key or nearby.wharf_sector != item.wharf_sector or accepted[nearby.key].status != 'scheduled':
                continue
            if nearby.tidal_berth_sheet_priority > item.tidal_berth_sheet_priority and item.tidal_berth_sheet_resource_units[2] < nearby.tidal_berth_sheet_resource_units[2]:
                findings.append({'blocked': item.key, 'used': nearby.key, 'area': nearby.wharf_sector,
                                 'priority_gap': round(nearby.tidal_berth_sheet_priority - item.tidal_berth_sheet_priority, 4),
                                 'channel_gap': [used - blocked for used, blocked in zip(nearby.tidal_berth_sheet_resource_units, item.tidal_berth_sheet_resource_units)]})
                break
    return findings[:20]
