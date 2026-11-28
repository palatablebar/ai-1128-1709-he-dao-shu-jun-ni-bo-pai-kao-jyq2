from dataclasses import replace
from datetime import timedelta

import pytest

from bargebill.dock_sked.contracts import TidalBerthSheetCapacity, TidalBerthSheetCandidate
from bargebill.dock_sked.domain import tidal_berth_sheet_eligibility, tidal_berth_sheet_protected_units
from bargebill.dock_sked.service import prepare_tidal_berth_sheet, propose_tidal_berth_sheet_line
from bargebill.settings import CHANNEL_LIMITS


def job(key, wharf_sector='东区', tidal_berth_sheet_priority=4, cost=(1, 1, 1), shift_slots=1, gate=None):
    return TidalBerthSheetCandidate(key, wharf_sector, 'fixture-group', cost, shift_slots, tidal_berth_sheet_priority, gate, '验证申请', 8, 2)


def test_protected_receipts_hold_even_under_large_budget(tidal_berth_sheet_desk):
    tidal_berth_sheet = tidal_berth_sheet_desk.tidal_berth_sheet(150)
    decisions = {item['key']: item for item in tidal_berth_sheet['rows']}
    protected = [row for row in tidal_berth_sheet_desk.active_barge_manifests.values() if row.water_gauge_pending]
    assert protected
    for row in protected:
        assert decisions[row.key]['status'] == 'held'
        assert decisions[row.key]['reason'] == 'custody_locked'


def test_zero_budget_only_queues_eligible_rows(tidal_berth_sheet_desk):
    document = tidal_berth_sheet_desk.tidal_berth_sheet(0)
    assert document['audit']['spent'] == 0
    assert document['audit']['counts']['scheduled'] == 0
    assert document['audit']['counts']['held'] > 0
    assert document['audit']['counts']['queued'] > 0
    assert all(row['reason'] == 'budget_exhausted' for row in document['rows'] if row['status'] == 'queued')


def test_shared_area_quota_prevents_same_area_from_occupying_every_slot():
    rows = [job('C', wharf_sector='西区'), job('A'), job('B')]
    sheet = prepare_tidal_berth_sheet(rows, TidalBerthSheetCapacity(5, (6, 6, 6), 1))
    decisions = {row.propose_tidal_berth_sheet_line.key: row for row in sheet.rows}
    assert decisions['A'].status == decisions['C'].status == 'scheduled'
    assert decisions['B'].reason == 'area_limit'
    assert sheet.remaining == 3


def test_trap_19_priority_is_order_independent():
    # TRAP-19
    before = [job('B'), job('D', tidal_berth_sheet_priority=10), job('A')]
    cap = TidalBerthSheetCapacity(2, (6, 6, 6), 3)
    a, b = prepare_tidal_berth_sheet(before, cap), prepare_tidal_berth_sheet(list(reversed(before)), cap)
    assert a == b
    assert [r.propose_tidal_berth_sheet_line.key for r in a.tidal_berth_sheet_selected()] == ['D', 'A']


def test_failed_channel_does_not_partially_debit_other_channels():
    cap = TidalBerthSheetCapacity(9, (4, 0, 5), 3)
    impossible = job('X', tidal_berth_sheet_priority=9, cost=(3, 1, 0))
    tidal_berth_sheet_possible = job('Y', tidal_berth_sheet_priority=1, cost=(2, 0, 1))
    sheet = prepare_tidal_berth_sheet([impossible, tidal_berth_sheet_possible], cap)
    assert sheet.rows[0].reason == 'channel_exhausted:1'
    assert sheet.rows[1].status == 'scheduled'
    assert sheet.remaining == 8
    assert all(balance >= 0 for balance in sheet.tidal_berth_sheet_unused_channels)


def test_duplicate_work_order_is_rejected_without_returning_partial_plan():
    with pytest.raises(ValueError, match='duplicate_dispatch_key'):
        prepare_tidal_berth_sheet([job('same'), job('same', wharf_sector='西区')], TidalBerthSheetCapacity(10, (10, 10, 10), 2))


