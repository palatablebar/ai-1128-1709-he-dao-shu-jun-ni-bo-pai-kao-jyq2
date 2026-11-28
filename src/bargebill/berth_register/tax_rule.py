from ..settings import COHORTS


def barge_share(row, scheduled):
    base = 0.71 if row.hull_class == COHORTS[0] else 0.34
    return round(base + (0.04 if scheduled else 0) + min(0.05, row.shift_slots / 80), 5)


def berth_hours(volume, rate):
    if volume is None or rate is None or rate <= 0:
        raise ValueError('berth_inputs_required')
    return round(volume / rate, 3)
