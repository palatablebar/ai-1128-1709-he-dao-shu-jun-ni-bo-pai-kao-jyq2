"""班中进度与交接单的稳定数据对象。"""
from dataclasses import dataclass
from datetime import datetime
from math import isfinite

from ..settings import HANDOVER_STATES, PROGRESS_STATES


def _aware(moment: datetime) -> bool:
    return moment.utcoffset() is not None


@dataclass(frozen=True, slots=True)
class ShiftProgress:
    """当班登记：缩班、卸载进度或完工。"""

    key: str
    manifest_revision: int
    berth: str
    original_slots: int
    unloaded_m3: float | None
    remaining_slots: int | None
    state: str
    observed_at: datetime
    received_at: datetime
    operator: str
    sequence: int = 0

    def __post_init__(self):
        if not self.key or len(self.key) > 48 or any(c in self.key for c in '\r\n\t'):
            raise ValueError('invalid_progress_key')
        if not self.berth or len(self.berth) > 32:
            raise ValueError('invalid_berth')
        if not 1 <= self.manifest_revision <= 999:
            raise ValueError('invalid_revision')
        if not 1 <= self.original_slots <= 24:
            raise ValueError('invalid_original_slots')
        if self.state == 'completed':
            if self.remaining_slots not in (None, 0):
                raise ValueError('invalid_completion_remainder')
        elif self.remaining_slots is not None and not 1 <= self.remaining_slots < self.original_slots + 1:
            raise ValueError('invalid_reduction')
        if self.state not in PROGRESS_STATES:
            raise ValueError('invalid_progress_state')
        if not _aware(self.observed_at) or not _aware(self.received_at):
            raise ValueError('progress_timezone_required')
        if self.received_at < self.observed_at:
            raise ValueError('progress_received_before_observed')
        if self.unloaded_m3 is not None:
            if not isfinite(self.unloaded_m3) or self.unloaded_m3 < 0:
                raise ValueError('invalid_unloaded_volume')
        if not self.operator.strip() or len(self.operator) > 40 or not self.operator.isprintable():
            raise ValueError('invalid_operator')

    @property
    def missing_reading(self) -> bool:
        return self.state == 'working' and self.unloaded_m3 is None

    @property
    def demanded_slots(self) -> int:
        if self.state == 'completed':
            return 0
        if self.remaining_slots is not None:
            return self.remaining_slots
        return self.original_slots


@dataclass(frozen=True, slots=True)
class ProgressSnapshot:
    """某一时点看到的当班进度；晚到记录不进入较早时点。"""

    key: str
    manifest_revision: int
    berth: str
    original_slots: int
    unloaded_m3: float | None
    remaining_slots: int | None
    state: str
    observed_at: datetime
    received_at: datetime
    sequence: int

    @classmethod
    def from_progress(cls, record: ShiftProgress):
        return cls(record.key, record.manifest_revision, record.berth, record.original_slots, record.unloaded_m3,
                   record.remaining_slots, record.state, record.observed_at, record.received_at, record.sequence)

    @property
    def missing_progress(self) -> bool:
        return self.state == 'working' and self.unloaded_m3 is None

    @property
    def completed(self) -> bool:
        return self.state == 'completed'

    def evidence(self):
        return {'berth': self.berth, 'original_slots': self.original_slots, 'unloaded_m3': self.unloaded_m3,
                'remaining_slots': self.remaining_slots, 'state': self.state,
                'observed_at': self.observed_at.isoformat(), 'received_at': self.received_at.isoformat()}


def resolve_progress(records, as_of: datetime):
    """按接收时点取每艘船当时可见的最新登记。"""
    visible = {}
    for record in records:
        if record.received_at > as_of:
            continue
        previous = visible.get(record.key)
        if previous is None or (record.observed_at, record.received_at, record.sequence) >= (
                previous.observed_at, previous.received_at, previous.sequence):
            visible[record.key] = record
    return {key: ProgressSnapshot.from_progress(record) for key, record in sorted(visible.items())}


def late_progress(records, as_of: datetime, keys=None):
    """交接单签发后才收到的登记，只能进入后续版本。"""
    return tuple(record for record in records
                 if record.received_at > as_of and (keys is None or record.key in keys))


@dataclass(frozen=True, slots=True)
class RemainingStay:
    """剩余占泊预测，结合模型估值、同类实绩与当班已卸量。"""

    key: str
    total_half_hours: float
    cohort_actual_half_hours: float
    declared_m3: float | None
    unloaded_m3: float | None
    remaining_fraction: float
    remaining_half_hours: float
    remaining_slots: int
    uses_progress: bool
    basis: str
    progress_missing: bool = False

    def evidence(self):
        return {
            'total_half_hours': round(self.total_half_hours, 4),
            'cohort_actual_half_hours': round(self.cohort_actual_half_hours, 4),
            'declared_m3': None if self.declared_m3 is None else round(self.declared_m3, 3),
            'unloaded_m3': None if self.unloaded_m3 is None else round(self.unloaded_m3, 3),
            'remaining_fraction': round(self.remaining_fraction, 5),
            'remaining_half_hours': round(self.remaining_half_hours, 4),
            'remaining_slots': self.remaining_slots,
            'uses_progress': self.uses_progress,
            'basis': self.basis,
            'progress_missing': self.progress_missing,
        }


@dataclass(frozen=True, slots=True)
class HandoverEntry:
    version: int
    document: str
    issued_at: str
    operator: str
    budget: int
    shift_count: int
    as_of: str

    def present(self):
        return {'version': self.version, 'document': self.document, 'issued_at': self.issued_at,
                'operator': self.operator, 'budget': self.budget, 'shift_count': self.shift_count, 'as_of': self.as_of}


@dataclass(frozen=True, slots=True)
class HandoverShift:
    ordinal: int
    label: str
    starts_at: datetime
    budget: int


@dataclass(frozen=True, slots=True)
class HandoverLine:
    key: str
    area: str
    cohort: str
    revision: int
    status: str
    reason: str
    demand: int
    berth: str | None
    original_berth: str | None
    original_shift: int | None
    assigned_shift: int | None
    total_forecast: float
    remaining_half_hours: float
    costs: tuple[int, int, int]
    rule: str
    remaining_hours: float
    tide_critical: bool
    started: bool
    progress_missing: bool
    early_release_blocked: bool
    reduction: int
    spills_into: tuple[int, ...]
    basis: dict
    evidence: dict

    def __post_init__(self):
        if self.status not in HANDOVER_STATES:
            raise ValueError('invalid_handover_status')

    # 交接单行保留业务键、修订与去向，便于进度登记回填。
    def present(self):
        return {
            'key': self.key, 'area': self.area, 'cohort': self.cohort, 'revision': self.revision,
            'status': self.status, 'reason': self.reason,
            'demand': self.demand, 'berth': self.berth, 'original_berth': self.original_berth, 'original_shift': self.original_shift,
            'assigned_shift': self.assigned_shift, 'total_forecast': round(self.total_forecast, 4),
            'forecast': round(self.remaining_half_hours, 4), 'remaining_half_hours': round(self.remaining_half_hours, 4),
            'costs': list(self.costs), 'rule': self.rule, 'remaining_hours': round(self.remaining_hours, 4),
            'tide_critical': self.tide_critical, 'started': self.started, 'progress_missing': self.progress_missing,
            'early_release_blocked': self.early_release_blocked, 'reduction': self.reduction,
            'spills_into': list(self.spills_into), 'basis': self.basis, 'evidence': self.evidence,
        }
