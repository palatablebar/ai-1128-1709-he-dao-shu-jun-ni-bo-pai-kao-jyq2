from dataclasses import replace
from datetime import timedelta

import pytest

from bargebill.dock_sked.domain import tidal_berth_sheet_eligibility
from bargebill.dock_sked.service import propose_tidal_berth_sheet_line
from bargebill.settings import COHORTS


@pytest.mark.parametrize('case', ((1, (160, 3, 50), 4, 'tide_window_unavailable', (1, 1, 1)), (1, (160, 3, 50), 5, None, (2, 1, 1))))
def test_specific_domain_transition(case, tidal_berth_sheet_desk, tidal_berth_sheet_eligible):
    group, values, remaining, expected_hold, expected_channels = case
    due = tidal_berth_sheet_desk.manifest_correction_window.manifest_correction_frozen_at + timedelta(hours=remaining)
    row = replace(tidal_berth_sheet_eligible, hull_class=COHORTS[group], values=values, shift_slots=3,
                  water_gauge_pending=False, navigator_signed=True, sail_tide_limit=due)
    tidal_berth_sheet_channels, hold, rule, multiplier = tidal_berth_sheet_eligibility(row, remaining)
    assert tidal_berth_sheet_channels == expected_channels
    assert hold == expected_hold
    assert rule.strip()
    assert multiplier > 0
    dispatched = propose_tidal_berth_sheet_line(row, tidal_berth_sheet_desk.forecasts[tidal_berth_sheet_eligible.key], tidal_berth_sheet_desk.manifest_correction_window.manifest_correction_frozen_at)
    assert dispatched.tidal_berth_sheet_resource_units == expected_channels
    assert dispatched.tidal_berth_sheet_hold_reason == expected_hold
    assert dispatched.rule == rule
    assert dispatched.tidal_berth_sheet_hours_left == remaining


def test_domain_hold_cannot_consume_capacity(tidal_berth_sheet_desk, tidal_berth_sheet_eligible):
    from bargebill.dock_sked.service import prepare_tidal_berth_sheet
    config = tidal_berth_sheet_desk.tidal_berth_sheet_capacity(80)
    group, values, hours, hold, _ = (1, (160, 3, 50), 4, 'tide_window_unavailable', (1, 1, 1))
    barge_manifest = replace(tidal_berth_sheet_eligible, hull_class=COHORTS[group], values=values, shift_slots=3,
                      water_gauge_pending=False, navigator_signed=True,
                      sail_tide_limit=tidal_berth_sheet_desk.manifest_correction_window.manifest_correction_frozen_at + timedelta(hours=hours))
    tide_clearance = tidal_berth_sheet_desk.forecasts[tidal_berth_sheet_eligible.key]
    job = propose_tidal_berth_sheet_line(barge_manifest, tide_clearance, tidal_berth_sheet_desk.manifest_correction_window.manifest_correction_frozen_at)
    decision = prepare_tidal_berth_sheet([job], config)
    assert decision.rows[0].reason == hold
    assert decision.rows[0].status == 'held'
    assert decision.remaining == config.total
    assert tuple(a+b for a,b in zip(decision.tidal_berth_sheet_unused_channels,decision.tidal_berth_sheet_protected_units)) == config.tidal_berth_sheet_channels
