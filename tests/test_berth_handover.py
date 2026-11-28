from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from bargebill.berth_handover.contracts import ShiftProgress, resolve_progress
from bargebill.berth_handover.estimate import cohort_actual_half_hours, estimate_remaining_stay
from bargebill.berth_handover.service import build_handover_lines, last_feasible_shift, occupancy_span
from bargebill.berth_handover.storage import ProgressBook


def progress(key, *, revision=1, berth='B1', original=3, unloaded=None, remaining=None, state='working',
             observed='2026-10-15T11:00:00+00:00', received=None, operator='值班员'):
    return ShiftProgress(key=key, manifest_revision=revision, berth=berth, original_slots=original, unloaded_m3=unloaded,
                         remaining_slots=remaining, state=state, observed_at=datetime.fromisoformat(observed),
                         received_at=datetime.fromisoformat(received or observed), operator=operator)


def test_started_vessel_keeps_original_berth_and_is_counted_first(tidal_berth_sheet_desk):
    sheet = tidal_berth_sheet_desk.handover_sheet()
    started = [row for row in sheet['rows'] if row['status'] in ('continuing', 'completed')]
    assert started
    for row in started:
        assert row['assigned_shift'] == 0 or row['status'] == 'completed'
        assert row['started']
        assert row['assigned_shift'] is None or row['berth'] == row['original_berth']
        first = next(shift for shift in sheet['shifts'] if shift['index'] == 0)
        if row['status'] == 'continuing':
            assert row['key'] in first['continuing']


def test_remaining_stay_blends_model_and_cohort_actual_and_uses_progress(tidal_berth_sheet_desk):
    key = '1709-0608'
    manifest = tidal_berth_sheet_desk.active_barge_manifests[key]
    medians, support = cohort_actual_half_hours(tidal_berth_sheet_desk.barge_manifest_population)
    base = estimate_remaining_stay(manifest, 16.0, medians[manifest.hull_class], support[manifest.hull_class], None)
    snapshot = resolve_progress([progress(key, original=manifest.shift_slots, unloaded=200.0, remaining=2)], datetime(2026, 10, 15, 12, tzinfo=timezone.utc))[key]
    started = estimate_remaining_stay(manifest, 16.0, medians[manifest.hull_class], support[manifest.hull_class], snapshot)
    assert base.total_half_hours == started.total_half_hours
    assert base.uses_progress is False and started.uses_progress is True
    assert started.remaining_half_hours < base.remaining_half_hours
    assert 'unloaded_volume' in started.basis
    assert started.remaining_slots == 2


def test_missing_progress_on_started_vessel_locks_original_quota(tidal_berth_sheet_desk):
    manifest = tidal_berth_sheet_desk.active_barge_manifests['1709-0616']
    medians, support = cohort_actual_half_hours(tidal_berth_sheet_desk.barge_manifest_population)
    blank = resolve_progress([progress('1709-0616', original=manifest.shift_slots)], datetime(2026, 10, 15, 12, tzinfo=timezone.utc))['1709-0616']
    stay = estimate_remaining_stay(manifest, 16.0, medians[manifest.hull_class], support[manifest.hull_class], blank)
    assert stay.progress_missing
    assert stay.remaining_slots == manifest.shift_slots
    assert stay.remaining_fraction == 1.0


def test_no_quota_is_released_for_started_vessel_short_of_progress(tidal_berth_sheet_desk):
    sheet = tidal_berth_sheet_desk.handover_sheet()
    locked = [row for row in sheet['rows'] if row['early_release_blocked']]
    assert locked
    for row in locked:
        assert row['reason'] == 'berth_retained_progress_missing'
        assert row['reduction'] == 0
        assert row['demand'] == tidal_berth_sheet_desk.active_barge_manifests[row['key']].shift_slots


def test_completed_vessel_releases_quota_and_is_not_counted_as_working(tidal_berth_sheet_desk):
    sheet = tidal_berth_sheet_desk.handover_sheet()
    done = [row for row in sheet['rows'] if row['status'] == 'completed']
    assert done
    for row in done:
        assert row['demand'] == 0
        assert row['reduction'] == tidal_berth_sheet_desk.active_barge_manifests[row['key']].shift_slots
        for shift in sheet['shifts']:
            assert row['key'] not in shift['scheduled']


