import csv
import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bargebill.api import create_app
from bargebill.berth_register.storage import MooringRegister
from bargebill.settings import DEFAULT_BUDGET


@pytest.fixture
def client(tidal_berth_sheet_desk, tmp_path):
    return TestClient(create_app(tidal_berth_sheet_desk, MooringRegister(tmp_path / 'integration.sqlite3')))


def test_health_and_model_backcheck(client, tidal_berth_sheet_desk):
    health = client.get('/healthz').json()
    assert health['status'] == 'ok' and health['live'] == len(tidal_berth_sheet_desk.active_barge_manifests)
    validation = client.get('/api/model/backcheck').json()
    assert validation['usable']
    assert validation['overall']['count'] == len(tidal_berth_sheet_desk.barge_manifest_population.tide_clearance_holdout)
    assert client.get('/docs').status_code == 200


def test_http_publish_replay_and_csv_readback(client):
    result = client.get('/api/plan').json()
    payload = {'document': result['document'], 'expected_version': result['version'],
               'budget': result['plan']['budget'], 'operator': '接口回归验证'}
    published = client.post('/api/releases', json=payload)
    assert published.status_code == 200
    retry = client.post('/api/releases', json=payload)
    assert retry.json()['replay']
    frozen = client.get('/api/releases/1').json()
    assert frozen['plan'] == result['plan']
    sheet = client.get('/api/plan.csv')
    assert sheet.status_code == 200
    assert 'attachment' in sheet.headers['content-disposition']
    records = list(csv.reader(io.StringIO(sheet.text.lstrip('\ufeff'))))
    assert len(records) == len(frozen['plan']['rows']) + 1


def test_conflict_and_not_found_have_explicit_codes(client):
    result = client.get('/api/plan').json()
    payload = {'document': result['document'], 'expected_version': 2,
               'budget': result['plan']['budget'], 'operator': '未刷新台账'}
    assert client.post('/api/releases', json=payload).status_code == 409
    assert client.get('/api/releases/99').status_code == 404
    assert client.get('/api/tickets/missing').status_code == 404


def test_http_rejects_invalid_capacity_and_streams_sample_intake(client):
    assert client.get('/api/plan?budget=151').status_code == 422
    assert client.post('/api/inbox/check', content=b'wrong').status_code == 422
    assert client.post('/api/inbox/check', content=b'ab' * (128*1024 + 1)).status_code == 413
    count = client.get('/api/inbox').json()['counts']['training']
    assert count > 200


def test_root_ui_public_surface_matches_delivery(client):
    has_page = (Path(__file__).resolve().parents[1] / 'frontend' / 'index.html').is_file()
    root = client.get('/')
    assert root.status_code == (200 if has_page else 404)
    if has_page:
        assert '<html lang="zh-CN">' in root.text
        assert client.get('/assets/workbench.js').status_code == 200


def test_secondary_workflow_routes_read_actual_observations(client, tidal_berth_sheet_eligible, tidal_berth_sheet_desk):
    manifest_revision = client.get(f'/api/tickets/{tidal_berth_sheet_eligible.key}/observations').json()
    assert manifest_revision['key'] == tidal_berth_sheet_eligible.key
    assert any(event['selected'] for event in manifest_revision['events'])
    dock_stay_estimate_sensitivity = client.get(f'/api/tickets/{tidal_berth_sheet_eligible.key}/sensitivity').json()
    assert len(dock_stay_estimate_sensitivity['signals']) == 3
    population = client.get('/api/model/population').json()
    assert all(sum(row['current']) == len(tidal_berth_sheet_desk.active_barge_manifests) for row in population['population'])
    delta = client.get('/api/plan/compare?before=0&after=30').json()
    assert delta['after_scheduled'] >= len(delta['in']) and delta['after_scheduled'] > delta['before_scheduled']
    assert client.get('/api/release-compare?before=1&after=2').status_code == 404


