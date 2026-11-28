from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class TidalBerthSheetCapacity:
    total: int
    tidal_berth_sheet_channels: tuple[int, ...]
    area_limit: int

    def __post_init__(self):
        if self.total < 0 or self.area_limit < 1 or any(value < 0 for value in self.tidal_berth_sheet_channels):
            raise ValueError('invalid_capacity')


@dataclass(frozen=True, slots=True)
class TidalBerthSheetCandidate:
    key: str
    wharf_sector: str
    hull_class: str
    tidal_berth_sheet_resource_units: tuple[int, ...]
    shift_slots: int
    tidal_berth_sheet_priority: float
    tidal_berth_sheet_hold_reason: str | None
    rule: str
    tidal_berth_sheet_hours_left: float
    dredge_rank: int

    def __post_init__(self):
        if len(self.tidal_berth_sheet_resource_units) != 3 or self.shift_slots < 1 or any(cost < 0 for cost in self.tidal_berth_sheet_resource_units):
            raise ValueError('invalid_work_cost')


@dataclass(frozen=True, slots=True)
class TidalBerthSheetLine:
    propose_tidal_berth_sheet_line: TidalBerthSheetCandidate
    status: str
    reason: str

    def barge_manifest_reference(self):
        item = self.propose_tidal_berth_sheet_line
        return {
            'key': item.key, 'area': item.wharf_sector, 'cohort': item.hull_class,
            'costs': item.tidal_berth_sheet_resource_units, 'demand': item.shift_slots, 'status': self.status, 'reason': self.reason,
            'priority': round(item.tidal_berth_sheet_priority, 4), 'rule': item.rule, 'remaining_hours': item.tidal_berth_sheet_hours_left,
        }


@dataclass(frozen=True, slots=True)
class TidalBerthSheet:
    rows: tuple[TidalBerthSheetLine, ...]
    remaining: int
    tidal_berth_sheet_unused_channels: tuple[int, ...]
    tidal_berth_sheet_protected_units: tuple[int, ...]

    def tidal_berth_sheet_selected(self):
        return tuple(row for row in self.rows if row.status == 'scheduled')
