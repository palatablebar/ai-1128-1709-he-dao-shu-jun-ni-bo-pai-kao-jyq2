from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class BargeManifest:
    key: str
    manifest_revision: int
    wharf_sector: str
    hull_class: str
    declared_at: datetime
    port_received: datetime
    sail_tide_limit: datetime
    values: tuple[float | None, ...]
    shift_slots: int
    dredge_rank: int
    water_gauge_pending: bool
    navigator_signed: bool
    harbour_shift: str

    @property
    def barge_manifest_identity(self) -> tuple[str, int]:
        return self.key, self.manifest_revision


@dataclass(frozen=True, slots=True)
class BerthingReceipt:
    key: str
    manifest_revision: int
    berthing_receipt_confirmed_at: datetime
    port_received: datetime
    value: float


@dataclass(frozen=True, slots=True)
class BargeManifestRejection:
    line: int
    key: str
    reason: str


@dataclass(frozen=True, slots=True)
class BargeManifestIntake:
    records: tuple[BargeManifest, ...]
    barge_manifest_rejections: tuple[BargeManifestRejection, ...]
    barge_manifest_retries: int = 0