def test_due_at_exact_freeze_is_hold(tidal_berth_sheet_desk, tidal_berth_sheet_eligible):
    review = tidal_berth_sheet_desk.forecasts[tidal_berth_sheet_eligible.key]
    due = replace(tidal_berth_sheet_eligible, sail_tide_limit=tidal_berth_sheet_desk.manifest_correction_window.manifest_correction_frozen_at)
    result = propose_tidal_berth_sheet_line(due, review, tidal_berth_sheet_desk.manifest_correction_window.manifest_correction_frozen_at)
    assert result.tidal_berth_sheet_hours_left == 0
    assert result.tidal_berth_sheet_hold_reason == 'missed_window'


def test_contract_cannot_reserve_more_than_exists():
    for limit in [(0, 0, 0), CHANNEL_LIMITS]:
        reserve = tidal_berth_sheet_protected_units(TidalBerthSheetCapacity(30, limit, 4))
        assert len(reserve) == len(limit)
        assert all(0 <= amount <= count for amount, count in zip(reserve, limit))


def test_domain_constraint_is_seen_from_plan_evidence(tidal_berth_sheet_desk):
    for entry in tidal_berth_sheet_desk.tidal_berth_sheet()['rows']:
        row = tidal_berth_sheet_desk.active_barge_manifests[entry['key']]
        hours = (row.sail_tide_limit - tidal_berth_sheet_desk.manifest_correction_window.manifest_correction_frozen_at).total_seconds() / 3600
        tidal_berth_sheet_resource_units, hold, rule, weight = tidal_berth_sheet_eligibility(row, hours)
        assert tidal_berth_sheet_resource_units == entry['costs']
        assert rule == entry['rule']
        assert weight > 0


def test_budget_alternative_reports_exactly_the_added_and_removed_work_orders(tidal_berth_sheet_desk):
    before, after = tidal_berth_sheet_desk.tidal_berth_sheet(0), tidal_berth_sheet_desk.tidal_berth_sheet(25)
    net = tidal_berth_sheet_desk.alternatives(0, 25)
    existing = {x['key'] for x in before['rows'] if x['status'] == 'scheduled'}
    upcoming = {x['key'] for x in after['rows'] if x['status'] == 'scheduled'}
    assert set(net['in']) == upcoming - existing
    assert set(net['out']) == existing - upcoming
    assert net['before_scheduled'] == len(existing)
    assert net['after_scheduled'] == len(upcoming)
    water_gauge_pending = {x['key'] for x in before['rows'] if x['reason'] == 'custody_locked'}
    assert not water_gauge_pending.intersection(row['key'] for row in net['changes'])
    assert not tidal_berth_sheet_desk.alternatives(25,25)['changes']


def test_unmet_orders_reference_a_real_accepted_order_not_an_imaginary_slot():
    from bargebill.dock_sked.service import tidal_berth_sheet_unmet
    rows = [job('accepted', wharf_sector='东区', tidal_berth_sheet_priority=9, cost=(1, 2, 3)), job('waiting', wharf_sector='东区', tidal_berth_sheet_priority=2, cost=(1, 1, 0))]
    tidal_berth_sheet = prepare_tidal_berth_sheet(rows, TidalBerthSheetCapacity(1, (6, 6, 6), 2))
    blocked = tidal_berth_sheet_unmet(rows, tidal_berth_sheet)
    assert len(blocked) == 1
    assert blocked[0]['blocked'] == 'waiting'
    assert blocked[0]['used'] == 'accepted'
    assert blocked[0]['priority_gap'] > 0
    assert work_order_balance(tidal_berth_sheet) == TidalBerthSheetCapacity(1, (6, 6, 6), 2).total


def work_order_balance(tidal_berth_sheet):
    return sum(row.propose_tidal_berth_sheet_line.shift_slots for row in tidal_berth_sheet.tidal_berth_sheet_selected()) + tidal_berth_sheet.remaining