def test_release_comparison_only_reads_immutable_issued_versions(client):
    for number, budget in enumerate((DEFAULT_BUDGET, DEFAULT_BUDGET + 1)):
        manifest_correction_snapshot = client.get('/api/plan', params={'budget': budget}).json()
        payload = {'document': manifest_correction_snapshot['document'], 'expected_version': number,
                   'budget': budget, 'operator': '当班登记人'}
        assert client.post('/api/releases', json=payload).json()['version'] == number + 1
    over = client.get('/api/release-compare?before=1&after=2').json()
    assert over['from']['version'] == 1
    assert over['to']['version'] == 2
    assert all(item['fields'] for item in over['changed'])
    same = client.get('/api/release-compare?before=1&after=1').json()
    assert same['from'] == same['to']
    assert not same['changed']


def test_audit_endpoints_read_existing_plan_and_model_reports(client):
    from bargebill.settings import DEFAULT_BUDGET
    mooring_register_history = client.get('/api/dispatch-history',params={'area':'东区-1'})
    assert mooring_register_history.status_code == 200 and 'rows' in mooring_register_history.json()
    for path in ['/api/model/dispersion','/api/model/worst-cases?limit=3','/api/model/release-gate','/api/budget-curve?maximum=15&step=5']:
        response = client.get(path)
        assert response.status_code == 200, (path,response.text)
    tidal_berth_sheet_unmet = client.get('/api/plan/unmet').json()
    assert isinstance(tidal_berth_sheet_unmet['rows'],list)
    assert client.get('/api/dispatch-history?area=',).status_code == 422
    assert client.get('/api/model/worst-cases?limit=21').status_code == 422
    manifest_correction_snapshot = client.get('/api/plan').json()
    client.post('/api/releases',json={'document':manifest_correction_snapshot['document'],'expected_version':0,'budget':DEFAULT_BUDGET,'operator':'核验员'})
    summarize_mooring_register = client.get('/api/releases/1/summary')
    assert summarize_mooring_register.status_code == 200
    assert summarize_mooring_register.json()['issued_at'] and summarize_mooring_register.json()['document'] == manifest_correction_snapshot['document']
    assert client.get('/api/releases/0/summary').status_code == 404


def test_operations_audit_routes_have_real_payloads(client, tidal_berth_sheet_desk):
    tidal_berth_sheet_channels = client.get('/api/plan/channels')
    assert tidal_berth_sheet_channels.status_code == 200
    assert [item['opening'] for item in tidal_berth_sheet_channels.json()['channels']] == list(tidal_berth_sheet_desk.tidal_berth_sheet_capacity(tidal_berth_sheet_desk.tidal_berth_sheet()['budget']).tidal_berth_sheet_channels)
    manifest_revision = client.get('/api/vintages')
    assert manifest_revision.status_code == 200
    assert manifest_revision.json()['to'] > manifest_revision.json()['from']
    assert len(manifest_revision.json()['changes']) >= 1


def test_native_evidence_survives_export_and_immutable_release(client):
    tidal_berth_sheet = client.get('/api/plan').json()
    rows = tidal_berth_sheet['plan']['rows']
    scheduled = next(row for row in rows if row['status'] == 'scheduled')
    water_gauge_pending = next(row for row in rows if row['status'] == 'held')
    proof = scheduled['operational_evidence']
    assert len(proof['quantities']) == 4
    assert all(isinstance(amount, (int, float)) and amount >= 0 for amount in proof['quantities'].values())
    assert not water_gauge_pending['operational_evidence']['quantities']
    details = client.get('/api/tickets/' + scheduled['key']).json()
    assert len(details['indicators']) == 2
    assert all({'signal', 'label', 'value', 'uses_imputation'} <= item.keys() for item in details['indicators'])
    barge_manifest_columns = next(csv.reader(io.StringIO(client.get('/api/plan.csv').text.lstrip('\ufeff'))))
    assert proof['name'] == barge_manifest_columns[-1]
    request = {'budget': tidal_berth_sheet['plan']['budget'], 'document': tidal_berth_sheet['document'],
               'expected_version': tidal_berth_sheet['version'], 'operator': '原始表字段验收'}
    assert client.post('/api/releases', json=request).status_code == 200
    issued = client.get('/api/releases/1').json()['plan']['rows']
    assert next(row for row in issued if row['key'] == scheduled['key'])['operational_evidence'] == proof
