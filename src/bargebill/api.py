import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field, StrictInt

from .barge_manifests.service import import_barge_manifests
from .berth_register.contracts import PublishError, StalePlan
from .berth_register.export import export_tidal_berth_sheet_csv
from .berth_register.service import compare_mooring_register_entries, active_barge_manifests, summarize_mooring_register, mooring_register_history, sign_tidal_berth_sheet, read_mooring_register
from .berth_register.storage import MooringRegister
from .berth_handover.contracts import ShiftProgress
from .berth_handover.export import compare_handovers, export_handover_csv, export_handover_occupancy_csv
from .berth_handover.register import handover_occupancy, progress_after, sign_handover
from .berth_handover.storage import HandoverRegister, ProgressBook, parse_shift_progress_text
from .settings import DEFAULT_BUDGET, TITLE
from .workflow import TidalBerthSheetDesk


def _versions(tidal_berth_sheet_desk):
    from .tide_clearance.vintages import index_barge_manifests
    return [rows for key, rows in sorted(index_barge_manifests(tidal_berth_sheet_desk.barge_manifest_intake.records).items()) if key in tidal_berth_sheet_desk.active_barge_manifests]
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

class PublishRequest(BaseModel):
    budget: StrictInt = Field(ge=0, le=150)
    expected_version: StrictInt = Field(ge=0)
    document: str = Field(pattern=r'^[0-9a-f]{64}$')
    operator: str = Field(min_length=1, max_length=40)


class ProgressRequest(BaseModel):
    key: str = Field(min_length=1, max_length=48)
    manifest_revision: StrictInt = Field(ge=1, le=999)
    berth: str = Field(min_length=1, max_length=32)
    original_slots: StrictInt = Field(ge=1, le=24)
    unloaded_m3: float | None = Field(default=None, ge=0)
    remaining_slots: StrictInt | None = Field(default=None, ge=0, le=24)
    state: str = Field(pattern=r'^(working|completed)$')
    observed_at: str
    received_at: str | None = None
    operator: str = Field(min_length=1, max_length=40)


class HandoverPublishRequest(BaseModel):
    budget: StrictInt = Field(ge=0, le=150)
    shift_count: StrictInt = Field(default=4, ge=1, le=8)
    expected_version: StrictInt = Field(ge=0)
    document: str = Field(pattern=r'^[0-9a-f]{64}$')
    operator: str = Field(min_length=1, max_length=40)


