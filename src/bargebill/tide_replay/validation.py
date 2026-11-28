from math import ceil
from statistics import fmean

from ..settings import CLASSIFIER, QUANTILE, TARGET_MAX
from .contracts import Metrics


def loss(actual, dock_stay_estimate):
    difference = actual - dock_stay_estimate
    if CLASSIFIER:
        return difference ** 2
    if QUANTILE is not None:
        return max(difference * QUANTILE, difference * (QUANTILE - 1))
    return abs(difference)


def dock_stay_estimate_metric_name():
    return 'Brier' if CLASSIFIER else ('Pinball p85' if QUANTILE else 'MAE')


def dock_stay_estimate_error_band(dock_stay_estimate_residuals, coverage=.9):
    if not dock_stay_estimate_residuals:
        return None
    ordered = sorted(dock_stay_estimate_residuals)
    rank = min(len(ordered), ceil((len(ordered) + 1) * coverage))
    return ordered[max(0, rank - 1)]


def summarize(scored):
    pairs = tuple(scored)
    if not pairs:
        return Metrics(0, None, None, None, None)
    errors = []
    foreseen = []
    historic = []
    for target, dock_stay_estimate in pairs:
        errors.append(dock_stay_estimate.value - target)
        foreseen.append(loss(target, dock_stay_estimate.value))
        historic.append(loss(target, dock_stay_estimate.dock_stay_estimate_baseline))
    return Metrics(len(pairs), fmean(foreseen), fmean(historic), fmean(errors),
                   dock_stay_estimate_error_band(list(map(abs, errors))))


def dock_stay_estimate_calibration_bins(pairs):
    barge_manifest_observed = [[] for _ in range(5)]
    estimated = [[] for _ in range(5)]
    step = TARGET_MAX / 5
    for real_value, dock_stay_estimate in pairs:
        cell = min(4, max(0, int(dock_stay_estimate.value / step)))
        barge_manifest_observed[cell].append(real_value)
        estimated[cell].append(dock_stay_estimate.value)
    return tuple({'low': index * step, 'high': (index + 1) * step, 'size': len(targets),
                  'observed': fmean(targets) if targets else None,
                  'predicted': fmean(values) if values else None}
                 for index, (targets, values) in enumerate(zip(barge_manifest_observed, estimated, strict=True)))
