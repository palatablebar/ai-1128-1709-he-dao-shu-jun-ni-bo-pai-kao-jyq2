import pytest
from dataclasses import replace

from bargebill.workflow import TidalBerthSheetDesk


@pytest.fixture(scope='session')
def tidal_berth_sheet_desk():
    return TidalBerthSheetDesk()


@pytest.fixture
def visible(tidal_berth_sheet_desk):
    return next(iter(tidal_berth_sheet_desk.active_barge_manifests.values()))


@pytest.fixture
def tidal_berth_sheet_eligible(tidal_berth_sheet_desk):
    return next(tidal_berth_sheet_desk.active_barge_manifests[item['key']] for item in tidal_berth_sheet_desk.tidal_berth_sheet()['rows'] if item['status'] == 'scheduled')
