"""剩余占泊估值：模型估值 + 同类实绩 + 当班已卸量。"""
from math import ceil
from statistics import median

from .contracts import ProgressSnapshot, RemainingStay
from ..settings import HALF_HOURS_PER_SLOT

COHORT_PRIOR_ROWS = 8


def cohort_actual_half_hours(barge_manifest_population):
    """同类实绩：只用已成熟的训练回执，不以回验窗读数反推。"""
    grouped = {}
    for pair in barge_manifest_population.dock_stay_estimate_training:
        grouped.setdefault(pair.barge_manifest.hull_class, []).append(pair.target)
    return {cohort: median(values) for cohort, values in grouped.items()}, {cohort: len(values) for cohort, values in grouped.items()}


def blend_total_half_hours(total_forecast, cohort_median, cohort_support):
    """模型估值与同类实绩各半；没有同类实绩时退回模型估值。

    ``COHORT_PRIOR_ROWS`` 是同类实绩进入混合的最小样本量。
    """
    if cohort_median is None or cohort_support < COHORT_PRIOR_ROWS:
        return total_forecast, 'model_only'
    blended = 0.5 * total_forecast + 0.5 * cohort_median
    return blended, 'model_and_cohort_actual'


def _volume_fraction(declared_m3, unloaded_m3):
    if declared_m3 is None or declared_m3 <= 0 or unloaded_m3 is None:
        return None
    return max(0.0, min(1.0, 1.0 - unloaded_m3 / declared_m3))


def estimate_remaining_stay(barge_manifest, total_forecast, cohort_median, cohort_support, snapshot: ProgressSnapshot | None):
    """预测剩余占泊半小时数，并给出当班可释放的班额。

    在靠船必须已有当班进度才能缩班；缺进度的在靠船锁住原班额。
    """
    total, blend_basis = blend_total_half_hours(total_forecast, cohort_median, cohort_support)
    declared_m3 = barge_manifest.values[0]
    original_slots = barge_manifest.shift_slots
    basis = [blend_basis]
    if snapshot is None:
        return RemainingStay(barge_manifest.key, total, cohort_median if cohort_median is not None else total, declared_m3,
                             None, 1.0, total, original_slots, False, ','.join([*basis, 'not_started_full_quota']))
    if snapshot.completed:
        return RemainingStay(barge_manifest.key, total, cohort_median if cohort_median is not None else total, declared_m3,
                             snapshot.unloaded_m3, 0.0, 0.0, 0, True, ','.join([*basis, 'completed_release']))
    unloaded = snapshot.unloaded_m3
    if snapshot.missing_progress:
        basis.append('progress_missing_locked')
        return RemainingStay(barge_manifest.key, total, cohort_median if cohort_median is not None else total, declared_m3,
                             unloaded, 1.0, total, original_slots, False, ','.join(basis), progress_missing=True)
    fraction = _volume_fraction(declared_m3, unloaded)
    if fraction is not None:
        basis.append('unloaded_volume')
    elif snapshot.remaining_slots is not None:
        fraction = snapshot.remaining_slots / original_slots
        basis.append('registered_reduction')
    else:
        fraction = 1.0
        basis.append('no_volume_reading')
    if snapshot.remaining_slots is not None:
        # 缩班班额是当班登记的硬额度，剩余时间不越过它对应的比例。
        fraction = min(fraction, snapshot.remaining_slots / original_slots)
        basis.append('shift_reduction')
    remaining_half_hours = max(0.0, total * fraction)
    if snapshot.remaining_slots is not None:
        demand = snapshot.remaining_slots
    elif remaining_half_hours <= 0:
        demand = 0
    else:
        demand = min(original_slots, max(1, ceil(remaining_half_hours / HALF_HOURS_PER_SLOT)))
    return RemainingStay(barge_manifest.key, total, cohort_median if cohort_median is not None else total, declared_m3,
                         unloaded, fraction, remaining_half_hours, demand, True, ','.join(basis))
