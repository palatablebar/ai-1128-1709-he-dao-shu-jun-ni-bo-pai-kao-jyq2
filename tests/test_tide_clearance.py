from dataclasses import replace
from datetime import timedelta

import pytest

from bargebill.barge_manifests.contracts import BerthingReceipt
from bargebill.barge_manifests.service import load_barge_manifest_packet
from bargebill.tide_clearance.contracts import ManifestCorrectionWindow
from bargebill.tide_clearance.service import reconstruct_barge_manifest_history
from bargebill.workflow import ROOT


def test_trap_41_future_revision_is_not_visible(tidal_berth_sheet_desk, visible):
    # TRAP-41
    later = replace(visible, manifest_revision=visible.manifest_revision + 1, port_received=tidal_berth_sheet_desk.manifest_correction_window.manifest_correction_frozen_at + timedelta(seconds=1))
    result = reconstruct_barge_manifest_history([visible, later], [], tidal_berth_sheet_desk.manifest_correction_window)
    assert result.active_barge_manifests == (visible,)
    now = replace(later, port_received=tidal_berth_sheet_desk.manifest_correction_window.manifest_correction_frozen_at)
    result = reconstruct_barge_manifest_history([visible, now], [], tidal_berth_sheet_desk.manifest_correction_window)
    assert result.active_barge_manifests == (now,)


def test_trap_42_training_label_at_cutoff_is_mature(tidal_berth_sheet_desk):
    # TRAP-42
    sample = tidal_berth_sheet_desk.barge_manifest_population.dock_stay_estimate_training[2]
    edge = replace(sample.berthing_receipt, port_received=tidal_berth_sheet_desk.manifest_correction_window.dock_stay_estimate_fit_end)
    future = replace(edge, port_received=edge.port_received + timedelta(microseconds=1))
    visible = reconstruct_barge_manifest_history([sample.barge_manifest], [edge], tidal_berth_sheet_desk.manifest_correction_window)
    excluded = reconstruct_barge_manifest_history([sample.barge_manifest], [future], tidal_berth_sheet_desk.manifest_correction_window)
    assert visible.dock_stay_estimate_training[0].berthing_receipt == edge
    assert not excluded.dock_stay_estimate_training
    assert excluded.excluded == {'late_receipt': 1}


def test_training_and_holdout_partition_disjoint(tidal_berth_sheet_desk):
    hull_class = tidal_berth_sheet_desk.barge_manifest_population
    assert not {p.barge_manifest.key for p in hull_class.dock_stay_estimate_training} & {p.barge_manifest.key for p in hull_class.tide_clearance_holdout}
    assert max(p.barge_manifest.declared_at for p in hull_class.dock_stay_estimate_training) < tidal_berth_sheet_desk.manifest_correction_window.dock_stay_estimate_fit_end
    assert min(p.barge_manifest.declared_at for p in hull_class.tide_clearance_holdout) >= tidal_berth_sheet_desk.manifest_correction_window.tide_clearance_holdout_start
    for pair in hull_class.dock_stay_estimate_training:
        assert pair.berthing_receipt.port_received <= tidal_berth_sheet_desk.manifest_correction_window.dock_stay_estimate_fit_end
        assert pair.berthing_receipt.berthing_receipt_confirmed_at > pair.barge_manifest.declared_at


def test_trap_23_embargo_membership_is_half_open(tidal_berth_sheet_desk, visible):
    # TRAP-23
    embargo = tidal_berth_sheet_desk.manifest_correction_window.dock_stay_estimate_fit_end
    historical = replace(visible, harbour_shift='history', declared_at=embargo, port_received=embargo)
    result = reconstruct_barge_manifest_history([historical], [], tidal_berth_sheet_desk.manifest_correction_window)
    assert result.excluded == {'embargo': 1}
    next_phase = replace(historical, declared_at=tidal_berth_sheet_desk.manifest_correction_window.tide_clearance_holdout_start,
                         port_received=tidal_berth_sheet_desk.manifest_correction_window.tide_clearance_holdout_start)
    assert reconstruct_barge_manifest_history([next_phase], [], tidal_berth_sheet_desk.manifest_correction_window).excluded == {'no_receipt': 1}


