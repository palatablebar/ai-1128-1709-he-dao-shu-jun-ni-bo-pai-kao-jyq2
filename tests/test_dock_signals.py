from dataclasses import replace

import pytest

from bargebill.dock_signals.scaling import barge_manifest_percentile, barge_manifest_scale_for
from bargebill.dock_signals.service import describe_dock_stay_estimate_inputs, encode_barge_manifest, fit_barge_manifest_reference
from bargebill.settings import COHORTS, SIGNALS


def test_trap_32_constant_signal_keeps_nonzero_scale():
    # TRAP-32
    name, _, minimum, maximum = SIGNALS[1]
    estimate_barge_manifest = barge_manifest_scale_for([minimum] * 10, SIGNALS[1])
    assert estimate_barge_manifest.span > 0
    assert estimate_barge_manifest.position(minimum) == 0
    assert estimate_barge_manifest.position(maximum) > 0
    assert estimate_barge_manifest.lower == minimum == estimate_barge_manifest.upper


def test_trap_37_missing_flag_has_its_own_feature(tidal_berth_sheet_desk, visible):
    # TRAP-37
    ref = tidal_berth_sheet_desk.dock_stay_estimate_model.barge_manifest_reference
    blank = replace(visible, values=(None, *visible.values[1:]))
    refilled = replace(visible, values=(ref.barge_manifest_scales[0].center, *visible.values[1:]))
    a, b = encode_barge_manifest(ref, blank), encode_barge_manifest(ref, refilled)
    assert a.vector[0] == b.vector[0] == 0
    assert a.vector[3] == 1 and b.vector[3] == 0
    assert SIGNALS[0][0] in a.missing
    assert SIGNALS[0][0] not in b.missing


def test_unknown_group_has_all_zero_one_hot(tidal_berth_sheet_desk, visible):
    ref = tidal_berth_sheet_desk.dock_stay_estimate_model.barge_manifest_reference
    row = replace(visible, hull_class='新工业区')
    barge_manifest_vector = encode_barge_manifest(ref, row)
    assert not barge_manifest_vector.dock_stay_estimate_known_group
    assert barge_manifest_vector.dock_stay_estimate_group_support == 0
    assert sum(barge_manifest_vector.vector[-len(COHORTS):]) == 0
    assert len(barge_manifest_vector.vector) == len(ref.names)


def test_fit_requires_training_data_only_and_minimum_size(tidal_berth_sheet_desk):
    with pytest.raises(ValueError, match='too_few_training_tickets'):
        fit_barge_manifest_reference([tidal_berth_sheet_desk.barge_manifest_population.dock_stay_estimate_training[0].barge_manifest])
    for field in describe_dock_stay_estimate_inputs(tidal_berth_sheet_desk.dock_stay_estimate_model.barge_manifest_reference)['training_bounds'].values():
        assert field['nonmissing'] <= len(tidal_berth_sheet_desk.barge_manifest_population.dock_stay_estimate_training)
        assert field['p05'] <= field['center'] <= field['p95']


def test_scale_detects_all_missing_training_column():
    field = SIGNALS[2]
    with pytest.raises(ValueError, match=f'training_signal_empty:{field[0]}'):
        barge_manifest_scale_for([None, None, None], field)


@pytest.mark.parametrize(('cut', 'expected'), [(0, 2), (.25, 5), (.5, 8), (.75, 10), (1, 12)])
def test_percentile_linear_interpolation(cut, expected):
    assert barge_manifest_percentile([8, 12, 2], cut) == expected


def test_counterfactual_preserves_other_feature_coordinates(tidal_berth_sheet_desk, visible):
    barge_manifest_reference = tidal_berth_sheet_desk.dock_stay_estimate_model.barge_manifest_reference
    original = encode_barge_manifest(barge_manifest_reference, visible)
    changed = encode_barge_manifest(barge_manifest_reference, visible, (0, barge_manifest_reference.barge_manifest_scales[0].center))
    assert changed.vector[0] == 0.0
    assert changed.vector[1:3] == original.vector[1:3]
    assert changed.vector[-3:] == original.vector[-3:]


def test_outside_reference_is_recorded_before_clipping(tidal_berth_sheet_desk, visible):
    barge_manifest_reference = tidal_berth_sheet_desk.dock_stay_estimate_model.barge_manifest_reference
    row = replace(visible, values=(1e9, visible.values[1], visible.values[2]))
    result = encode_barge_manifest(barge_manifest_reference, row)
    assert result.vector[0] == 5
    assert SIGNALS[0][0] in result.dock_stay_estimate_out_of_reference


