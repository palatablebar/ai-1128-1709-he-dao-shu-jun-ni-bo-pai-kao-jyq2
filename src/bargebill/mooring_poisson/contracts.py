from dataclasses import dataclass

from ..dock_signals.contracts import BargeManifestFeatureVector, BargeManifestFeatureReference


@dataclass(frozen=True, slots=True)
class DockStayEstimate:
    key: str
    value: float
    dock_stay_estimate_baseline: float
    feature_evidence: BargeManifestFeatureVector
    effects: tuple[tuple[str, float], ...]

    def display(self):
        return {
            'estimate': round(self.value, 4), 'baseline': round(self.dock_stay_estimate_baseline, 4),
            'effects': [{'signal': name, 'delta': round(value, 4)} for name, value in self.effects],
            **self.feature_evidence.evidence(),
        }


@dataclass(frozen=True, slots=True)
class DockStayEstimateFit:
    dock_stay_estimate_estimator: object
    barge_manifest_reference: BargeManifestFeatureReference
    pooled: float
    dock_stay_estimate_group_reference: dict[str, float]
    dock_stay_estimate_training_size: int

    def baseline_for(self, hull_class):
        return self.dock_stay_estimate_group_reference.get(hull_class, self.pooled)


def names(barge_manifests):
    return tuple(signal[0] for signal in SIGNALS)
