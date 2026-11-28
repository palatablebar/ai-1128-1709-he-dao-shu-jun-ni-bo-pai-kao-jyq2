from datetime import datetime, timedelta, timezone

import pytest

from bargebill.berth_handover.contracts import ShiftProgress
from bargebill.berth_handover.export import compare_handovers
from bargebill.berth_handover.register import handover_occupancy, late_progress_summary, sign_handover
from bargebill.berth_handover.storage import HandoverRegister
from bargebill.berth_register.contracts import PublishError, StalePlan
from bargebill.berth_register.export import digest


@pytest.fixture
def handover_register(tmp_path):
    return HandoverRegister(tmp_path / 'work' / 'handovers.sqlite3')


@pytest.fixture
def desk(tidal_berth_sheet_desk):
    return tidal_berth_sheet_desk.with_fresh_progress()


def test_retry_of_the_same_sheet_does_not_double_book(handover_register, desk):
    sheet = desk.handover_sheet()
    first = sign_handover(handover_register, desk.progress_book, sheet, digest(sheet), 0, '甲班值班长')
    retry = sign_handover(handover_register, desk.progress_book, sheet, digest(sheet), 0, '乙班值班长')
    assert retry == first | {'replay': True}
    assert len(handover_register.history()) == 1


def test_stale_version_is_rejected_and_preserves_signed_sheet(handover_register, desk):
    sheet = desk.handover_sheet()
    first = sign_handover(handover_register, desk.progress_book, sheet, digest(sheet), 0, '甲班')
    newer = desk.handover_sheet(budget=19)
    with pytest.raises(StalePlan, match='register_changed'):
        sign_handover(handover_register, desk.progress_book, newer, digest(newer), 0, '乙班')
    assert handover_register.read(first['version'])['plan'] == sheet


def test_tampered_document_is_rejected(handover_register, desk):
    sheet = desk.handover_sheet()
    forged = sheet | {'budget': 3}
    with pytest.raises(StalePlan, match='plan_changed'):
        sign_handover(handover_register, desk.progress_book, forged, digest(sheet), 0, '甲班')
    assert not handover_register.history()


def test_empty_or_blank_operator_cannot_be_signed(handover_register, desk):
    sheet = desk.handover_sheet()
    with pytest.raises(PublishError, match='invalid_operator'):
        sign_handover(handover_register, desk.progress_book, sheet, digest(sheet), 0, '   ')
    empty = sheet | {'rows': [row | {'status': 'queued'} for row in sheet['rows']], 'audit': sheet['audit']}
    with pytest.raises(PublishError, match='nothing_to_publish'):
        sign_handover(handover_register, desk.progress_book, empty, digest(empty), 0, '甲班')


def test_late_progress_cannot_rewrite_a_signed_sheet(handover_register, desk):
    sheet = desk.handover_sheet()
    signed = sign_handover(handover_register, desk.progress_book, sheet, digest(sheet), 0, '甲班')
    later = ShiftProgress(key='1709-0608', manifest_revision=1, berth='南区-4-B2', original_slots=4, unloaded_m3=290.0,
                          remaining_slots=1, state='working', observed_at=datetime(2026, 10, 15, 18, tzinfo=timezone.utc),
                          received_at=datetime(2026, 10, 15, 18, 5, tzinfo=timezone.utc), operator='乙班')
    desk.record_progress(later)
    occupancy = handover_occupancy(handover_register, signed['version'])
    assert occupancy['shifts'] == sheet['shifts']
    assert handover_register.read(signed['version'])['plan'] == sheet
    stale = late_progress_summary(desk.progress_book.load(), sheet['as_of'])
    assert any(item['key'] == '1709-0608' for item in stale)


def test_new_progress_only_enters_the_next_version(handover_register, desk):
    first = desk.handover_sheet()
    signed = sign_handover(handover_register, desk.progress_book, first, digest(first), 0, '甲班')
    later = ShiftProgress(key='1709-0611', manifest_revision=1, berth='东区-1-B1', original_slots=3, unloaded_m3=330.0,
                          remaining_slots=1, state='working', observed_at=datetime(2026, 10, 15, 20, tzinfo=timezone.utc),
                          received_at=datetime(2026, 10, 15, 20, 5, tzinfo=timezone.utc), operator='乙班')
    desk.record_progress(later)
    second = desk.handover_sheet()
    assert second['as_of'] != first['as_of']
    signed_two = sign_handover(handover_register, desk.progress_book, second, digest(second), signed['version'], '乙班')
    assert signed_two['version'] == signed['version'] + 1
    assert handover_register.read(signed['version'])['plan'] == first
    assert handover_register.read(signed_two['version'])['plan'] == second


def test_occupancy_and_replan_basis_survive_readback(handover_register, desk):
    sheet = desk.handover_sheet(budget=4)
    signed = sign_handover(handover_register, desk.progress_book, sheet, digest(sheet), 0, '甲班')
    occupancy = handover_occupancy(handover_register, signed['version'])
    assert occupancy['audit'] == sheet['audit']
    assert occupancy['shifts'] == sheet['shifts']
    assert occupancy['replan'] == sheet['replan']
    assert all('remaining' in shift for shift in occupancy['shifts'])


def test_compare_handovers_shows_shift_and_row_changes(handover_register, desk):
    first = desk.handover_sheet(budget=4)
    second = desk.handover_sheet(budget=16)
    diff = compare_handovers(first, second)
    assert diff['changed']
    assert diff['occupancy']
    assert any(item['before_scheduled'] != item['after_scheduled'] for item in diff['occupancy'])