def create_app(tidal_berth_sheet_desk=None, mooring_register=None, handover_register=None):
    state = Path(os.environ.get('APP_STATE', '.state'))
    tidal_berth_sheet_desk = tidal_berth_sheet_desk if tidal_berth_sheet_desk is not None else TidalBerthSheetDesk(progress_path=state / 'shift_progress.sqlite3')
    mooring_register = mooring_register if mooring_register is not None else MooringRegister(state / 'registrar.sqlite3')
    handover_register = handover_register if handover_register is not None else HandoverRegister(state / 'handovers.sqlite3')
    app = FastAPI(title=TITLE, version='1.0.0', description='样例训练、业务裁决与签发登记')
    static = Path(__file__).resolve().parents[2] / 'frontend'
    app.mount('/assets', StaticFiles(directory=static), name='assets')

    @app.get('/', include_in_schema=False)
    def index():
        return FileResponse(static / 'index.html')


    @app.get('/healthz')
    def health():
        return {'status': 'ok', 'service': TITLE, 'live': len(tidal_berth_sheet_desk.active_barge_manifests), 'version': active_barge_manifests(mooring_register)}

    @app.get('/api/plan')
    def tidal_berth_sheet(budget: int = Query(DEFAULT_BUDGET, ge=0, le=150)):
        return {**tidal_berth_sheet_desk.preview_tidal_berth_sheet(budget), 'version': active_barge_manifests(mooring_register)}

    @app.get('/api/inbox')
    def inbox():
        return tidal_berth_sheet_desk.survey()

    @app.post('/api/inbox/check')
    async def check_csv(request: Request):
        content = bytearray()
        async for chunk in request.stream():
            content.extend(chunk)
            if len(content) > 256 * 1024:
                raise HTTPException(413, '本次校验最多接收 256 KiB 文本')
        try:
            tide_clearance_report = import_barge_manifests(content.decode('utf-8-sig'))
        except (UnicodeDecodeError, ValueError) as exc:
            raise HTTPException(422, str(exc)) from exc
        return {'accepted': len(tide_clearance_report.records), 'rejected': tide_clearance_report.barge_manifest_rejections, 'retries': tide_clearance_report.barge_manifest_retries}

    @app.get('/api/tickets/{key}')
    def detail(key: str):
        item = tidal_berth_sheet_desk.detail(key)
        if item is None:
            raise HTTPException(404, '未找到可见单据')
        return item

    @app.get('/api/tickets/{key}/observations')
    def timestamps(key: str):
        if tidal_berth_sheet_desk.detail(key) is None:
            raise HTTPException(404, '未找到可见单据')
        return {'key': key, 'events': tidal_berth_sheet_desk.stamps(key)}

    @app.get('/api/tickets/{key}/sensitivity')
    def dock_stay_estimate_sensitivity(key: str):
        item = tidal_berth_sheet_desk.dock_stay_estimate_stability(key)
        if item is None:
            raise HTTPException(404, '未找到当前单据')
        return item

    @app.get('/api/model/population')
    def population():
        return tidal_berth_sheet_desk.tide_clearance_signal_summary()

    @app.get('/api/plan/compare')
    def budget_replay(before: int = Query(DEFAULT_BUDGET, ge=0, le=150), after: int = Query(0, ge=0, le=150)):
        return tidal_berth_sheet_desk.alternatives(before, after)

    @app.get('/api/release-compare')
    def release_replay(before: int = Query(ge=1), after: int = Query(ge=1)):
        changes = compare_mooring_register_entries(mooring_register, before, after)
        if changes is None:
            raise HTTPException(404, '至少一份签发版本不存在')
        return changes

    @app.get('/api/dispatch-history')
    def barge_manifest_dispatch_history(wharf_sector: str = Query(min_length=1, max_length=32, alias='area')):
        from .tide_clearance.service import barge_manifest_dispatch_history as history_of_area
        return history_of_area(tidal_berth_sheet_desk.barge_manifest_population, tidal_berth_sheet_desk.barge_manifest_intake.records, wharf_sector)

    @app.get('/api/model/dispersion')
    def dispersion():
        from .dock_signals.service import dispersion_report
        return dispersion_report(tidal_berth_sheet_desk.barge_manifest_population)

    @app.get('/api/model/worst-cases')
    def dock_stay_estimate_residuals(limit: int = Query(6, ge=1, le=20)):
        from .mooring_poisson.service import worst_cases
        return {'rows': worst_cases(tidal_berth_sheet_desk.dock_stay_estimate_model, tidal_berth_sheet_desk.barge_manifest_population.tide_clearance_holdout, limit)}

    @app.get('/api/model/release-gate')
    def release_gate_gate():
        from .tide_replay.service import mooring_register_eligibility
        return mooring_register_eligibility(tidal_berth_sheet_desk.tide_clearance_report)

    @app.get('/api/plan/unmet')
    def unmet_review():
        from .dock_sked.service import tidal_berth_sheet_unmet
        from .dock_sked.service import prepare_tidal_berth_sheet, propose_tidal_berth_sheet_line
        candidates = [propose_tidal_berth_sheet_line(row, tidal_berth_sheet_desk.forecasts[key], tidal_berth_sheet_desk.manifest_correction_window.manifest_correction_frozen_at) for key, row in tidal_berth_sheet_desk.active_barge_manifests.items()]
        return {'rows': tidal_berth_sheet_unmet(candidates, prepare_tidal_berth_sheet(candidates, tidal_berth_sheet_desk.tidal_berth_sheet_capacity(DEFAULT_BUDGET)))}

    @app.get('/api/budget-curve')
    def curve(maximum: int = Query(30, ge=5, le=80), step: int = Query(5, ge=1, le=15)):
        from .dredge_balance.service import tidal_berth_sheet_budget_curve
        return {'rows': tidal_berth_sheet_budget_curve(tidal_berth_sheet_desk.dock_stay_estimate_model, tidal_berth_sheet_desk.tide_clearance_report, tidal_berth_sheet_desk.barge_manifest_population.tide_clearance_holdout, maximum, step)}

    @app.get('/api/releases/{version}/summary')
    def release_summary(version: int):
        result = summarize_mooring_register(mooring_register, version)
        if result is None:
            raise HTTPException(404, '未找到签发版本')
        return result

    @app.get('/api/vintages')
    def vintage_overview():
        from .tide_clearance.service import compare_manifest_corrections
        found = next((rows for rows in _versions(tidal_berth_sheet_desk) if len(rows) > 1), None)
        if not found:
            raise HTTPException(404, '没有可供比较的修订')
        return compare_manifest_corrections(*sorted(found, key=lambda row: row.manifest_revision))

    @app.get('/api/plan/channels')
    def tidal_berth_sheet_channels():
        return tidal_berth_sheet_desk.tidal_berth_sheet_channel_audit()

    @app.get('/api/ledger/rule')
    def ledger_rule():
        from .berth_register.tax_rule import barge_share
        candidates = tuple(tidal_berth_sheet_desk.active_barge_manifests.values())
        scheduled = {item['key'] for item in tidal_berth_sheet_desk.tidal_berth_sheet()['rows'] if item['status'] == 'scheduled'}
        return {'rule': '泊位小时',
                'rows': [{'key': row.key, 'share': barge_share(row, row.key in scheduled)} for row in candidates]}

    @app.get('/api/model/reference')
    def barge_manifest_reference():
        return tidal_berth_sheet_desk.features()

    @app.get('/api/model/backcheck')
    def validation():
        return tidal_berth_sheet_desk.tide_clearance_report.serialize()

    @app.get('/api/plan.csv')
    def csv_plan(budget: int = Query(DEFAULT_BUDGET, ge=0, le=150)):
        body = export_tidal_berth_sheet_csv(tidal_berth_sheet_desk.tidal_berth_sheet(budget))
        return Response(body, media_type='text/csv; charset=utf-8', headers={
            'Content-Disposition': 'attachment; filename="bargebill-plan.csv"', 'Cache-Control': 'no-store',
        })

    @app.get('/api/releases')
    def releases(limit: int = Query(30, ge=1, le=100), before: int | None = Query(None, ge=1)):
        return {'version': active_barge_manifests(mooring_register), 'items': mooring_register_history(mooring_register, limit, before)}

    @app.get('/api/releases/{version}')
    def released(version: int):
        data = read_mooring_register(mooring_register, version)
        if data is None:
            raise HTTPException(404, '未找到签发版本')
        return data

    @app.post('/api/releases')
    def issue(request: PublishRequest):
        try:
            return sign_tidal_berth_sheet(mooring_register, tidal_berth_sheet_desk.tidal_berth_sheet(request.budget), request.document, request.expected_version, request.operator)
        except StalePlan as exc:
            raise HTTPException(409, str(exc)) from exc
        except PublishError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get('/api/handover')
    def handover(budget: int = Query(DEFAULT_BUDGET, ge=0, le=150), shift_count: int = Query(4, ge=1, le=8)):
        return {**tidal_berth_sheet_desk.preview_handover(budget, shift_count), 'version': handover_register.latest_version()}

    @app.get('/api/handover.csv')
    def handover_csv(budget: int = Query(DEFAULT_BUDGET, ge=0, le=150), shift_count: int = Query(4, ge=1, le=8)):
        body = export_handover_csv(tidal_berth_sheet_desk.handover_sheet(budget, shift_count))
        return Response(body, media_type='text/csv; charset=utf-8', headers={
            'Content-Disposition': 'attachment; filename="bargebill-handover.csv"', 'Cache-Control': 'no-store',
        })

    @app.get('/api/handover/occupancy.csv')
    def handover_occupancy_csv(budget: int = Query(DEFAULT_BUDGET, ge=0, le=150), shift_count: int = Query(4, ge=1, le=8)):
        body = export_handover_occupancy_csv(tidal_berth_sheet_desk.handover_sheet(budget, shift_count))
        return Response(body, media_type='text/csv; charset=utf-8', headers={
            'Content-Disposition': 'attachment; filename="bargebill-occupancy.csv"', 'Cache-Control': 'no-store',
        })

    @app.get('/api/progress')
    def progress():
        return tidal_berth_sheet_desk.progress_snapshot()

    @app.post('/api/progress')
    def record_progress(request: ProgressRequest):
        try:
            received = request.received_at or request.observed_at
            record = ShiftProgress(key=request.key, manifest_revision=request.manifest_revision, berth=request.berth,
                                   original_slots=request.original_slots, unloaded_m3=request.unloaded_m3,
                                   remaining_slots=request.remaining_slots, state=request.state,
                                   observed_at=_parse_instant(request.observed_at), received_at=_parse_instant(received),
                                   operator=request.operator)
            return _progress_present(tidal_berth_sheet_desk.record_progress(record))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.post('/api/progress/check')
    async def check_progress_csv(request: Request):
        content = bytearray()
        async for chunk in request.stream():
            content.extend(chunk)
            if len(content) > 256 * 1024:
                raise HTTPException(413, '本次校验最多接收 256 KiB 文本')
        try:
            records, rejected = parse_shift_progress_text(content.decode('utf-8-sig'))
        except (UnicodeDecodeError, ValueError) as exc:
            raise HTTPException(422, str(exc)) from exc
        return {'accepted': len(records), 'rejected': list(rejected)}

    @app.get('/api/handovers')
    def handover_history(limit: int = Query(30, ge=1, le=100), before: int | None = Query(None, ge=1)):
        return {'version': handover_register.latest_version(), 'items': handover_register.history(limit, before)}

    @app.get('/api/handovers/compare')
    def handover_compare(before: int = Query(ge=1), after: int = Query(ge=1)):
        left, right = handover_register.read(before), handover_register.read(after)
        if left is None or right is None:
            raise HTTPException(404, '至少一份交接单不存在')
        return {'from': left['release'], 'to': right['release'], **compare_handovers(left['plan'], right['plan'])}

    @app.get('/api/handovers/{version}')
    def handover_release(version: int):
        data = handover_register.read(version)
        if data is None:
            raise HTTPException(404, '未找到交接单版本')
        # 计划本身不可变；这里只列出签发时点之后才到达、无法回写本单的登记。
        return {**data, 'late_progress': progress_after(tidal_berth_sheet_desk.progress_book, data['release']['as_of'])}

    @app.get('/api/handovers/{version}/occupancy')
    def handover_version_occupancy(version: int):
        data = handover_occupancy(handover_register, version)
        if data is None:
            raise HTTPException(404, '未找到交接单版本')
        return data

    @app.post('/api/handovers')
    def issue_handover(request: HandoverPublishRequest):
        try:
            payload = tidal_berth_sheet_desk.handover_sheet(request.budget, request.shift_count)
            return sign_handover(handover_register, tidal_berth_sheet_desk.progress_book, payload, request.document,
                                 request.expected_version, request.operator)
        except StalePlan as exc:
            raise HTTPException(409, str(exc)) from exc
        except PublishError as exc:
            raise HTTPException(422, str(exc)) from exc

    return app


def _parse_instant(text):
    from .barge_manifests.csvio import instant
    return instant(text)


def _progress_present(record):
    return {'key': record.key, 'manifest_revision': record.manifest_revision, 'berth': record.berth,
            'original_slots': record.original_slots, 'unloaded_m3': record.unloaded_m3,
            'remaining_slots': record.remaining_slots, 'state': record.state,
            'observed_at': record.observed_at.isoformat(), 'received_at': record.received_at.isoformat(),
            'operator': record.operator, 'sequence': record.sequence, 'missing_reading': record.missing_reading}