def test_population_counts_reconcile_to_training_and_live(tidal_berth_sheet_desk):
    tide_clearance_report = tidal_berth_sheet_desk.tide_clearance_signal_summary()
    populations = tide_clearance_report['population']
    assert {row['signal'] for row in populations} == {field[0] for field in SIGNALS}
    for row in populations:
        assert sum(row['reference']) == len(tidal_berth_sheet_desk.barge_manifest_population.dock_stay_estimate_training)
        assert sum(row['current']) == len(tidal_berth_sheet_desk.active_barge_manifests)
        assert row['missing_now'] == row['current'][-1]
        assert row['psi'] >= 0
        assert row['missing_then'] == row['reference'][-1]
    groups = tide_clearance_report['cohorts']
    assert sum(row['tickets'] for row in groups.values()) == len(tidal_berth_sheet_desk.active_barge_manifests)
    assert any(row['manual'] for row in groups.values())


def test_population_index_uses_one_frozen_bin_definition():
    from bargebill.dock_signals.drift import barge_manifest_cutpoints, barge_manifest_histogram, barge_manifest_population_distance
    dock_stay_estimate_training = [0, 0, 1, 2, None, 1, 3]
    bins = barge_manifest_cutpoints(dock_stay_estimate_training)
    clean = barge_manifest_histogram(bins, dock_stay_estimate_training)
    drifted = barge_manifest_histogram(bins, [None] * len(dock_stay_estimate_training))
    assert len(clean) == len(drifted)
    assert clean[-1] == 1
    assert drifted[-1] == len(dock_stay_estimate_training)
    assert barge_manifest_population_distance(clean, clean) == 0
    assert barge_manifest_population_distance(clean, drifted) > .25
    assert barge_manifest_population_distance(clean, [0] * len(clean)) is None
    with pytest.raises(ValueError, match='incompatible'):
        barge_manifest_population_distance(clean, [1])


def test_group_dispersion_uses_shrinkage_and_names_supported_groups(tidal_berth_sheet_desk):
    tide_clearance_report = tidal_berth_sheet_desk.tide_clearance_signal_summary()
    spread = tide_clearance_report['cohorts']
    dispersion = __import__(f'bargebill.dock_signals.service', fromlist=['dispersion_report']).dispersion_report(tidal_berth_sheet_desk.barge_manifest_population)
    assert dispersion['support'] == len(tidal_berth_sheet_desk.barge_manifest_population.dock_stay_estimate_training)
    assert set(dispersion['groups']) == set(tidal_berth_sheet_desk.dock_stay_estimate_model.barge_manifest_reference.support)
    assert all(0 <= value['value'] < 4 for value in dispersion['groups'].values())
    assert all(value['supported'] for value in dispersion['groups'].values())
    assert dispersion['total_groups'] == len({pair.barge_manifest.hull_class for pair in tidal_berth_sheet_desk.barge_manifest_population.dock_stay_estimate_training})


def test_dispersion_refuses_single_row_or_negative_support(tidal_berth_sheet_desk):
    from bargebill.dock_signals.dispersion import target_spread
    with pytest.raises(ValueError, match='invalid_spread_support'):
        target_spread(tidal_berth_sheet_desk.barge_manifest_population.dock_stay_estimate_training, 0)
    with pytest.raises(ValueError, match='insufficient_target_rows'):
        target_spread(tidal_berth_sheet_desk.barge_manifest_population.dock_stay_estimate_training[:1])


def test_group_effect_reports_counts_and_requires_live_rows(tidal_berth_sheet_desk):
    from bargebill.mooring_poisson.service import spot_effect
    chosen = next(iter(tidal_berth_sheet_desk.active_barge_manifests.values())).hull_class
    tide_clearance_report = spot_effect(tidal_berth_sheet_desk.dock_stay_estimate_model, tidal_berth_sheet_desk.active_barge_manifests.values(), chosen)
    assert tide_clearance_report['chosen'] == chosen
    assert sum(item['rows'] for item in tide_clearance_report['groups']) == len(tidal_berth_sheet_desk.active_barge_manifests)
    assert all(item['rows'] > 0 for item in tide_clearance_report['groups'])
    with pytest.raises(ValueError, match='too_few_spot_rows'):
        spot_effect(tidal_berth_sheet_desk.dock_stay_estimate_model, list(tidal_berth_sheet_desk.active_barge_manifests.values())[:2], chosen)
