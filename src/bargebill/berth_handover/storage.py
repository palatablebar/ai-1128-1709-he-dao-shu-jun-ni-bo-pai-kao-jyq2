"""当班进度登记簿：内存演练与 SQLite 持久化共用一套接口。"""
import csv
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path

from .contracts import ShiftProgress

PROGRESS_SCHEMA = '''
CREATE TABLE IF NOT EXISTS shift_progress (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL,
    manifest_revision INTEGER NOT NULL,
    berth TEXT NOT NULL,
    original_slots INTEGER NOT NULL,
    unloaded_m3 REAL,
    remaining_slots INTEGER,
    state TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    received_at TEXT NOT NULL,
    operator TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS shift_progress_key ON shift_progress (key, received_at);
'''

HANDOVER_SCHEMA = '''
CREATE TABLE IF NOT EXISTS handovers (
    version INTEGER PRIMARY KEY,
    document TEXT UNIQUE NOT NULL,
    issued_at TEXT NOT NULL,
    operator TEXT NOT NULL,
    budget INTEGER NOT NULL,
    shift_count INTEGER NOT NULL,
    as_of TEXT NOT NULL,
    body TEXT NOT NULL
);
'''

PROGRESS_COLUMNS = ('key', 'revision', 'berth', 'original_slots', 'unloaded_m3', 'remaining_slots', 'state', 'observed_at', 'received_at', 'operator')
NATIVE_PROGRESS_COLUMNS = ('voyage_manifest', 'manifest_revision', 'berth', 'original_shift_slots', 'unloaded_m3', 'remaining_shift_slots', 'state', 'observed_at', 'received_at', 'operator')


def _instant(value):
    return value if isinstance(value, datetime) else datetime.fromisoformat(value)


def _optional_number(text):
    text = (text or '').strip()
    if text in ('', 'NA', 'NULL'):
        return None
    value = float(text)
    if value != value or value in (float('inf'), float('-inf')):
        raise ValueError('invalid_unloaded_volume')
    return value


def _optional_slots(text):
    text = (text or '').strip()
    if text in ('', 'NA', 'NULL'):
        return None
    return int(text)


def parse_shift_progress_row(row):
    cells = row if 'voyage_manifest' in row else {native: row[name] for name, native in zip(PROGRESS_COLUMNS, NATIVE_PROGRESS_COLUMNS)}
    return ShiftProgress(
        key=cells['voyage_manifest'].strip(), manifest_revision=int(cells['manifest_revision']), berth=cells['berth'].strip(),
        original_slots=int(cells['original_shift_slots']), unloaded_m3=_optional_number(cells['unloaded_m3']),
        remaining_slots=_optional_slots(cells['remaining_shift_slots']), state=cells['state'].strip(),
        observed_at=_instant(cells['observed_at']), received_at=_instant(cells['received_at']), operator=cells['operator'].strip())


def parse_shift_progress_text(text):
    reader = csv.DictReader(StringIO(text))
    if not reader.fieldnames:
        raise ValueError('empty_file')
    reader.fieldnames[0] = reader.fieldnames[0].lstrip('﻿')
    fields = reader.fieldnames
    if len(fields) != len(set(fields)):
        raise ValueError('invalid_header')
    if set(fields) not in (set(PROGRESS_COLUMNS), set(NATIVE_PROGRESS_COLUMNS)):
        raise ValueError('invalid_header')
    records, rejected = [], []
    for line, row in enumerate(reader, start=2):
        if any(value is None for value in row.values()):
            rejected.append({'line': line, 'reason': 'invalid_columns'})
            continue
        try:
            records.append(parse_shift_progress_row(row))
        except ValueError as failure:
            rejected.append({'line': line, 'reason': str(failure)})
    return tuple(records), tuple(rejected)


def load_shift_progress(path):
    path = Path(path)
    if not path.is_file():
        return (), ()
    return parse_shift_progress_text(path.read_text(encoding='utf-8'))


