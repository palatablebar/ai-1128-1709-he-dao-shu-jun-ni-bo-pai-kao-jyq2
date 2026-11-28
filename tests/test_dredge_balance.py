from collections import Counter
from dataclasses import replace

import pytest

from bargebill.dock_sked.service import prepare_tidal_berth_sheet, propose_tidal_berth_sheet_line
from bargebill.dredge_balance.accounting import dock_stay_estimate_observed_risk, balance_tidal_berth_sheet, settle_tidal_berth_sheet
from bargebill.dredge_balance.service import compare, tidal_berth_sheet_replay_batches
from bargebill.settings import DEFAULT_BUDGET, EXPOSURE_LIMIT, HIGH_FIRST, TARGET_MAX


def actual_plan(tidal_berth_sheet_desk, budget):
    tidal_berth_sheet_capacity = tidal_berth_sheet_desk.tidal_berth_sheet_capacity(budget)
    choices = [propose_tidal_berth_sheet_line(barge_manifest, tidal_berth_sheet_desk.forecasts[key], tidal_berth_sheet_desk.manifest_correction_window.manifest_correction_frozen_at) for key, barge_manifest in tidal_berth_sheet_desk.active_barge_manifests.items()]
    return prepare_tidal_berth_sheet(choices, tidal_berth_sheet_capacity), tidal_berth_sheet_capacity


@pytest.mark.parametrize('available', [0, 1, 4, DEFAULT_BUDGET, 55, 150])
def test_conservation_and_channel_balances(tidal_berth_sheet_desk, available):
    sheet, budget = actual_plan(tidal_berth_sheet_desk, available)
    audit = balance_tidal_berth_sheet(sheet, budget)
    counts = Counter(item.status for item in sheet.rows)
    assert audit['counts'] == {key: counts[key] for key in ('scheduled', 'held', 'queued')}
    assert audit['spent'] + audit['unused'] == available
    assert all(x + y + z == n for x, y, z, n in zip(audit['channels_used'], audit['channels_remaining'], audit['reserved'], audit['opening']))


def test_manual_overbooking_cannot_reconcile(tidal_berth_sheet_desk):
    schedule, tidal_berth_sheet_capacity = actual_plan(tidal_berth_sheet_desk, DEFAULT_BUDGET)
    bad = replace(schedule, remaining=schedule.remaining + 1)
    with pytest.raises(ValueError, match='dispatch_capacity_mismatch'):
        balance_tidal_berth_sheet(bad, tidal_berth_sheet_capacity)


def test_channel_debit_mismatch_is_identified(tidal_berth_sheet_desk):
    schedule, cap = actual_plan(tidal_berth_sheet_desk, DEFAULT_BUDGET)
    modified = replace(schedule, tidal_berth_sheet_unused_channels=(schedule.tidal_berth_sheet_unused_channels[0] + 1, *schedule.tidal_berth_sheet_unused_channels[1:]))
    with pytest.raises(ValueError, match='channel_balance_mismatch:0'):
        balance_tidal_berth_sheet(modified, cap)


def test_loss_orientation_matches_business_meaning():
    assert dock_stay_estimate_observed_risk(0) == (0 if HIGH_FIRST else TARGET_MAX)
    assert dock_stay_estimate_observed_risk(TARGET_MAX) == (TARGET_MAX if HIGH_FIRST else 0)


def test_zero_budget_has_no_realized_priority_value(tidal_berth_sheet_desk):
    tidal_berth_sheet_comparison = compare(tidal_berth_sheet_desk.dock_stay_estimate_model, tidal_berth_sheet_desk.tide_clearance_report, tidal_berth_sheet_desk.barge_manifest_population.tide_clearance_holdout, tidal_berth_sheet_desk.tidal_berth_sheet_capacity(0))
    assert tidal_berth_sheet_comparison.dock_stay_estimate_model.value == tidal_berth_sheet_comparison.dock_stay_estimate_baseline.value == 0
    assert tidal_berth_sheet_comparison.dock_stay_estimate_model.missed == tidal_berth_sheet_comparison.dock_stay_estimate_model.exposed
    assert tidal_berth_sheet_comparison.gained == tidal_berth_sheet_comparison.lost == ()


def test_replay_never_compares_different_work_orders(tidal_berth_sheet_desk):
    days = list(tidal_berth_sheet_replay_batches(tidal_berth_sheet_desk.dock_stay_estimate_model, tidal_berth_sheet_desk.tide_clearance_report, tidal_berth_sheet_desk.barge_manifest_population.tide_clearance_holdout, tidal_berth_sheet_desk.tidal_berth_sheet_capacity(4)))
    assert len(days) > 1
    for tidal_berth_sheet_candidate, prior, outcome in days:
        assert {row.propose_tidal_berth_sheet_line.key for row in tidal_berth_sheet_candidate.rows} == {row.propose_tidal_berth_sheet_line.key for row in prior.rows} == set(outcome)
        assert settle_tidal_berth_sheet(tidal_berth_sheet_candidate, outcome).exposed == settle_tidal_berth_sheet(prior, outcome).exposed


def test_unpaired_actual_does_not_silently_become_zero(tidal_berth_sheet_desk):
    sheet, _ = actual_plan(tidal_berth_sheet_desk, DEFAULT_BUDGET)
    with pytest.raises(ValueError, match='outcome_not_matched'):
        settle_tidal_berth_sheet(sheet, {})


