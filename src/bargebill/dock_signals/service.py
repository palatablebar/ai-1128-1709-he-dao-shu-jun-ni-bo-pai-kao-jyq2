from collections import Counter

from .contracts import BargeManifestFeatureVector, BargeManifestFeatureReference
from .scaling import fit_barge_manifest_scales, barge_manifest_clip_scaled
from .indicators import DERIVED_SIGNALS, derived_profile
from ..settings import SIGNALS, COHORTS


def fit_barge_manifest_reference(barge_manifests) -> BargeManifestFeatureReference:
    rows = tuple(barge_manifests)
    if len(rows) < 12:
        raise ValueError('too_few_training_tickets')
    names = tuple(signal[0] for signal in SIGNALS)
    out = (*names, *(f'missing:{name}' for name in names),
           *(item[0] for item in DERIVED_SIGNALS),
           *(f'cohort:{name}' for name in COHORTS))
    return BargeManifestFeatureReference(fit_barge_manifest_scales(rows), dict(Counter(r.hull_class for r in rows)), out)


def describe_dock_stay_estimate_inputs(barge_manifest_reference: BargeManifestFeatureReference):
    return {
        'cohort_support': barge_manifest_reference.support,
        'feature_order': barge_manifest_reference.names,
        'training_bounds': {
            name: {'center': stats.center, 'scale': stats.span, 'p05': stats.lower,
                   'p95': stats.upper, 'nonmissing': stats.nonmissing}
            for (name, *_), stats in zip(SIGNALS, barge_manifest_reference.barge_manifest_scales, strict=True)
        },
    }


def encode_barge_manifest(barge_manifest_reference: BargeManifestFeatureReference, barge_manifest, replacement=None):
    values = list(barge_manifest.values)
    if replacement is not None:
        index, value = replacement
        values[index] = value
    normalized = []
    missing = []
    beyond = []
    barge_manifest_missing_flags = []
    for item, scale, (name, *_) in zip(values, barge_manifest_reference.barge_manifest_scales, SIGNALS, strict=True):
        if item is None:
            missing.append(name)
            normalized.append(0.0)
            barge_manifest_missing_flags.append(1.0)
        else:
            normalized.append(barge_manifest_clip_scaled(scale.position(item)))
            barge_manifest_missing_flags.append(0.0)
            if not scale.covers(item):
                beyond.append(name)
    interactions = [trace['feature'] for trace in derived_profile(barge_manifest_reference.barge_manifest_scales, values)]
    known = barge_manifest.hull_class in barge_manifest_reference.support
    cohort_encoding = [float(known and barge_manifest.hull_class == name) for name in COHORTS]
    return BargeManifestFeatureVector(tuple([*normalized, *barge_manifest_missing_flags, *interactions, *cohort_encoding]), tuple(missing), tuple(beyond), known,
                    barge_manifest_reference.support.get(barge_manifest.hull_class, 0))


def drift_report(dock_stay_estimate_training, active_barge_manifests):
    from .drift import population
    return population((pair.barge_manifest for pair in dock_stay_estimate_training), active_barge_manifests)


def dispersion_report(barge_manifest_population):
    from .dispersion import target_spread
    labels = {pair.barge_manifest.hull_class for pair in barge_manifest_population.dock_stay_estimate_training}
    spread = target_spread(barge_manifest_population.dock_stay_estimate_training)
    return {'support': len(barge_manifest_population.dock_stay_estimate_training), 'total_groups': len(labels),
            'groups': {name: {'value': value, 'supported': name in labels} for name, value in sorted(spread.items())}}


def explain_indicators(barge_manifest_reference, barge_manifest):
    return derived_profile(barge_manifest_reference.barge_manifest_scales, barge_manifest.values)
