from dataclasses import replace

import pytest

from bargebill.mooring_poisson.service import estimate_barge_manifest
from bargebill.tide_replay.service import replay_tidal_berth_sheet, review_dock_stay_estimate
from bargebill.tide_replay.validation import dock_stay_estimate_calibration_bins, dock_stay_estimate_error_band, loss
from bargebill.settings import CLASSIFIER, QUANTILE, TARGET_MAX


def test_trap_44_empty_reliability_bins_have_no_fake_zero(tidal_berth_sheet_desk):
    # TRAP-44
    calibration = dock_stay_estimate_calibration_bins([])
    assert len(calibration) == 5
    assert all(item['size'] == 0 for item in calibration)
    assert all(item['predicted'] is None and item['observed'] is None for item in calibration)
    assert sum(item['size'] for item in tidal_berth_sheet_desk.tide_clearance_report.reliability) == len(tidal_berth_sheet_desk.barge_manifest_population.tide_clearance_holdout)


def test_sample_too_small_for_release_quality(tidal_berth_sheet_desk, visible):
    tiny = replay_tidal_berth_sheet(tidal_berth_sheet_desk.dock_stay_estimate_model, tidal_berth_sheet_desk.barge_manifest_population.tide_clearance_holdout[:2])
    assert not tiny.usable
    assert tiny.reason == 'holdout_too_small'
    assert tiny.overall.count == 2
    tide_clearance = review_dock_stay_estimate(visible, estimate_barge_manifest(tidal_berth_sheet_desk.dock_stay_estimate_model, visible), tiny)
    assert tide_clearance.fallback
    assert 0 <= tide_clearance.lower <= tide_clearance.chosen <= tide_clearance.upper <= TARGET_MAX


def test_trap_43_unknown_cohort_cannot_be_automatically_dispatched(tidal_berth_sheet_desk, visible):
    # TRAP-43
    unknown = replace(visible, hull_class='迁入待验')
    dock_stay_estimate = estimate_barge_manifest(tidal_berth_sheet_desk.dock_stay_estimate_model, unknown)
    result = review_dock_stay_estimate(unknown, dock_stay_estimate, tidal_berth_sheet_desk.tide_clearance_report)
    assert result.requires_review
    assert result.fallback == 'unknown_or_sparse_cohort'
    assert result.chosen == dock_stay_estimate.dock_stay_estimate_baseline


def test_two_missing_signals_route_to_manual_review(tidal_berth_sheet_desk, tidal_berth_sheet_eligible):
    barge_manifest = replace(tidal_berth_sheet_eligible, values=(None, None, tidal_berth_sheet_eligible.values[-1]))
    dock_stay_estimate = estimate_barge_manifest(tidal_berth_sheet_desk.dock_stay_estimate_model, barge_manifest)
    evidence = review_dock_stay_estimate(barge_manifest, dock_stay_estimate, tidal_berth_sheet_desk.tide_clearance_report)
    assert evidence.fallback == 'insufficient_readings'
    assert evidence.requires_review is True


def test_report_compares_against_the_same_holdout(tidal_berth_sheet_desk):
    backtest = tidal_berth_sheet_desk.tide_clearance_report
    assert sum(group.count for group in backtest.groups.values()) == backtest.overall.count
    assert backtest.overall.dock_stay_estimate_error >= 0
    assert backtest.overall.dock_stay_estimate_baseline_error > 0
    assert backtest.usable
    assert backtest.overall.dock_stay_estimate_error < backtest.overall.dock_stay_estimate_baseline_error


def test_non_symmetric_quantile_loss_or_symmetric_baseline():
    under, over = loss(1.0, .5), loss(.5, 1.0)
    if QUANTILE is None:
        assert under == over == (.25 if CLASSIFIER else .5)
    else:
        assert under == pytest.approx(.425)
        assert over == pytest.approx(.075)


def test_uncertainty_band_uses_order_statistic():
    assert dock_stay_estimate_error_band([]) is None
    assert dock_stay_estimate_error_band([7, 1, 4, 2], .5) == 4
    assert dock_stay_estimate_error_band([.2], .9) == .2


def test_extreme_probabilities_land_in_last_bin(tidal_berth_sheet_desk, visible):
    predicted = replace(estimate_barge_manifest(tidal_berth_sheet_desk.dock_stay_estimate_model, visible), value=TARGET_MAX)
    bins = dock_stay_estimate_calibration_bins([(TARGET_MAX, predicted)])
    assert bins[-1]['size'] == 1
    assert bins[-1]['observed'] == TARGET_MAX
    assert bins[-1]['predicted'] == TARGET_MAX


def test_replace_gate_names_each_blocker_instead_of_boole(tidal_berth_sheet_desk):
    from bargebill.tide_replay.service import mooring_register_eligibility
    assert not mooring_register_eligibility(tidal_berth_sheet_desk.tide_clearance_report)['blocked']
    weak = replace(tidal_berth_sheet_desk.tide_clearance_report, overall=replace(tidal_berth_sheet_desk.tide_clearance_report.overall, dock_stay_estimate_error=tidal_berth_sheet_desk.tide_clearance_report.overall.dock_stay_estimate_baseline_error + 1))
    gate = mooring_register_eligibility(weak)
    assert gate['blocked'] and 'model_worse_than_historical_baseline' in gate['reasons']
    assert gate['count'] == weak.overall.count
    assert gate['model_loss'] == weak.overall.dock_stay_estimate_error
    assert gate['baseline_loss'] == weak.overall.dock_stay_estimate_baseline_error
