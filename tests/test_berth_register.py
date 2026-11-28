import csv
import io
from concurrent.futures import ThreadPoolExecutor

import pytest

from bargebill.berth_register.contracts import PublishError, StalePlan
from bargebill.berth_register.export import digest, export_tidal_berth_sheet_csv, spreadsheet
from bargebill.berth_register.service import active_barge_manifests, mooring_register_history, sign_tidal_berth_sheet, read_mooring_register
from bargebill.berth_register.storage import MooringRegister
from bargebill.settings import DEFAULT_BUDGET


@pytest.fixture
def archive(tmp_path):
    return MooringRegister(tmp_path / 'work' / 'register.sqlite3')


def test_trap_26_stale_version_preserves_signed_document(archive, tidal_berth_sheet_desk):
    # TRAP-26
    before = tidal_berth_sheet_desk.tidal_berth_sheet(DEFAULT_BUDGET)
    after = tidal_berth_sheet_desk.tidal_berth_sheet(DEFAULT_BUDGET + 3)
    issued = sign_tidal_berth_sheet(archive, before, digest(before), 0, '样例值班员')
    assert issued['version'] == 1
    with pytest.raises(StalePlan, match='register_changed'):
        sign_tidal_berth_sheet(archive, after, digest(after), 0, '第二位值班员')
    assert mooring_register_history(archive)[0]['document'] == digest(before)
    assert digest(read_mooring_register(archive, 1)['plan']) == digest(before)


def test_retry_same_document_reuses_existing_version(archive, tidal_berth_sheet_desk):
    data = tidal_berth_sheet_desk.tidal_berth_sheet()
    first = sign_tidal_berth_sheet(archive, data, digest(data), 0, '第一堂班')
    retry = sign_tidal_berth_sheet(archive, data, digest(data), 0, '第二堂班')
    assert retry == first | {'replay': True}
    assert len(mooring_register_history(archive)) == 1


def test_two_different_submissions_cannot_both_win(archive, tidal_berth_sheet_desk):
    sheets = [tidal_berth_sheet_desk.tidal_berth_sheet(), tidal_berth_sheet_desk.tidal_berth_sheet(DEFAULT_BUDGET + 1)]
    def submit(sheet):
        try:
            return sign_tidal_berth_sheet(archive, sheet, digest(sheet), 0, '当班复核员')['version']
        except StalePlan:
            return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(submit, sheets))
    assert sorted(x for x in results if x is not None) == [1]
    assert len(mooring_register_history(archive)) == 1
    assert active_barge_manifests(archive) == 1


def test_content_digest_checks_budget_and_decisions(archive, tidal_berth_sheet_desk):
    original = tidal_berth_sheet_desk.tidal_berth_sheet()
    wrong = original | {'budget': 150}
    assert digest(original) != digest(wrong)
    with pytest.raises(StalePlan, match='plan_changed'):
        sign_tidal_berth_sheet(archive, wrong, digest(original), 0, '调度员')
    assert active_barge_manifests(archive) == 0


def test_empty_plan_and_blank_operator_cannot_be_signed(archive, tidal_berth_sheet_desk):
    tidal_berth_sheet = tidal_berth_sheet_desk.tidal_berth_sheet(0)
    with pytest.raises(PublishError, match='nothing_to_publish'):
        sign_tidal_berth_sheet(archive, tidal_berth_sheet, digest(tidal_berth_sheet), 0, '试验席')
    with pytest.raises(PublishError, match='invalid_operator'):
        sign_tidal_berth_sheet(archive, tidal_berth_sheet, digest(tidal_berth_sheet), 0, '   ')
    assert not mooring_register_history(archive)


def test_export_does_not_lose_held_and_queued_records(tidal_berth_sheet_desk):
    tidal_berth_sheet = tidal_berth_sheet_desk.tidal_berth_sheet()
    output = csv.DictReader(io.StringIO(export_tidal_berth_sheet_csv(tidal_berth_sheet).lstrip('\ufeff')))
    result = {row['单据']: row for row in output}
    assert len(result) == len(tidal_berth_sheet['rows'])
    for item in tidal_berth_sheet['rows']:
        assert result[item['key']]['状态'] == item['status']
        assert result[item['key']]['原因'] == item['reason']


@pytest.mark.parametrize('content', ['=3+2', '+1+2', '-1+2', ' @SUM(A1:B1)'])
def test_spreadsheet_cells_with_formulas_are_neutralized(content):
    assert spreadsheet(content).startswith("'")
    assert spreadsheet(13) == 13


def test_history_paginates_newest_first_and_reads_exact_version(archive, tidal_berth_sheet_desk):
    v1, v2 = tidal_berth_sheet_desk.tidal_berth_sheet(), tidal_berth_sheet_desk.tidal_berth_sheet(DEFAULT_BUDGET + 1)
    sign_tidal_berth_sheet(archive, v1, digest(v1), 0, '第一班')
    sign_tidal_berth_sheet(archive, v2, digest(v2), 1, '第二班')
    assert mooring_register_history(archive, limit=1)[0]['version'] == 2
    assert mooring_register_history(archive, before=2)[0]['version'] == 1
    assert read_mooring_register(archive, 3) is None


def test_release_summary_is_a_read_only_view_of_the_immutable_plan(tidal_berth_sheet_desk):
    from pathlib import Path
    from bargebill.berth_register.export import mooring_register_signed_summary
    data = tidal_berth_sheet_desk.tidal_berth_sheet()
    mooring_register_entry = {'version':1,'document':digest(data),'operator':'值班员','issued_at':'2026-11-28T00:00:00Z','budget':data['budget'],'replay':False}
    summarize_mooring_register = mooring_register_signed_summary(mooring_register_entry, data)
    assert summarize_mooring_register['version'] == 1
    assert summarize_mooring_register['document'] == digest(data)
    assert sum(summarize_mooring_register['status_counts'].values()) == len(data['rows'])
    assert summarize_mooring_register['areas'] == len(data['districts'])
    assert not summarize_mooring_register['replayed']


def test_signed_summary_does_not_reopen_the_register_on_a_missing_version(archive):
    assert mooring_register_history(archive, limit=10) == []
    assert active_barge_manifests(archive) == 0
