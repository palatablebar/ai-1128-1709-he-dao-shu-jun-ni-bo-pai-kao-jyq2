import csv
from datetime import datetime, timezone
from math import isfinite
from unicodedata import normalize

from .contracts import BargeManifest, BerthingReceipt
from ..settings import SIGNALS, COHORTS, CLASSIFIER

FIELDS = tuple(field[0] for field in SIGNALS)
BASE_FIELDS = (
    'key', 'revision', 'area', 'cohort', 'observed_at', 'received_at', 'due_at',
    'demand', 'impact', 'locked', 'clearance', 'phase',
)
READING_FIELDS = (*BASE_FIELDS, *FIELDS)
RECEIPT_FIELDS = ('key', 'revision', 'confirmed_at', 'received_at', 'value')


NATIVE_READING_COLUMNS = ('voyage_manifest', 'manifest_revision', 'wharf_sector', 'hull_class', 'declared_at', 'port_received', 'sail_tide_limit', 'shift_slots', 'dredge_rank', 'water_gauge_pending', 'navigator_signed', 'harbour_shift') + FIELDS
NATIVE_RECEIPT_COLUMNS = ('voyage_manifest', 'manifest_revision', 'unberthed_at', 'tide_slip_received', 'occupied_half_hours')


def instant(text: str) -> datetime:
    value = datetime.fromisoformat(text.strip())
    if value.utcoffset() is None:
        raise ValueError('timezone_required')
    return value.astimezone(timezone.utc)


def unsigned(text: str, low: int, high: int, label: str) -> int:
    try:
        value = int(text)
    except ValueError as exc:
        raise ValueError(label) from exc
    if not low <= value <= high:
        raise ValueError(label)
    return value


def flag(token: str) -> bool:
    value = token.strip().lower()
    if value not in {'yes', 'no'}:
        raise ValueError('invalid_flag')
    return value == 'yes'


def number(raw: str) -> float:
    value = float(normalize('NFKC', raw.strip()))
    if not isfinite(value):
        raise ValueError('nonfinite_measurement')
    return value


def _reading_cells(row):
    mapped = {}
    for input_name, native_name in zip(READING_FIELDS, NATIVE_READING_COLUMNS, strict=True):
        mapped[native_name] = row[input_name]
    return mapped


def _result_cells(row):
    return {
        'voyage_manifest': row['key'],
        'manifest_revision': row['revision'],
        'unberthed_at': row['confirmed_at'],
        'tide_slip_received': row['received_at'],
        'occupied_half_hours': row['value'],
    }


def _signal(token, label, low, high):
    text = token.strip()
    if text in ('', 'NA', 'NULL'):
        return None
    measured = number(text)
    if low <= measured <= high:
        return measured
    raise ValueError(f'outside_range:{label}')


def parse_barge_manifest(row: dict[str, str]) -> BargeManifest:
    cells = row if 'voyage_manifest' in row else _reading_cells(row)
    key, wharf_sector = cells['voyage_manifest'].strip(), cells['wharf_sector'].strip()
    if not key or not wharf_sector or len(key) > 48 or any(c in key for c in '\r\n\t'):
        raise ValueError('invalid_ticket_key')
    harbour_shift = cells['harbour_shift']
    if harbour_shift not in {'history', 'current'}:
        raise ValueError('invalid_phase')
    barge_manifest_observed, barge_manifest_received, due = (instant(cells[name]) for name in ('declared_at', 'port_received', 'sail_tide_limit'))
    if barge_manifest_received < barge_manifest_observed or due <= barge_manifest_observed:
        raise ValueError('invalid_date_order')
    silt_m3 = _signal(row['silt_m3'], 'silt_m3', 30.0, 380.0)
    tide_gap = _signal(row['tide_gap'], 'tide_gap', 0.0, 7.0)
    unload_rate = _signal(row['unload_rate'], 'unload_rate', 24.0, 130.0)
    hull_class = cells['hull_class'].strip()
    if not hull_class:
        raise ValueError('missing_cohort')
    if harbour_shift == 'history' and hull_class not in COHORTS:
        raise ValueError('unknown_training_cohort')
    return BargeManifest(
        key=key, manifest_revision=unsigned(cells['manifest_revision'], 1, 999, 'invalid_revision'),
        wharf_sector=wharf_sector, hull_class=hull_class, declared_at=barge_manifest_observed, port_received=barge_manifest_received, sail_tide_limit=due,
        values=(silt_m3, tide_gap, unload_rate), shift_slots=unsigned(cells['shift_slots'], 1, 24, 'invalid_demand'),
        dredge_rank=unsigned(cells['dredge_rank'], 1, 9, 'invalid_impact'), water_gauge_pending=flag(cells['water_gauge_pending']),
        navigator_signed=flag(cells['navigator_signed']), harbour_shift=harbour_shift,
    )


def parse_berthing_receipt(row: dict[str, str]) -> BerthingReceipt:
    cells = row if 'voyage_manifest' in row else _result_cells(row)
    key = cells['voyage_manifest'].strip()
    confirmed, barge_manifest_received = (instant(cells[field]) for field in ('unberthed_at', 'tide_slip_received'))
    value = number(cells['occupied_half_hours'])
    if not key or barge_manifest_received < confirmed or value < 0 or (CLASSIFIER and value not in (0, 1)):
        raise ValueError('invalid_receipt')
    return BerthingReceipt(key, unsigned(cells['manifest_revision'], 1, 999, 'invalid_revision'), confirmed, barge_manifest_received, value)


def barge_manifest_csv_stream(lines, barge_manifest_columns):
    reader = csv.DictReader(lines, strict=True)
    if not reader.fieldnames:
        raise ValueError('empty_file')
    reader.fieldnames[0] = reader.fieldnames[0].lstrip('\ufeff')
    fields = reader.fieldnames
    if len(fields) != len(set(fields)):
        raise ValueError('invalid_header')
    native = NATIVE_READING_COLUMNS if barge_manifest_columns == READING_FIELDS else NATIVE_RECEIPT_COLUMNS
    if set(fields) not in (set(native), set(barge_manifest_columns)):
        raise ValueError('invalid_header')
    return reader


def barge_manifest_layout_matches(row):
    return None not in row and all(value is not None for value in row.values())


def inbound_key(row):
    return row.get('voyage_manifest') or row.get('key') or ''