def test_held_high_value_is_visible_and_never_counted_as_caught(tidal_berth_sheet_desk):
    sheet, _ = actual_plan(tidal_berth_sheet_desk, 0)
    berthing_receipt_outcomes = {row.propose_tidal_berth_sheet_line.key: (TARGET_MAX if HIGH_FIRST else 0) for row in sheet.rows}
    audit = settle_tidal_berth_sheet(sheet, berthing_receipt_outcomes)
    assert audit.held_exposure > 0
    assert audit.exposed == len(sheet.rows) == audit.missed
    assert audit.value == audit.tidal_berth_sheet_selected == 0


def test_district_spend_reconciles_with_the_total_and_separates_waiting_exposure(tidal_berth_sheet_desk):
    tidal_berth_sheet = tidal_berth_sheet_desk.tidal_berth_sheet(4)
    totals = tidal_berth_sheet['districts']
    assert sum(value['spent'] for value in totals.values()) == tidal_berth_sheet['audit']['spent']
    assert sum(value['held'] for value in totals.values()) == tidal_berth_sheet['audit']['counts']['held']
    assert sum(value['queued'] for value in totals.values()) == tidal_berth_sheet['audit']['counts']['queued']
    assert any(value['unserved_priority'] > 0 for value in totals.values())
    for channel, tidal_berth_sheet_consumed in enumerate(tidal_berth_sheet['audit']['channels_used']):
        assert sum(value['channel_use'][channel] for value in totals.values()) == tidal_berth_sheet_consumed


def test_budget_curve_is_monotonic_in_capacity_and_uses_same_order_population(tidal_berth_sheet_desk):
    from bargebill.dredge_balance.service import tidal_berth_sheet_budget_curve
    curve = tidal_berth_sheet_budget_curve(tidal_berth_sheet_desk.dock_stay_estimate_model, tidal_berth_sheet_desk.tide_clearance_report, tidal_berth_sheet_desk.barge_manifest_population.tide_clearance_holdout, 25, 5)
    assert [row['budget'] for row in curve] == [0, 5, 10, 15, 20, 25]
    assert all(row['selected'] >= row['exposed'] - row['missed'] >= 0 for row in curve)
    with pytest.raises(ValueError, match='invalid_curve_range'):
        tidal_berth_sheet_budget_curve(tidal_berth_sheet_desk.dock_stay_estimate_model, tidal_berth_sheet_desk.tide_clearance_report, tidal_berth_sheet_desk.barge_manifest_population.tide_clearance_holdout, 0, 5)


def test_channel_accounting_has_three_independent_ledgers(tidal_berth_sheet_desk):
    from bargebill.dredge_balance.audit import tidal_berth_sheet_channel_summary
    tidal_berth_sheet = tidal_berth_sheet_desk.tidal_berth_sheet()
    tide_clearance_report = tidal_berth_sheet_desk.tidal_berth_sheet_channel_audit()
    total = tidal_berth_sheet_desk.tidal_berth_sheet_capacity(tidal_berth_sheet['budget'])
    assert {item['channel'] for item in tide_clearance_report['channels']} == {'primary','secondary','transport'}
    assert all(item['used'] + item['remaining'] + item['reserved'] == item['opening'] for item in tide_clearance_report['channels'])
    assert [item['opening'] for item in tide_clearance_report['channels']] == list(total.tidal_berth_sheet_channels)


def test_exposure_per_group_does_not_mix_observed_groups(tidal_berth_sheet_desk):
    from bargebill.dredge_balance.audit import dock_stay_estimate_exposure_by_group
    from bargebill.dock_sked.service import prepare_tidal_berth_sheet, propose_tidal_berth_sheet_line
    choices = [propose_tidal_berth_sheet_line(row, tidal_berth_sheet_desk.forecasts[key], tidal_berth_sheet_desk.manifest_correction_window.manifest_correction_frozen_at) for key,row in list(tidal_berth_sheet_desk.active_barge_manifests.items())[:18]]
    sheet = prepare_tidal_berth_sheet(choices, tidal_berth_sheet_desk.tidal_berth_sheet_capacity(12))
    berthing_receipt_outcomes = {row.propose_tidal_berth_sheet_line.key: 1.0 for row in sheet.rows}
    tide_clearance_report = dock_stay_estimate_exposure_by_group(sheet.rows, berthing_receipt_outcomes)
    assert sum(item['orders'] for item in tide_clearance_report.values()) == 18
    assert all(item['accepted'] <= item['orders'] for item in tide_clearance_report.values())
    assert all(-1e-6 <= item['share'] <= 1 for item in tide_clearance_report.values())
    assert sum(item['accepted'] for item in tide_clearance_report.values()) == len(sheet.tidal_berth_sheet_selected())


def test_negative_wait_window_or_release_before_availability_is_refused():
    from bargebill.dredge_balance.audit import decision_lag, order_key
    from datetime import datetime, timezone
    with pytest.raises(ValueError, match='negative_dispatch_window'):
        order_key(1, -1, 'bad')
    with pytest.raises(ValueError, match='release_before_availability'):
        decision_lag(datetime(2026,10,1,tzinfo=timezone.utc), datetime(2026,9,30,tzinfo=timezone.utc))
    assert order_key(2, 4, 'b') < order_key(1, 1, 'a')
