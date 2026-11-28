from math import isfinite

from .scaling import barge_manifest_clip_scaled

DERIVED_SIGNALS = (('unloading_half_hours', '按申报量与卸载速率估计作业半小时数', (0, 2)), ('complete_mooring_window', '泥量卸载加上等待潮窗的总小时', (0, 1, 2)))


def _indicators(values):
    silt_m3, tide_gap, unload_rate = values
    unloading_half_hours = 2 * silt_m3 / unload_rate
    complete_mooring_window = tide_gap + silt_m3 / unload_rate
    return unloading_half_hours, complete_mooring_window


def derived_profile(barge_manifest_scales, values):
    centers = tuple(scale.center for scale in barge_manifest_scales)
    filled = tuple(center if raw is None else raw for raw, center in zip(values, centers, strict=True))
    raw_indicators = _indicators(filled)
    reference_indicators = _indicators(centers)
    width = 32
    return tuple({'signal': name, 'label': label, 'value': round(value, 5),
                   'uses_imputation': any(values[index] is None for index in indices),
                   'feature': barge_manifest_clip_scaled((value - center) / max(minimum_width, abs(center)))}
                 for (name, label, indices), value, center, minimum_width in zip(
                     DERIVED_SIGNALS, raw_indicators, reference_indicators, (width / 6, .5), strict=True)
                 if isfinite(value))
