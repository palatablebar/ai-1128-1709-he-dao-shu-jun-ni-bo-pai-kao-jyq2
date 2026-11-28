from collections import defaultdict

from ..mooring_poisson.service import estimate_barge_manifest_batch
from ..settings import COHORTS, TARGET_MAX, MIN_GROUP, CLASSIFIER
from .contracts import TideClearanceReport, TideClearance
from .validation import dock_stay_estimate_calibration_bins, dock_stay_estimate_metric_name, summarize


def replay_tidal_berth_sheet(dock_stay_estimate_fit, tide_clearance_holdout):
    estimates = estimate_barge_manifest_batch(dock_stay_estimate_fit, (example.barge_manifest for example in tide_clearance_holdout))
    all_pairs = []
    groups = defaultdict(list)
    for example, dock_stay_estimate in zip(tide_clearance_holdout, estimates, strict=True):
        actual_estimate = (example.target, dock_stay_estimate)
        all_pairs.append(actual_estimate)
        groups[example.barge_manifest.hull_class].append(actual_estimate)
    combined = summarize(all_pairs)
    acceptable = combined.count >= 16 and combined.dock_stay_estimate_error <= combined.dock_stay_estimate_baseline_error * 1.05
    reason = ('backcheck_ok' if acceptable else 'holdout_too_small' if combined.count < 16
              else 'baseline_better')
    if acceptable and CLASSIFIER and len({actual for actual, _ in all_pairs}) < 2:
        acceptable, reason = False, 'holdout_single_class'
    return TideClearanceReport(combined, {group: summarize(groups[group]) for group in COHORTS},
                     dock_stay_estimate_calibration_bins(all_pairs), acceptable, reason, dock_stay_estimate_metric_name())


def review_dock_stay_estimate(barge_manifest, dock_stay_estimate, tide_clearance_report):
    evidence = dock_stay_estimate.feature_evidence
    group = tide_clearance_report.groups.get(barge_manifest.hull_class)
    reason = None
    requires_review = False
    if not evidence.dock_stay_estimate_known_group or evidence.dock_stay_estimate_group_support < MIN_GROUP:
        reason, requires_review = 'unknown_or_sparse_cohort', True
    elif len(evidence.missing) >= 2:
        reason, requires_review = 'insufficient_readings', True
    elif len(evidence.dock_stay_estimate_out_of_reference) >= 2:
        reason, requires_review = 'outlying_signals', True
    elif not tide_clearance_report.usable:
        reason = tide_clearance_report.reason
    elif group.count >= MIN_GROUP and group.dock_stay_estimate_error > group.dock_stay_estimate_baseline_error * 1.25:
        reason = 'local_baseline_better'
    chosen = dock_stay_estimate.dock_stay_estimate_baseline if reason else dock_stay_estimate.value
    band = group.dock_stay_estimate_error_width if group and group.count >= MIN_GROUP else tide_clearance_report.overall.dock_stay_estimate_error_width
    width = band if band is not None else TARGET_MAX
    lower, upper = max(0.0, chosen - width), min(TARGET_MAX, chosen + width)
    # Staying two extra half-hour units affects berth allocation even
    # after rounding. The upper planning risk is kept in whole time slots.
    dock_stay_estimate_exposure = min(TARGET_MAX, int(upper) + (upper % 1 != 0))
    return TideClearance(chosen, lower, upper, reason, requires_review, dock_stay_estimate_exposure)


def tide_clearance_register(barge_manifests, dock_stay_estimates, tide_clearance_report):
    result = defaultdict(lambda: {'tickets': 0, 'manual': 0, 'fallback': 0, 'flags': {}})
    for row in barge_manifests:
        decision = review_dock_stay_estimate(row, dock_stay_estimates[row.key], tide_clearance_report)
        group = result[row.hull_class]
        group['tickets'] += 1
        if decision.requires_review:
            group['manual'] += 1
        if decision.fallback is not None:
            group['fallback'] += 1
            group['flags'][decision.fallback] = group['flags'].get(decision.fallback, 0) + 1
    return dict(result)


def mooring_register_eligibility(tide_clearance_report):
    reasons = []
    if not tide_clearance_report.usable:
        reasons.append(tide_clearance_report.reason)
    if tide_clearance_report.overall.count < 16:
        reasons.append('holdout_under_sixteen')
    if tide_clearance_report.overall.dock_stay_estimate_error > tide_clearance_report.overall.dock_stay_estimate_baseline_error:
        reasons.append('model_worse_than_historical_baseline')
    if any(group.count < MIN_GROUP for group in tide_clearance_report.groups.values()):
        reasons.append('cohort_support_incomplete')
    return {'blocked': bool(reasons), 'reasons': reasons, 'metric': tide_clearance_report.metric,
            'count': tide_clearance_report.overall.count, 'model_loss': tide_clearance_report.overall.dock_stay_estimate_error,
            'baseline_loss': tide_clearance_report.overall.dock_stay_estimate_baseline_error}
