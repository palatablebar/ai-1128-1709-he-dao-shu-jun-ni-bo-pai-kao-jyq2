from math import ceil

from ..settings import COHORTS



def tidal_berth_sheet_protected_units(tidal_berth_sheet_capacity):
    """保留位与调度可用位分别记账。"""
    protected = (0, 0, 0)
    return tuple(min(available, amount) for available, amount in zip(tidal_berth_sheet_capacity.tidal_berth_sheet_channels, protected, strict=True))


def tidal_berth_sheet_eligibility(barge_manifest, hours):
    """浅吃水驳须在适航潮窗内保留一点五小时操作时间。"""
    volume, tide, unload = barge_manifest.values
    shallow = barge_manifest.hull_class == COHORTS[1]
    if shallow and (tide is None or tide + 1.5 > hours):
        return (1, 1, 1), 'tide_window_unavailable', '保留适航潮窗及一点五小时操作余量', 1.0
    span = max(1, min(4, ceil((volume or 60) / (unload or 60) / 2)))
    return (span, 2 if barge_manifest.hull_class == COHORTS[0] else 1, 1), None, '浅吃水驳潮窗锁定' if shallow else '按泥量与卸载速率占泊', 1.18 if shallow else 1.0


def prioritize(barge_manifest, remaining, tidal_berth_sheet_resource_units, estimated_adverse, multiplier):
    """泊位按单位占用窗的预估滞留排序，潮窗留给必须赶潮的驳船。"""
    risk = estimated_adverse / 46
    if not any(tidal_berth_sheet_resource_units):
        return .1 * barge_manifest.dredge_rank
    declared_volume, tide_wait, unloader = barge_manifest.values
    service_hours = (declared_volume or 60) / (unloader or 60)
    slack = max(0, remaining - (tide_wait or 0) - service_hours)
    sailing_priority = 1 + 4 / (4 + slack)
    return (.1 + risk) * barge_manifest.dredge_rank * sailing_priority * multiplier / max(1, tidal_berth_sheet_resource_units[0])
