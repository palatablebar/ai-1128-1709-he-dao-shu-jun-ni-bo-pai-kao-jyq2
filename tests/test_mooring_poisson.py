from dataclasses import replace
from math import isfinite

import pytest

from bargebill.mooring_poisson.service import fit, estimate_barge_manifest, estimate_barge_manifest_batch
from bargebill.settings import CLASSIFIER, SIGNALS, TARGET_MAX


def test_trap_54_batch_order_does_not_change_a_forecast(tidal_berth_sheet_desk):
    # TRAP-54
    live = list(tidal_berth_sheet_desk.active_barge_manifests.values())
    forward = estimate_barge_manifest_batch(tidal_berth_sheet_desk.dock_stay_estimate_model, live)
    reverse = {p.key: p.value for p in estimate_barge_manifest_batch(tidal_berth_sheet_desk.dock_stay_estimate_model, reversed(live))}
    for barge_manifest, result in zip(live, forward, strict=True):
        direct = estimate_barge_manifest(tidal_berth_sheet_desk.dock_stay_estimate_model, barge_manifest)
        assert result.key == barge_manifest.key
        assert result.value == pytest.approx(reverse[barge_manifest.key])
        assert result.value == pytest.approx(direct.value)


def test_effects_are_one_measurement_at_a_time(tidal_berth_sheet_desk, visible):
    result = estimate_barge_manifest(tidal_berth_sheet_desk.dock_stay_estimate_model, visible, attribution=True)
    assert set(label for label, _ in result.effects) == {row[1] for row in SIGNALS}
    magnitudes = [abs(delta) for _, delta in result.effects]
    assert magnitudes == sorted(magnitudes, reverse=True)
    assert all(isfinite(delta) for delta in magnitudes)


def test_model_outcomes_in_declared_units(tidal_berth_sheet_desk):
    outputs = estimate_barge_manifest_batch(tidal_berth_sheet_desk.dock_stay_estimate_model, tidal_berth_sheet_desk.active_barge_manifests.values())
    assert all(0 <= item.value <= TARGET_MAX for item in outputs)
    assert len({round(item.value, 5) for item in outputs}) >= 3
    assert all(0 <= item.dock_stay_estimate_baseline <= TARGET_MAX for item in outputs)


def test_empty_inputs_do_not_pass_to_estimator(tidal_berth_sheet_desk):
    assert estimate_barge_manifest_batch(tidal_berth_sheet_desk.dock_stay_estimate_model, []) == ()
    with pytest.raises(ValueError, match='insufficient_fit_history'):
        fit(tidal_berth_sheet_desk.barge_manifest_population.dock_stay_estimate_training[:2])


def test_trap_31_nonfinite_training_target_is_rejected(tidal_berth_sheet_desk):
    # TRAP-31
    barge_manifest_history = list(tidal_berth_sheet_desk.barge_manifest_population.dock_stay_estimate_training[:80])
    sample = barge_manifest_history[0]
    barge_manifest_history[0] = replace(sample, berthing_receipt=replace(sample.berthing_receipt, value=float('nan')))
    with pytest.raises(ValueError, match='outcome_outside_target'):
        fit(barge_manifest_history)


def test_unknown_cohort_falls_back_to_pooled_value(tidal_berth_sheet_desk, visible):
    watch = replace(visible, hull_class='未纳入校验类别')
    result = estimate_barge_manifest(tidal_berth_sheet_desk.dock_stay_estimate_model, watch)
    assert result.dock_stay_estimate_baseline == tidal_berth_sheet_desk.dock_stay_estimate_model.pooled
    assert not result.feature_evidence.dock_stay_estimate_known_group


