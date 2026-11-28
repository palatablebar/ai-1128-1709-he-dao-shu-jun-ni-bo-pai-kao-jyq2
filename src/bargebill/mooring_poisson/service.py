from collections import defaultdict
from math import isfinite
from statistics import fmean, median

import numpy as np

from ..dock_signals.service import encode_barge_manifest, fit_barge_manifest_reference
from ..settings import CLASSIFIER, SIGNALS, TARGET_MAX
from .contracts import DockStayEstimateFit, DockStayEstimate
from .estimator import fit_dock_stay_estimate_estimator


def historical_reference(berthing_receipt_outcomes):
    return fmean(berthing_receipt_outcomes)


def fit(barge_manifest_history):
    pairs = tuple(barge_manifest_history)
    if len(pairs) < 24:
        raise ValueError('insufficient_fit_history')
    barge_manifest_reference = fit_barge_manifest_reference(pair.barge_manifest for pair in pairs)
    berthing_receipt_outcomes = [pair.target for pair in pairs]
    if CLASSIFIER and len(set(berthing_receipt_outcomes)) < 2:
        raise ValueError('single_class_history')
    if not all(isfinite(value) and 0 <= value <= TARGET_MAX for value in berthing_receipt_outcomes):
        raise ValueError('outcome_outside_target')
    pooled = historical_reference(berthing_receipt_outcomes)
    grouped = defaultdict(list)
    for pair in pairs:
        grouped[pair.barge_manifest.hull_class].append(pair.target)
    baselines = {group: (historical_reference(values) * len(values) + 6 * pooled) / (len(values) + 6)
                 for group, values in grouped.items()}
    matrix = np.asarray([encode_barge_manifest(barge_manifest_reference, pair.barge_manifest).vector for pair in pairs], dtype=float)
    dock_stay_estimate_model = fit_dock_stay_estimate_estimator(matrix, np.asarray(berthing_receipt_outcomes))
    return DockStayEstimateFit(dock_stay_estimate_model, barge_manifest_reference, pooled, baselines, len(pairs))


def bulk(dock_stay_estimate_fit, entries):
    array = np.asarray(entries, dtype=float)
    dock_stay_estimate = dock_stay_estimate_fit.dock_stay_estimate_estimator.predict_proba(array)[:, 1] if CLASSIFIER else dock_stay_estimate_fit.dock_stay_estimate_estimator.predict(array)
    return np.clip(dock_stay_estimate, 0, TARGET_MAX).tolist()


def estimate_barge_manifest(dock_stay_estimate_fit, barge_manifest, attribution=False):
    actual = encode_barge_manifest(dock_stay_estimate_fit.barge_manifest_reference, barge_manifest)
    variants = [actual.vector]
    if attribution:
        for index, scale in enumerate(dock_stay_estimate_fit.barge_manifest_reference.barge_manifest_scales):
            variants.append(encode_barge_manifest(dock_stay_estimate_fit.barge_manifest_reference, barge_manifest, (index, scale.center)).vector)
    predicted, *counterfactual = bulk(dock_stay_estimate_fit, variants)
    if not isfinite(predicted):
        raise ValueError('nonfinite_prediction')
    differences = [(signal[1], predicted - result) for signal, result in zip(SIGNALS, counterfactual)]
    ordered = tuple(sorted(differences, key=lambda item: (-abs(item[1]), item[0])))
    return DockStayEstimate(barge_manifest.key, predicted, dock_stay_estimate_fit.baseline_for(barge_manifest.hull_class), actual, ordered)


def estimate_barge_manifest_batch(dock_stay_estimate_fit, barge_manifests):
    rows = tuple(barge_manifests)
    if not rows:
        return ()
    encodings = [encode_barge_manifest(dock_stay_estimate_fit.barge_manifest_reference, barge_manifest) for barge_manifest in rows]
    values = bulk(dock_stay_estimate_fit, [item.vector for item in encodings])
    return tuple(DockStayEstimate(row.key, value, dock_stay_estimate_fit.baseline_for(row.hull_class), barge_manifest_vector, ())
                 for row, value, barge_manifest_vector in zip(rows, values, encodings, strict=True))


def dock_stay_estimate_sensitivity(dock_stay_estimate_fit, barge_manifest, fractions=(.1, .25)):
    from .sensitivity import signed_perturbations, summarize_perturbation
    base = estimate_barge_manifest(dock_stay_estimate_fit, barge_manifest).value
    result = []
    for field, barge_manifest_observed, raw_probes, probes in signed_perturbations(barge_manifest, dock_stay_estimate_fit.barge_manifest_reference, fractions):
        variations = estimate_barge_manifest_batch(dock_stay_estimate_fit, probes)
        result.append({'signal': field, **summarize_perturbation(base, variations, raw_probes, fractions, barge_manifest_observed)})
    return {'key': barge_manifest.key, 'base': base, 'signals': result}


def spot_effect(dock_stay_estimate_fit, barge_manifests, chosen):
    from .spotcheck import group_effect
    return group_effect(dock_stay_estimate_fit, barge_manifests, chosen)


def worst_cases(dock_stay_estimate_fit, tide_clearance_holdout, limit=6):
    if not 1 <= limit <= 20:
        raise ValueError('invalid_failure_limit')
    rows = []
    for pair in tide_clearance_holdout:
        result = estimate_barge_manifest(dock_stay_estimate_fit, pair.barge_manifest)
        error = abs(result.value - pair.target)
        dock_stay_estimate_baseline = abs(result.dock_stay_estimate_baseline - pair.target)
        if error > dock_stay_estimate_baseline:
            rows.append({'key': pair.barge_manifest.key, 'cohort': pair.barge_manifest.hull_class,
                         'estimate': round(result.value, 3), 'baseline': round(result.dock_stay_estimate_baseline, 3),
                         'residual': round(result.value - pair.target, 3), 'miss': round(error, 3)})
    return sorted(rows, key=lambda row: (-row['miss'], row['key']))[:limit]
