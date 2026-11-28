import json
from datetime import datetime, timezone

from .contracts import PublishError, MooringRegisterEntry, StalePlan
from .export import canonical, digest
from .storage import MooringRegister, version

HEAD = 'version, document, issued_at, operator, budget, item_count'


def active_barge_manifests(mooring_register: MooringRegister):
    with mooring_register.connection() as database:
        return version(database)


def mooring_register_history(mooring_register: MooringRegister, limit=30, before=None):
    if not 1 <= limit <= 100 or (before is not None and before < 1):
        raise PublishError('invalid_history_window')
    with mooring_register.connection() as database:
        if before is None:
            rows = database.execute(f'SELECT {HEAD} FROM releases ORDER BY version DESC LIMIT ?', (limit,)).fetchall()
        else:
            rows = database.execute(f'SELECT {HEAD} FROM releases WHERE version < ? ORDER BY version DESC LIMIT ?',
                                    (before, limit)).fetchall()
    return [MooringRegisterEntry(**dict(record)).present() for record in rows]


def read_mooring_register(mooring_register: MooringRegister, requested):
    with mooring_register.connection() as database:
        row = database.execute(f'SELECT {HEAD}, body FROM releases WHERE version = ?', (requested,)).fetchone()
    if row is None:
        return None
    metadata = dict(row)
    document = json.loads(metadata.pop('body'))
    return {'release': MooringRegisterEntry(**metadata).present(), 'plan': document}


def sign_tidal_berth_sheet(mooring_register: MooringRegister, tidal_berth_sheet, claimed_digest, expected_version, operator):
    operator = operator.strip()
    if not operator or len(operator) > 40 or not operator.isprintable():
        raise PublishError('invalid_operator')
    fingerprint = digest(tidal_berth_sheet)
    if claimed_digest != fingerprint:
        raise StalePlan('plan_changed')
    scheduled = sum(row['status'] == 'scheduled' for row in tidal_berth_sheet['rows'])
    if scheduled == 0:
        raise PublishError('nothing_to_publish')
    body = canonical(tidal_berth_sheet)
    with mooring_register.transaction() as database:
        existing = database.execute(f'SELECT {HEAD} FROM releases WHERE document = ?', (fingerprint,)).fetchone()
        if existing:
            return MooringRegisterEntry(**dict(existing), replay=True).present()
        latest = version(database)
        if latest != expected_version:
            raise StalePlan('register_changed')
        mooring_register_entry = MooringRegisterEntry(latest + 1, fingerprint, datetime.now(timezone.utc).isoformat(), operator, tidal_berth_sheet['budget'], scheduled)
        database.execute(f'INSERT INTO releases ({HEAD}, body) VALUES (?, ?, ?, ?, ?, ?, ?)',
                         (mooring_register_entry.version, mooring_register_entry.document, mooring_register_entry.issued_at, mooring_register_entry.operator,
                          mooring_register_entry.budget, mooring_register_entry.item_count, body))
    return mooring_register_entry.present()


def compare_mooring_register_entries(mooring_register, left_version, right_version):
    from .export import compare_plans
    left, right = read_mooring_register(mooring_register, left_version), read_mooring_register(mooring_register, right_version)
    if left is None or right is None:
        return None
    return {'from': left['release'], 'to': right['release'], 'changed': compare_plans(left['plan'], right['plan'])}


def summarize_mooring_register(mooring_register, version_number):
    from .export import mooring_register_signed_summary
    data = read_mooring_register(mooring_register, version_number)
    return None if data is None else mooring_register_signed_summary(data['release'], data['plan'])
