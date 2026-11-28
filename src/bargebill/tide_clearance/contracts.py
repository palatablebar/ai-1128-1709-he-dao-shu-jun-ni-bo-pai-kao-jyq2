from dataclasses import dataclass
from datetime import datetime, timedelta

from ..barge_manifests.contracts import BargeManifest, BerthingReceipt


@dataclass(frozen=True, slots=True)
class ManifestCorrectionWindow:
    tide_clearance_holdout_start: datetime
    tide_clearance_holdout_end: datetime
    manifest_correction_frozen_at: datetime
    embargo_hours: int

    def __post_init__(self):
        dates = (self.tide_clearance_holdout_start, self.tide_clearance_holdout_end, self.manifest_correction_frozen_at)
        if any(point.utcoffset() is None for point in dates):
            raise ValueError('window_timezone_required')
        if not self.tide_clearance_holdout_start < self.tide_clearance_holdout_end <= self.manifest_correction_frozen_at or self.embargo_hours < 0:
            raise ValueError('window_order')

    @property
    def dock_stay_estimate_fit_end(self):
        return self.tide_clearance_holdout_start - timedelta(hours=self.embargo_hours)


@dataclass(frozen=True, slots=True)
class BargeManifestEvidence:
    barge_manifest: BargeManifest
    berthing_receipt: BerthingReceipt

    @property
    def target(self):
        return self.berthing_receipt.value


@dataclass(frozen=True, slots=True)
class BargeManifestWindowedPopulation:
    dock_stay_estimate_training: tuple[BargeManifestEvidence, ...]
    tide_clearance_holdout: tuple[BargeManifestEvidence, ...]
    active_barge_manifests: tuple[BargeManifest, ...]
    excluded: dict[str, int]
    manifest_correction_window: ManifestCorrectionWindow

    def counts(self):
        return {
            'training': len(self.dock_stay_estimate_training), 'holdout': len(self.tide_clearance_holdout),
            'current': len(self.active_barge_manifests), 'excluded': dict(sorted(self.excluded.items())),
        }
