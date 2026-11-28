import argparse
import json
import os
from pathlib import Path

from .barge_manifests.service import import_barge_manifests
from .berth_register.export import export_tidal_berth_sheet_csv
from .berth_register.service import mooring_register_history, sign_tidal_berth_sheet
from .berth_register.storage import MooringRegister
from .berth_handover.export import export_handover_csv, export_handover_occupancy_csv
from .berth_handover.register import handover_occupancy, sign_handover
from .berth_handover.storage import HandoverRegister, parse_shift_progress_text
from .settings import DEFAULT_BUDGET, TITLE
from .workflow import TidalBerthSheetDesk


def _state_path():
    return Path(os.environ.get('APP_STATE', '.state'))


def build_parser():
    parser = argparse.ArgumentParser(prog='bargebill', description=TITLE)
    parser.add_argument('--data', type=Path, help='带原始记录与回执的输入目录')
    parser.add_argument('--state', type=Path, default=_state_path() / 'registrar.sqlite3')
    parser.add_argument('--handover-state', type=Path, default=_state_path() / 'handovers.sqlite3')
    commands = parser.add_subparsers(dest='task', required=True)
    commands.add_parser('inbox', help='接收和隔离统计')
    commands.add_parser('backcheck', help='按时间窗口对比历史基线')
    commands.add_parser('history', help='查看签发历史')
    detail = commands.add_parser('ticket', help='查看单据的模型和复核证据')
    detail.add_argument('key')
    barge_manifest_intake = commands.add_parser('check-csv', help='校验外部数据并列出故障行')
    barge_manifest_intake.add_argument('file', type=Path)
    draw = commands.add_parser('plan', help='生成待签发计划')
    draw.add_argument('--budget', type=int, default=DEFAULT_BUDGET)
    draw.add_argument('--export', type=Path)
    draw.add_argument('--summary', dest='compact', action='store_true')
    issue = commands.add_parser('publish', help='用已审计划摘要和台账版本签发')
    issue.add_argument('--budget', type=int, default=DEFAULT_BUDGET)
    issue.add_argument('--expect', type=int, required=True)
    issue.add_argument('--document', required=True)
    issue.add_argument('--operator', required=True)

    handover = commands.add_parser('handover', help='生成交接单')
    handover.add_argument('--budget', type=int, default=DEFAULT_BUDGET)
    handover.add_argument('--shifts', type=int, default=4)
    handover.add_argument('--as-of', help='读进度时点，缺省取已收到的最新登记')
    handover.add_argument('--export', type=Path)
    handover.add_argument('--occupancy', type=Path)

    issue_handover = commands.add_parser('sign-handover', help='签发交接单')
    issue_handover.add_argument('--budget', type=int, default=DEFAULT_BUDGET)
    issue_handover.add_argument('--shifts', type=int, default=4)
    issue_handover.add_argument('--expect', type=int, required=True)
    issue_handover.add_argument('--document', required=True)
    issue_handover.add_argument('--operator', required=True)

    log_progress = commands.add_parser('progress', help='登记当班缩班与卸载进度')
    log_progress.add_argument('--file', type=Path, required=True, help='进度 CSV')
    log_progress.add_argument('--dry-run', action='store_true')

    handover_history = commands.add_parser('handover-history', help='查看交接单签发历史')
    handover_history.add_argument('--limit', type=int, default=30)
    handover_history.add_argument('--version', type=int)
    return parser


def present_plan(tidal_berth_sheet_desk, args):
    data = tidal_berth_sheet_desk.preview_tidal_berth_sheet(args.budget)
    if args.export:
        args.export.write_text(export_tidal_berth_sheet_csv(data['plan']), encoding='utf-8')
    if args.compact:
        return {'document': data['document'], 'model': data['model'], 'audit': data['plan']['audit'],
                'backcheck': data['backcheck']['overall'], 'metric': data['backcheck']['metric']}
    return data


def present_handover(tidal_berth_sheet_desk, args):
    as_of = None
    if args.as_of:
        from datetime import datetime
        as_of = datetime.fromisoformat(args.as_of)
    preview = tidal_berth_sheet_desk.preview_handover(args.budget, args.shifts, as_of)
    if args.export:
        args.export.write_text(export_handover_csv(preview['plan']), encoding='utf-8')
    if args.occupancy:
        args.occupancy.write_text(export_handover_occupancy_csv(preview['plan']), encoding='utf-8')
    return preview


def run(args):
    if args.task == 'check-csv':
        result = import_barge_manifests(args.file.read_text(encoding='utf-8-sig'))
        return {'accepted': len(result.records), 'retries': result.barge_manifest_retries,
                'rejected': [{'line': row.line, 'key': row.key, 'reason': row.reason} for row in result.barge_manifest_rejections]}
    if args.task == 'history':
        return mooring_register_history(MooringRegister(args.state))
    tidal_berth_sheet_desk = TidalBerthSheetDesk(args.data) if args.data else TidalBerthSheetDesk()
    if args.task == 'inbox':
        return tidal_berth_sheet_desk.survey()
    if args.task == 'backcheck':
        return tidal_berth_sheet_desk.tide_clearance_report.serialize()
    if args.task == 'ticket':
        result = tidal_berth_sheet_desk.detail(args.key)
        if result is None:
            raise ValueError('unknown_ticket')
        return result
    if args.task == 'progress':
        records, rejected = parse_shift_progress_text(args.file.read_text(encoding='utf-8-sig'))
        accepted = []
        for record in records:
            if args.dry_run:
                accepted.append({'key': record.key, 'state': record.state, 'remaining_slots': record.remaining_slots})
            else:
                accepted.append({'key': record.key, 'sequence': tidal_berth_sheet_desk.record_progress(record).sequence})
        return {'accepted': accepted, 'rejected': list(rejected)}
    if args.task == 'handover':
        return present_handover(tidal_berth_sheet_desk, args)
    if args.task == 'handover-history':
        register = HandoverRegister(args.handover_state)
        if args.version:
            return register.read(args.version)
        return {'version': register.latest_version(), 'items': register.history(args.limit)}
    if args.task == 'plan':
        return present_plan(tidal_berth_sheet_desk, args)
    if args.task == 'sign-handover':
        register = HandoverRegister(args.handover_state)
        payload = tidal_berth_sheet_desk.handover_sheet(args.budget, args.shifts)
        return sign_handover(register, tidal_berth_sheet_desk.progress_book, payload, args.document, args.expect, args.operator)
    return sign_tidal_berth_sheet(MooringRegister(args.state), tidal_berth_sheet_desk.tidal_berth_sheet(args.budget), args.document, args.expect, args.operator)


def main():
    parser = build_parser()
    try:
        print(json.dumps(run(parser.parse_args()), ensure_ascii=False, indent=2, allow_nan=False))
    except (ValueError, OSError) as exc:
        parser.exit(2, f'{exc}\n')


if __name__ == '__main__':
    main()