class ProgressBook:
    """当班进度登记簿；只追加。path 为空时用于演练的内存本。"""

    def __init__(self, path=None, seed=()):
        self.path = Path(path) if path is not None else None
        self._memory = []
        self._sequence = 0
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.connection() as database:
                database.executescript(PROGRESS_SCHEMA)
            if not self.load():
                for record in seed:
                    self.append(record)
        else:
            for record in seed:
                self.append(record)

    @contextmanager
    def connection(self):
        if self.path is None:
            raise RuntimeError('memory_progress_book_has_no_connection')
        connection = sqlite3.connect(self.path, isolation_level=None, timeout=10)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
        finally:
            connection.close()

    def append(self, record: ShiftProgress):
        self._sequence += 1
        stored = ShiftProgress(**{field: getattr(record, field) for field in record.__dataclass_fields__} | {'sequence': self._sequence})
        if self.path is None:
            self._memory.append(stored)
            return stored
        with self.connection() as database:
            database.execute('INSERT INTO shift_progress (key, manifest_revision, berth, original_slots, unloaded_m3, remaining_slots, state, observed_at, received_at, operator)'
                             ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                             (stored.key, stored.manifest_revision, stored.berth, stored.original_slots, stored.unloaded_m3,
                              stored.remaining_slots, stored.state, stored.observed_at.isoformat(), stored.received_at.isoformat(), stored.operator))
        return stored

    def load(self):
        if self.path is None:
            return tuple(self._memory)
        with self.connection() as database:
            rows = database.execute('SELECT * FROM shift_progress ORDER BY sequence').fetchall()
        self._sequence = max((row['sequence'] for row in rows), default=0)
        return tuple(ShiftProgress(
            key=row['key'], manifest_revision=row['manifest_revision'], berth=row['berth'], original_slots=row['original_slots'],
            unloaded_m3=row['unloaded_m3'], remaining_slots=row['remaining_slots'], state=row['state'],
            observed_at=_instant(row['observed_at']), received_at=_instant(row['received_at']), operator=row['operator'],
            sequence=row['sequence']) for row in rows)

    def latest_received(self):
        return max((record.received_at for record in self.load()), default=None)

    def as_of(self, fallback):
        return max(fallback, self.latest_received() or fallback)


class HandoverRegister:
    """交接单签发台账，版本只能追加。"""

    HEAD = 'version, document, issued_at, operator, budget, shift_count, as_of'

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as database:
            database.executescript(HANDOVER_SCHEMA)

    @contextmanager
    def connection(self):
        connection = sqlite3.connect(self.path, isolation_level=None, timeout=10)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
        finally:
            connection.close()

    @contextmanager
    def transaction(self):
        with self.connection() as database:
            database.execute('BEGIN IMMEDIATE')
            try:
                yield database
                database.commit()
            except BaseException:
                database.rollback()
                raise

    def latest_version(self):
        with self.connection() as database:
            return database.execute('SELECT COALESCE(MAX(version), 0) FROM handovers').fetchone()[0]

    def history(self, limit=30, before=None):
        if not 1 <= limit <= 100 or (before is not None and before < 1):
            raise ValueError('invalid_history_window')
        query = f'SELECT {self.HEAD} FROM handovers'
        args = ()
        if before is not None:
            query += ' WHERE version < ?'
            args = (before,)
        query += ' ORDER BY version DESC LIMIT ?'
        with self.connection() as database:
            rows = database.execute(query, (*args, limit)).fetchall()
        return [_entry(row).present() for row in rows]

    def read(self, version):
        with self.connection() as database:
            row = database.execute(f'SELECT {self.HEAD}, body FROM handovers WHERE version = ?', (version,)).fetchone()
        if row is None:
            return None
        import json
        metadata = dict(row)
        body = json.loads(metadata.pop('body'))
        return {'release': _entry(metadata).present(), 'plan': body}


def _entry(row):
    from .contracts import HandoverEntry
    return HandoverEntry(version=row['version'], document=row['document'], issued_at=row['issued_at'], operator=row['operator'],
                         budget=row['budget'], shift_count=row['shift_count'], as_of=row['as_of'])
