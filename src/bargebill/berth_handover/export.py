"""交接单 CSV 导出与改排比对。"""
import csv
import io

from ..berth_register.export import spreadsheet

COLUMNS = ['单据', '片区', '分类', '状态', '原因', '原泊位', '现班次', '需求班额', '剩余占泊半小时数',
           '末班可行班次', '跨班保留', '缩班班额', '缺进度锁定', '预测依据']


def export_handover_csv(handover_sheet):
    sheet = io.StringIO(newline='')
    writer = csv.writer(sheet)
    writer.writerow(COLUMNS)
    for row in handover_sheet['rows']:
        writer.writerow(tuple(map(spreadsheet, (
            row['key'], row['area'], row['cohort'], row['status'], row['reason'], row.get('berth') or row['original_berth'],
            '—' if row['assigned_shift'] is None else f"第{row['assigned_shift'] + 1}班", row['demand'],
            row['remaining_half_hours'], row['basis']['last_feasible_shift'],
            '/'.join(f'第{index + 1}班' for index in row['spills_into']) or '—', row['reduction'],
            '是' if row['early_release_blocked'] else '否', row['basis']['forecast_basis'],
        ))))
    return '﻿' + sheet.getvalue()


def export_handover_occupancy_csv(handover_sheet):
    sheet = io.StringIO(newline='')
    writer = csv.writer(sheet)
    writer.writerow(['班次', '开班时刻', '班额', '已排班额', '跨班保留', '剩余', '超额', '潮窗班次', '预占单据'])
    for shift in handover_sheet['shifts']:
        writer.writerow(tuple(map(spreadsheet, (
            shift['label'], shift['starts_at'], shift['budget'], shift['scheduled_demand'], shift['reserved_demand'],
            shift['remaining'], shift['overcommitted'], '/'.join(shift['tide_critical']) or '—',
            '/'.join(shift['scheduled']),
        ))))
    return '﻿' + sheet.getvalue()


def compare_handovers(first, second):
    """对比两版交接单的班次占额与改排。"""
    before = {row['key']: row for row in first['rows']}
    after = {row['key']: row for row in second['rows']}
    changes = []
    for key in sorted(set(before) | set(after)):
        old, new = before.get(key), after.get(key)
        fields = sorted(field for field in set(old or ()) | set(new or ()) if (old or {}).get(field) != (new or {}).get(field))
        if fields:
            changes.append({'key': key, 'fields': fields, 'previous': (old or {}).get('status'), 'current': (new or {}).get('status'),
                            'was_shift': (old or {}).get('assigned_shift'), 'now_shift': (new or {}).get('assigned_shift')})
    occupancy = []
    for old, new in zip(first['shifts'], second['shifts']):
        occupancy.append({'shift': old['index'], 'before_scheduled': old['scheduled_demand'],
                          'after_scheduled': new['scheduled_demand'], 'before_reserved': old['reserved_demand'],
                          'after_reserved': new['reserved_demand'], 'before_remaining': old['remaining'],
                          'after_remaining': new['remaining']})
    return {'from': first['as_of'], 'to': second['as_of'], 'changed': changes, 'occupancy': occupancy}
