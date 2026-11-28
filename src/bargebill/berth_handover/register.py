"""交接单签发：幂等重试、版本栅栏与迟到进度隔离。"""
import json
from datetime import datetime, timezone

from .contracts import HandoverEntry
from .storage import HandoverRegister, ProgressBook, _instant
from ..berth_register.contracts import PublishError, StalePlan
from ..berth_register.export import canonical, digest


def handover_document(payload):
    return digest(payload)


def _operator(text):
    operator = (text or '').strip()
    if not operator or len(operator) > 40 or not operator.isprintable():
        raise PublishError('invalid_operator')
    return operator


def _reject_empty(payload):
    if not any(row['status'] in ('scheduled', 'continuing') for row in payload['rows']):
        raise PublishError('nothing_to_publish')


def sign_handover(register: HandoverRegister, progress_book: ProgressBook, payload, claimed_digest, expected_version, operator,
                  as_of=None, issued_at=None):
    """签发一份交接单。

    - 同一内容重试返回原版本，不重复入账。
    - 旧台账版本或内容被改写时拒绝。
    - 签发时刻已固化为 as_of；此后才收到的进度不进这份单。
    """
    operator = _operator(operator)
    fingerprint = digest(payload)
    if claimed_digest != fingerprint:
        raise StalePlan('plan_changed')
    _reject_empty(payload)
    as_of = payload['as_of'] if as_of is None else as_of
    as_of_text = as_of if isinstance(as_of, str) else as_of.isoformat()
    issued_at = issued_at or datetime.now(timezone.utc).isoformat()
    body = canonical(payload)
    with register.transaction() as database:
        existing = database.execute(f'SELECT {HandoverRegister.HEAD} FROM handovers WHERE document = ?', (fingerprint,)).fetchone()
        if existing:
            return {**_entry(existing).present(), 'replay': True}
        latest = database.execute('SELECT COALESCE(MAX(version), 0) FROM handovers').fetchone()[0]
        if latest != expected_version:
            raise StalePlan('register_changed')
        entry = HandoverEntry(latest + 1, fingerprint, issued_at, operator, payload['budget'], len(payload['shifts']), as_of_text)
        database.execute(f'INSERT INTO handovers ({HandoverRegister.HEAD}, body) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                         (entry.version, entry.document, entry.issued_at, entry.operator, entry.budget, entry.shift_count, entry.as_of, body))
    return entry.present()


def handover_occupancy(register: HandoverRegister, version):
    data = register.read(version)
    if data is None:
        return None
    plan = data['plan']
    return {'version': version, 'shifts': plan['shifts'], 'audit': plan['audit'], 'replan': plan['replan'],
            'as_of': plan['as_of'], 'stale_progress': plan.get('stale_progress', [])}


def progress_after(progress_book: ProgressBook, as_of):
    """交接单签发后才收到的登记，只能写入后续版本。"""
    return late_progress_summary(progress_book.load(), as_of)


def late_progress_summary(records, issued_as_of):
    """给交接单回读用：列出签发之后才到达、不得改写本单的登记。"""
    moment = _instant(issued_as_of)
    return [{'key': record.key, 'received_at': record.received_at.isoformat(), 'state': record.state,
             'remaining_slots': record.remaining_slots} for record in records if record.received_at > moment]


def _entry(row):
    return HandoverEntry(version=row['version'], document=row['document'], issued_at=row['issued_at'], operator=row['operator'],
                         budget=row['budget'], shift_count=row['shift_count'], as_of=row['as_of'])