def test_started_spill_reserves_quota_in_later_shifts(tidal_berth_sheet_desk):
    sheet = tidal_berth_sheet_desk.handover_sheet(shift_count=4)
    spilling = [row for row in sheet['rows'] if row['status'] == 'continuing' and row['spills_into']]
    assert spilling, [row['key'] for row in sheet['rows'] if row['status'] == 'continuing']
    for row in spilling:
        for index in row['spills_into']:
            target = next(shift for shift in sheet['shifts'] if shift['index'] == index)
            assert any(item['key'] == row['key'] for item in target['reserved'])


def test_unstarted_vessel_tries_its_original_shift_first(tidal_berth_sheet_desk):
    sheet = tidal_berth_sheet_desk.handover_sheet()
    unstarted = [row for row in sheet['rows'] if row['status'] == 'scheduled' and not row['started']]
    proceed_in_place = [row for row in unstarted if row['assigned_shift'] == 0]
    assert proceed_in_place, 'expected at least one unstarted ship to keep the first shift'


def test_tide_critical_vessel_never_misses_last_feasible_shift(tidal_berth_sheet_desk):
    sheet = tidal_berth_sheet_desk.handover_sheet(budget=4)
    for row in sheet['rows']:
        if row['status'] in ('scheduled', 'continuing'):
            assert row['assigned_shift'] <= max(0, min(row['basis']['last_feasible_shift'], sheet['shift_count'] - 1)) \
                or row['basis']['last_feasible_shift'] >= sheet['shift_count']
        if row['tide_critical'] and row['status'] == 'scheduled':
            assert row['assigned_shift'] == 0


def test_tide_critical_can_relocate_soft_reservations(tidal_berth_sheet_desk):
    sheet = tidal_berth_sheet_desk.handover_sheet(budget=4)
    audit = sheet['audit']
    assert audit['overcommitted'] <= audit['scheduled']
    # 预占与改排都能被解释为留下赶潮船的最后可行班次。
    for item in sheet['replan']['preemptions']:
        assert item['reason'] == 'tide_critical_takes_last_feasible_shift'


def test_last_feasible_shift_strictly_precedes_deadline():
    assert last_feasible_shift(0) == -1
    assert last_feasible_shift(0.1) == 0
    assert last_feasible_shift(8.0) == 0
    assert last_feasible_shift(8.0001) == 1
    assert last_feasible_shift(16.0) == 1


def test_occupancy_span_counts_half_hour_blocks():
    assert occupancy_span(0) == 1
    assert occupancy_span(1) == 1
    assert occupancy_span(16) == 1
    assert occupancy_span(17) == 2


def test_progress_snapshot_is_point_in_time():
    early = progress('A', unloaded=30.0, remaining=2, observed='2026-10-15T10:00:00+00:00', received='2026-10-15T10:05:00+00:00')
    late = progress('A', unloaded=90.0, remaining=1, observed='2026-10-15T12:00:00+00:00', received='2026-10-15T13:00:00+00:00')
    snapshot = resolve_progress([early, late], datetime(2026, 10, 15, 12, 30, tzinfo=timezone.utc))
    assert snapshot['A'].unloaded_m3 == 30.0
    later = resolve_progress([early, late], datetime(2026, 10, 15, 13, 5, tzinfo=timezone.utc))
    assert later['A'].unloaded_m3 == 90.0


def test_progress_validation_rejects_bad_reduction_and_missing_timezone():
    with pytest.raises(ValueError, match='invalid_reduction'):
        progress('A', original=3, remaining=5)
    with pytest.raises(ValueError, match='progress_timezone_required'):
        ShiftProgress(key='A', manifest_revision=1, berth='B1', original_slots=3, unloaded_m3=None, remaining_slots=None,
                      state='working', observed_at=datetime(2026, 10, 15), received_at=datetime(2026, 10, 15), operator='值班')


def test_progress_received_before_observed_is_refused():
    with pytest.raises(ValueError, match='progress_received_before_observed'):
        progress('A', observed='2026-10-15T12:00:00+00:00', received='2026-10-15T11:00:00+00:00')


def _stub_manifest(key, values=(200.0, 1.0, 80.0), shift_slots=2, hull='双舱驳', deadline_hours=8.0, rank=3):
    from datetime import timezone
    from bargebill.barge_manifests.contracts import BargeManifest
    freeze = datetime(2026, 10, 15, 12, tzinfo=timezone.utc)
    return BargeManifest(key=key, manifest_revision=1, wharf_sector='东区', hull_class=hull, declared_at=freeze,
                         port_received=freeze, sail_tide_limit=freeze + timedelta(hours=deadline_hours), values=values,
                         shift_slots=shift_slots, dredge_rank=rank, water_gauge_pending=False, navigator_signed=True,
                         harbour_shift='current'), freeze


