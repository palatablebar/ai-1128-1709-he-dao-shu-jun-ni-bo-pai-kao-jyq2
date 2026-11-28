import csv
import io
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from bargebill.api import create_app
from bargebill.berth_handover.storage import HandoverRegister
from bargebill.berth_register.storage import MooringRegister
from bargebill.settings import DEFAULT_BUDGET


@pytest.fixture
def handover_client(tidal_berth_sheet_desk, tmp_path):
    desk = tidal_berth_sheet_desk.with_fresh_progress()
    return TestClient(create_app(desk, MooringRegister(tmp_path / 'm.sqlite3'),
                                 HandoverRegister(tmp_path / 'h.sqlite3')))


def test_handover_preview_lists_shifts_and_replan_basis(handover_client):
    result = handover_client.get('/api/handover').json()
    assert result['plan']['rows'] and result['plan']['shifts']
    assert result['plan']['audit']['capacity'] == result['plan']['audit']['budget_per_shift'] * result['plan']['audit']['shift_count']
    assert {'shifts', 'moved', 'continued', 'preemptions'} <= set(result['plan']['replan'])
    assert result['progress']['as_of'] == result['plan']['as_of']


def test_publish_retry_is_idempotent_and_readback_matches(handover_client):
    result = handover_client.get('/api/handover').json()
    payload = {'budget': result['plan']['budget'], 'shift_count': result['plan']['shift_count'],
               'expected_version': result['version'], 'document': result['document'], 'operator': '交接班值班长'}
    first = handover_client.post('/api/handovers', json=payload)
    retry = handover_client.post('/api/handovers', json=payload)
    assert first.status_code == 200 and retry.status_code == 200
    assert retry.json()['replay'] is True
    assert retry.json()['version'] == first.json()['version']
    read = handover_client.get(f"/api/handovers/{first.json()['version']}").json()
    assert read['plan'] == result['plan']


def test_occupancy_and_compare_endpoints(handover_client):
    first = handover_client.get('/api/handover').json()
    one = handover_client.post('/api/handovers', json={'budget': first['plan']['budget'], 'expected_version': 0,
                                                      'document': first['document'], 'operator': '甲班'}).json()
    occupancy = handover_client.get(f"/api/handovers/{one['version']}/occupancy")
    assert occupancy.status_code == 200
    assert occupancy.json()['audit'] == first['plan']['audit']
    second = handover_client.get('/api/handover?budget=16').json()
    two = handover_client.post('/api/handovers', json={'budget': 16, 'expected_version': one['version'],
                                                      'document': second['document'], 'operator': '乙班'}).json()
    diff = handover_client.get('/api/handovers/compare', params={'before': one['version'], 'after': two['version']}).json()
    assert diff['changed'] and diff['occupancy']
    assert handover_client.get('/api/handovers/99').status_code == 404
    assert handover_client.get('/api/handovers/compare?before=1&after=99').status_code == 404


def test_progress_can_be_registered_and_is_point_in_time(handover_client, tidal_berth_sheet_desk):
    body = {'key': '1709-0615', 'manifest_revision': 1, 'berth': '东区-1-B2', 'original_slots': 3,
            'unloaded_m3': 120.0, 'remaining_slots': 1, 'state': 'working',
            'observed_at': '2026-10-15T13:00:00+00:00', 'received_at': '2026-10-15T13:05:00+00:00', 'operator': '工班'}
    recorded = handover_client.post('/api/progress', json=body)
    assert recorded.status_code == 200
    assert recorded.json()['remaining_slots'] == 1
    assert not recorded.json()['missing_reading']
    plan = handover_client.get('/api/handover').json()['plan']
    row = next(item for item in plan['rows'] if item['key'] == '1709-0615')
    assert row['status'] == 'continuing'
    assert row['reduction'] == 2


def test_progress_rejects_unknown_ticket_and_bad_revision(handover_client):
    base = {'manifest_revision': 1, 'berth': 'B1', 'original_slots': 3, 'unloaded_m3': 20.0, 'remaining_slots': 1,
            'state': 'working', 'observed_at': '2026-10-15T13:00:00+00:00', 'operator': '工班'}
    assert handover_client.post('/api/progress', json={**base, 'key': 'missing'}).status_code == 422
    assert handover_client.post('/api/progress', json={**base, 'key': '1709-0615', 'manifest_revision': 9}).status_code == 422
    assert handover_client.post('/api/progress', json={**base, 'key': '1709-0615', 'original_slots': 7}).status_code == 422


def test_progress_csv_check_surfaces_rejects(handover_client):
    text = ('voyage_manifest,manifest_revision,berth,original_shift_slots,unloaded_m3,remaining_shift_slots,state,observed_at,received_at,operator\n'
            '1709-0615,1,东区-1-B2,3,120,1,working,2026-10-15T13:00:00+00:00,2026-10-15T13:05:00+00:00,工班\n'
            '1709-0615,1,东区-1-B2,3,120,9,working,2026-10-15T13:00:00+00:00,2026-10-15T13:05:00+00:00,工班\n')
    result = handover_client.post('/api/progress/check', content=text.encode())
    assert result.status_code == 200
    assert result.json()['accepted'] == 1 and result.json()['rejected']


def test_handover_exports_include_all_rows_and_shift_occupancy(handover_client):
    sheet = handover_client.get('/api/handover').json()['plan']
    rows = list(csv.reader(io.StringIO(handover_client.get('/api/handover.csv').text.lstrip('﻿'))))
    assert len(rows) == len(sheet['rows']) + 1
    occupancy = list(csv.reader(io.StringIO(handover_client.get('/api/handover/occupancy.csv').text.lstrip('﻿'))))
    assert len(occupancy) == len(sheet['shifts']) + 1
    assert 'attachment' in handover_client.get('/api/handover.csv').headers['content-disposition']


def test_conflict_and_validation_codes_on_publish(handover_client):
    result = handover_client.get('/api/handover').json()
    payload = {'budget': result['plan']['budget'], 'expected_version': 2, 'document': result['document'], 'operator': '未刷新'}
    assert handover_client.post('/api/handovers', json=payload).status_code == 409
    assert handover_client.post('/api/handovers', json={**payload, 'operator': '   '}).status_code == 422
    assert handover_client.get('/api/handover?shift_count=9').status_code == 422
