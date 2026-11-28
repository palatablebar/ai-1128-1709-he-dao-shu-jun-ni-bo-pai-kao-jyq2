from collections import defaultdict
from math import fsum

from .service import estimate_barge_manifest_batch


def group_effect(dock_stay_estimate_fit, barge_manifests, chosen):
    rows = tuple(barge_manifests)
    if len(rows) < 4:
        raise ValueError('too_few_spot_rows')
    estimates = estimate_barge_manifest_batch(dock_stay_estimate_fit, (row for row in rows))
    buckets = defaultdict(list)
    for row, estimate in zip(rows, estimates, strict=True):
        buckets[row.hull_class].append(estimate.value - estimate.dock_stay_estimate_baseline)
    result = []
    for hull_class in sorted(buckets):
        values = buckets[hull_class]
        result.append({'cohort': hull_class, 'rows': len(values), 'mean_shift': round(fsum(values) / len(values), 5)})
    ordered = {entry['cohort']: entry for entry in result}
    if chosen not in ordered:
        raise ValueError('unknown_spot_group')
    return {'chosen': chosen, 'groups': result, 'completed': ordered[chosen]['rows'] >= 2}