def test_trap_51_retraining_same_frozen_window_is_reproducible(tidal_berth_sheet_desk, visible):
    # TRAP-51
    second = fit(tidal_berth_sheet_desk.barge_manifest_population.dock_stay_estimate_training)
    first_scored = estimate_barge_manifest(tidal_berth_sheet_desk.dock_stay_estimate_model, visible, attribution=True)
    second_scored = estimate_barge_manifest(second, visible, attribution=True)
    assert first_scored.value == pytest.approx(second_scored.value)
    assert second.dock_stay_estimate_training_size == tidal_berth_sheet_desk.dock_stay_estimate_model.dock_stay_estimate_training_size
    assert second.barge_manifest_reference.barge_manifest_scales == tidal_berth_sheet_desk.dock_stay_estimate_model.barge_manifest_reference.barge_manifest_scales


def test_probe_keeps_units_and_respects_contract(tidal_berth_sheet_desk, tidal_berth_sheet_eligible):
    from bargebill.mooring_poisson.service import dock_stay_estimate_sensitivity
    result = dock_stay_estimate_sensitivity(tidal_berth_sheet_desk.dock_stay_estimate_model, tidal_berth_sheet_eligible)
    assert result['base'] == estimate_barge_manifest(tidal_berth_sheet_desk.dock_stay_estimate_model, tidal_berth_sheet_eligible).value
    assert result['key'] == tidal_berth_sheet_eligible.key
    for series, (_, name, low, high), measured in zip(result['signals'], SIGNALS, tidal_berth_sheet_eligible.values, strict=True):
        assert series['signal'] == name
        if measured is None:
            assert not series['samples']
            assert series['swing'] is None
            continue
        assert len(series['samples']) == 4
        for sample in series['samples']:
            assert low <= sample['value'] <= high
            assert 0 <= sample['forecast'] <= TARGET_MAX
            assert sample['shift'] == pytest.approx(sample['forecast'] - result['base'], abs=1e-5)


@pytest.mark.parametrize('fraction', [-1, 0, .51, float('nan')])
def test_probe_rejects_out_of_contract_perturbation(tidal_berth_sheet_desk, tidal_berth_sheet_eligible, fraction):
    from bargebill.mooring_poisson.service import dock_stay_estimate_sensitivity
    with pytest.raises(ValueError, match='invalid_perturbation_fraction'):
        dock_stay_estimate_sensitivity(tidal_berth_sheet_desk.dock_stay_estimate_model, tidal_berth_sheet_eligible, (fraction,))


def test_worst_case_list_never_claims_cases_where_baseline_was_better(tidal_berth_sheet_desk):
    from bargebill.mooring_poisson.service import worst_cases
    results = worst_cases(tidal_berth_sheet_desk.dock_stay_estimate_model, tidal_berth_sheet_desk.barge_manifest_population.tide_clearance_holdout)
    assert len(results) <= 6
    assert all(row['miss'] > 0 for row in results)
    assert [row['miss'] for row in results] == sorted((row['miss'] for row in results), reverse=True)
    assert all(row['miss'] == round(abs(row['residual']), 3) for row in results)
    with pytest.raises(ValueError, match='invalid_failure_limit'):
        worst_cases(tidal_berth_sheet_desk.dock_stay_estimate_model, tidal_berth_sheet_desk.barge_manifest_population.tide_clearance_holdout, 0)


def test_no_fabricated_spot_group_is_accepted(tidal_berth_sheet_desk):
    from bargebill.mooring_poisson.service import spot_effect
    from bargebill.mooring_poisson.spotcheck import group_effect
    with pytest.raises(ValueError, match='unknown_spot_group'):
        group_effect(tidal_berth_sheet_desk.dock_stay_estimate_model, tidal_berth_sheet_desk.active_barge_manifests.values(), '不存在的分类')
    tide_clearance_report = spot_effect(tidal_berth_sheet_desk.dock_stay_estimate_model, tidal_berth_sheet_desk.active_barge_manifests.values(), next(iter(tidal_berth_sheet_desk.active_barge_manifests.values())).hull_class)
    assert all(isinstance(item['mean_shift'], float) for item in tide_clearance_report['groups'])