def test_conflicting_outcomes_not_picked_by_input_order(tidal_berth_sheet_desk):
    pair = tidal_berth_sheet_desk.barge_manifest_population.dock_stay_estimate_training[4]
    a, b = pair.berthing_receipt, replace(pair.berthing_receipt, value=pair.berthing_receipt.value + 1)
    x = reconstruct_barge_manifest_history([pair.barge_manifest], [a, b], tidal_berth_sheet_desk.manifest_correction_window)
    y = reconstruct_barge_manifest_history([pair.barge_manifest], [b, a], tidal_berth_sheet_desk.manifest_correction_window)
    assert not x.dock_stay_estimate_training and not y.dock_stay_estimate_training
    assert x.excluded == y.excluded == {'conflicting_receipts': 1}


def test_no_cross_phase_revision_can_promote_a_work_order(tidal_berth_sheet_desk, visible):
    wrong_phase = replace(visible, manifest_revision=2, harbour_shift='history')
    result = reconstruct_barge_manifest_history([visible, wrong_phase], [], tidal_berth_sheet_desk.manifest_correction_window)
    assert not result.active_barge_manifests
    assert result.excluded == {'mixed_phase_revision': 1}


def test_point_in_time_evidence_does_not_read_the_reinspection(tidal_berth_sheet_desk):
    barge_manifest_intake, berthing_receipts, _ = load_barge_manifest_packet(ROOT / 'sample_data')
    pair = next(row for row in tidal_berth_sheet_desk.barge_manifest_population.dock_stay_estimate_training if any(r.key == row.barge_manifest.key and r.manifest_revision == 2 for r in barge_manifest_intake.records))
    active_barge_manifests = tidal_berth_sheet_desk.detail(pair.barge_manifest.key)['evidence']
    assert active_barge_manifests['revision'] == 1
    assert active_barge_manifests['known_target'] == pair.berthing_receipt.value
    assert active_barge_manifests['role'] == 'training'


def test_naive_or_inverted_window_refused(tidal_berth_sheet_desk):
    manifest_correction_window = tidal_berth_sheet_desk.manifest_correction_window
    with pytest.raises(ValueError, match='window_order'):
        ManifestCorrectionWindow(manifest_correction_window.tide_clearance_holdout_end, manifest_correction_window.tide_clearance_holdout_start, manifest_correction_window.manifest_correction_frozen_at, 5)
    with pytest.raises(ValueError, match='window_timezone_required'):
        replace(manifest_correction_window, manifest_correction_frozen_at=manifest_correction_window.manifest_correction_frozen_at.replace(tzinfo=None))


def test_area_history_excludes_future_and_unlabelled_orders(tidal_berth_sheet_desk):
    from bargebill.tide_clearance.service import barge_manifest_dispatch_history
    wharf_sector = next(iter(sorted({row.wharf_sector for row in tidal_berth_sheet_desk.active_barge_manifests.values()})))
    before = barge_manifest_dispatch_history(tidal_berth_sheet_desk.barge_manifest_population, tidal_berth_sheet_desk.barge_manifest_intake.records, wharf_sector)
    assert before['area'] == wharf_sector
    assert before['rows']
    for row in before['rows']:
        assert row['observed_at'] < tidal_berth_sheet_desk.manifest_correction_window.manifest_correction_frozen_at.isoformat()
        assert row['status'] in {'matured', 'waiting_evidence'}
    with pytest.raises(ValueError, match='invalid_history_limit'):
        barge_manifest_dispatch_history(tidal_berth_sheet_desk.barge_manifest_population, tidal_berth_sheet_desk.barge_manifest_intake.records, wharf_sector, 0)


def test_revision_diff_does_not_invent_an_unseen_revision(tidal_berth_sheet_desk):
    from bargebill.tide_clearance.service import compare_manifest_corrections
    second = next(row for row in tidal_berth_sheet_desk.barge_manifest_intake.records if row.manifest_revision>1)
    first = next(row for row in tidal_berth_sheet_desk.barge_manifest_intake.records if row.key==second.key and row.manifest_revision==1)
    result = compare_manifest_corrections(first, second)
    assert result['key'] == first.key
    assert result['to'] > result['from']
    assert any(item['field']=='impact' for item in result['changes'])
    assert result['received_gap_hours'] == pytest.approx((second.port_received-first.port_received).total_seconds()/3600)
    with pytest.raises(ValueError, match='revision_not_forward'):
        compare_manifest_corrections(second, first)
    with pytest.raises(ValueError, match='different_work_orders'):
        other = next(row for row in tidal_berth_sheet_desk.barge_manifest_intake.records if row.key!=first.key and row.manifest_revision==1)
        compare_manifest_corrections(first, replace(other, manifest_revision=2))
