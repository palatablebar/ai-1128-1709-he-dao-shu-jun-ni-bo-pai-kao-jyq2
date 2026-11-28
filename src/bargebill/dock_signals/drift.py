from bisect import bisect_right
from math import log

from .scaling import barge_manifest_percentile
from ..settings import SIGNALS


def barge_manifest_cutpoints(values):
    valid = [item for item in values if item is not None]
    if not valid:
        return ()
    return tuple(sorted({barge_manifest_percentile(valid, mark) for mark in (.1, .25, .5, .75, .9)}))


def barge_manifest_histogram(points, data):
    cells = [0] * (2 + len(points))
    for value in data:
        index = len(cells) - 1 if value is None else bisect_right(points, value)
        cells[index] += 1
    return cells


def barge_manifest_population_distance(barge_manifest_reference, active_barge_manifests):
    if len(barge_manifest_reference) != len(active_barge_manifests) or not barge_manifest_reference:
        raise ValueError('incompatible_distribution_buckets')
    if min(barge_manifest_reference) < 0 or min(active_barge_manifests) < 0:
        raise ValueError('negative_bucket_count')
    if not sum(active_barge_manifests) or not sum(barge_manifest_reference):
        return None
    before = sum(barge_manifest_reference) + .5 * len(barge_manifest_reference)
    after = sum(active_barge_manifests) + .5 * len(active_barge_manifests)
    total = 0.0
    for expected, result in zip(barge_manifest_reference, active_barge_manifests, strict=True):
        old_share, new_share = (expected + .5) / before, (result + .5) / after
        total += (new_share - old_share) * log(new_share / old_share)
    return total


def population(dock_stay_estimate_training, active_barge_manifests):
    earlier, now = tuple(dock_stay_estimate_training), tuple(active_barge_manifests)
    result = []
    for column, descriptor in enumerate(SIGNALS):
        before = [item.values[column] for item in earlier]
        after = [item.values[column] for item in now]
        points = barge_manifest_cutpoints(before)
        expected = barge_manifest_histogram(points, before)
        barge_manifest_observed = barge_manifest_histogram(points, after)
        psi = barge_manifest_population_distance(expected, barge_manifest_observed)
        stable = len(earlier) >= 24 and len(now) >= 12
        result.append({'signal': descriptor[0], 'label': descriptor[1], 'breakpoints': points,
                       'reference': expected, 'current': barge_manifest_observed, 'psi': round(psi, 5) if psi is not None else None,
                       'state': 'low_support' if not stable else ('review' if psi is not None and psi >= .25 else 'ok'),
                       'missing_then': expected[-1], 'missing_now': barge_manifest_observed[-1]})
    return result