class _Forecast:
    def __init__(self, chosen, action_risk=20.0, requires_review=False):
        self.chosen = chosen
        self.action_risk = action_risk
        self.requires_review = requires_review


def test_tide_critical_relocates_a_soft_cross_shift_reservation(tidal_berth_sheet_desk):
    from bargebill.berth_handover.service import build_handover_lines
    working, freeze = _stub_manifest('S-work', deadline_hours=24.0, shift_slots=4)
    critical, _ = _stub_manifest('T-tide', deadline_hours=16.0, shift_slots=2)
    manifests = {working.key: working, critical.key: critical}
    forecasts = {working.key: _Forecast(40.0, 30.0), critical.key: _Forecast(8.0, 40.0)}
    snapshot = resolve_progress([progress('S-work', berth='东区-B9', original=4, unloaded=0.0, remaining=3)],
                                datetime(2026, 10, 15, 12, 30, tzinfo=timezone.utc))['S-work']
    # 在靠船占满第 1 班并把 1 个班额留到第 2 班；赶潮船的最后可行班也是第 2 班。
    lines, shifts = build_handover_lines(manifests, forecasts, {'S-work': snapshot}, {}, {}, freeze, 2, shift_count=4)
    by_key = {line.key: line for line in lines}
    assert by_key['T-tide'].assigned_shift == 1
    assert by_key['T-tide'].basis['last_feasible_shift'] == 1
    assert shifts[1].preemptions, shifts[1].present()
    moved = shifts[1].preemptions[0]
    assert moved['key'] == 'S-work' and moved['to_shift'] > 1
    assert 2 not in by_key['S-work'].spills_into


def test_every_shift_reconciles_quota_and_overcommit(tidal_berth_sheet_desk):
    for budget in (0, 1, 2, 4, 17, 40):
        sheet = tidal_berth_sheet_desk.handover_sheet(budget=budget, shift_count=4)
        for shift in sheet['shifts']:
            scheduled = shift['scheduled_demand']
            reserved = shift['reserved_demand']
            remaining = shift['remaining']
            # 超班额的已排额不能由剩余或保留抵消；其余按 已排 + 保留 + 剩余 = 班额 对账。
            assert scheduled + reserved + remaining == max(shift['budget'], scheduled)
            assert reserved >= 0 and remaining >= 0
            assert shift['overcommitted'] == max(0, scheduled - shift['budget'])
        audit = sheet['audit']
        assert audit['capacity'] == audit['budget_per_shift'] * audit['shift_count']
        assert audit['scheduled'] + audit['reserved'] + audit['remaining'] == sum(max(s['budget'], s['scheduled_demand']) for s in sheet['shifts'])


def test_started_vessel_never_moves_off_its_berth_even_under_pressure(tidal_berth_sheet_desk):
    for budget in (0, 1, 2, 5, 17):
        sheet = tidal_berth_sheet_desk.handover_sheet(budget=budget)
        for row in sheet['rows']:
            if row['started']:
                assert row['status'] in ('continuing', 'completed')
                assert row['assigned_shift'] in (0, None)


def test_tide_critical_overcommits_rather_than_missing_the_only_shift(tidal_berth_sheet_desk):
    from bargebill.berth_handover.service import build_handover_lines
    first, freeze = _stub_manifest('A-start', deadline_hours=2.0, shift_slots=3)
    second, _ = _stub_manifest('B-tide', deadline_hours=2.0, shift_slots=3)
    manifests = {first.key: first, second.key: second}
    forecasts = {first.key: _Forecast(8.0, 30.0), second.key: _Forecast(8.0, 20.0)}
    # 两船都只能在第 1 班开工，班额 2 不够；允许在最后可行班次超额，谁都不能错过。
    lines, shifts = build_handover_lines(manifests, forecasts, {}, {}, {}, freeze, 2, shift_count=4)
    by_key = {line.key: line for line in lines}
    assert all(by_key[key].assigned_shift == 0 for key in ('A-start', 'B-tide'))
    assert shifts[0].overcommitted > 0
    assert all(by_key[key].tide_critical for key in ('A-start', 'B-tide'))
    assert all(by_key[key].status in ('scheduled', 'continuing') for key in ('A-start', 'B-tide'))



