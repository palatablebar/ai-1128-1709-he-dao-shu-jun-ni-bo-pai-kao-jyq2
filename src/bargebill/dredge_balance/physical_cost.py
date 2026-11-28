from math import ceil

from ..settings import SIGNALS


def physical_projection(barge_manifest, dock_stay_estimate, tidal_berth_sheet_channels, centers=(205.0, 3.5, 77.0)):
    barge_manifests = tuple(value if value is not None else fallback for value, fallback in zip(barge_manifest.values, centers, strict=True))
    volume, tide_gap, unloading_rate = barge_manifests
    dock_stay_estimate_slots = ceil(dock_stay_estimate)
    minimum_slots = ceil(2 * volume / unloading_rate)
    commence_after = max(0, tide_gap)
    return {'berth_slots': max(dock_stay_estimate_slots, minimum_slots), 'wait_for_tide_hours': commence_after,
            'physical_unload_slots': minimum_slots, 'committed_berth_windows': tidal_berth_sheet_channels[0]}


def tidal_berth_sheet_dispatch_evidence(barge_manifest, dock_stay_estimate, assigned, centers, enabled=True):
    """Return the native proof attached to a decision and its immutable release."""
    substituted = tuple(spec[1] for value, spec in zip(barge_manifest.values, SIGNALS, strict=True) if value is None)
    if not enabled:
        physical = {}
    else:
        physical = physical_projection(barge_manifest, dock_stay_estimate, assigned, centers)
    return {'name': '泥驳窗口承诺', 'unit': '半小时', 'missing_inputs': substituted,
             'quantities': {metric: round(quantity, 4) for metric, quantity in physical.items()}}
