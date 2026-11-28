from dataclasses import asdict
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from .barge_manifests.service import load_barge_manifest_packet
from .tide_clearance.contracts import ManifestCorrectionWindow
from .tide_clearance.service import trace_manifest_correction, reconstruct_barge_manifest_history
from .dock_signals.service import describe_dock_stay_estimate_inputs, explain_indicators
from .mooring_poisson.service import fit, estimate_barge_manifest
from .tide_replay.service import replay_tidal_berth_sheet, review_dock_stay_estimate
from .dock_sked.contracts import TidalBerthSheetCapacity
from .dock_sked.service import prepare_tidal_berth_sheet, propose_tidal_berth_sheet_line
from .dredge_balance.service import compare, districts, tidal_berth_sheet_physical_readout, balance_tidal_berth_sheet
from .berth_handover.contracts import resolve_progress
from .berth_handover.estimate import cohort_actual_half_hours
from .berth_handover.register import late_progress_summary
from .berth_handover.service import build_handover_lines, handover_audit, replan_basis
from .berth_handover.storage import ProgressBook, load_shift_progress
from .berth_register.export import digest
from .settings import AREA_LIMIT, CHANNELS, CHANNEL_LIMITS, DEFAULT_BUDGET, SIGNALS, TARGET_NAME
from .settings import EVALUATION_END, FREEZE, VALIDATION_START, EMBARGO_HOURS, MODEL_LABEL, CAPACITY_LABEL, SHIFT_HOURS, CURRENT_SHIFT

ROOT = Path(__file__).resolve().parents[2]


class TidalBerthSheetDesk:
    def __init__(self, records=ROOT / 'sample_data', manifest_correction_window=None, progress_records=None, progress_path=None):
        self.manifest_correction_window = manifest_correction_window or ManifestCorrectionWindow(VALIDATION_START, EVALUATION_END, FREEZE, EMBARGO_HOURS)
        self.barge_manifest_intake, berthing_receipts, self.berthing_receipt_rejections = load_barge_manifest_packet(records)
        self.barge_manifest_population = reconstruct_barge_manifest_history(self.barge_manifest_intake.records, berthing_receipts, self.manifest_correction_window)
        self.dock_stay_estimate_model = fit(self.barge_manifest_population.dock_stay_estimate_training)
        self.tide_clearance_report = replay_tidal_berth_sheet(self.dock_stay_estimate_model, self.barge_manifest_population.tide_clearance_holdout)
        self.active_barge_manifests = {row.key: row for row in self.barge_manifest_population.active_barge_manifests}
        self.dock_stay_estimates = {key: estimate_barge_manifest(self.dock_stay_estimate_model, barge_manifest, attribution=True) for key, barge_manifest in self.active_barge_manifests.items()}
        self.forecasts = {key: review_dock_stay_estimate(self.active_barge_manifests[key], dock_stay_estimate, self.tide_clearance_report)
                          for key, dock_stay_estimate in self.dock_stay_estimates.items()}
        self.replay = lru_cache(maxsize=16)(self._replay)
        seed = progress_records if progress_records is not None else self._seed_progress(records)
        self._seed_records = tuple(seed)
        self.progress_book = ProgressBook(path=progress_path, seed=seed)
        self.cohort_medians, self.cohort_support = cohort_actual_half_hours(self.barge_manifest_population)

    @staticmethod
    def _seed_progress(records):
        return load_shift_progress(Path(records) / 'shift_progress.csv')[0]

    def with_fresh_progress(self):
        """共享模型只为演练复制出独立进度本，避免登记互相污染。"""
        import copy
        clone = copy.copy(self)
        clone.progress_book = ProgressBook(seed=self._seed_records)
        return clone

    @property
    def freeze(self):
        return self.manifest_correction_window.manifest_correction_frozen_at

    def handover_as_of(self):
        """默认按已收到的最新进度排；签发时再把这个时点固化。"""
        return self.progress_book.as_of(self.freeze)

    def record_progress(self, record):
        if record.key not in self.active_barge_manifests:
            raise ValueError('unknown_progress_ticket')
        manifest = self.active_barge_manifests[record.key]
        if record.manifest_revision != manifest.manifest_revision:
            raise ValueError('progress_revision_mismatch')
        if record.original_slots != manifest.shift_slots:
            raise ValueError('progress_demand_mismatch')
        return self.progress_book.append(record)

    def handover_sheet(self, budget=DEFAULT_BUDGET, shift_count=4, as_of=None):
        """交接班计划：在读时点看到多少进度，就只排多少。"""
        if not isinstance(shift_count, int) or not 1 <= shift_count <= 8:
            raise ValueError('shift_count_out_of_range')
        self.tidal_berth_sheet_capacity(budget)
        moment = as_of or self.handover_as_of()
        snapshots = resolve_progress(self.progress_book.load(), moment)
        lines, shifts = build_handover_lines(self.active_barge_manifests, self.forecasts, snapshots, self.cohort_medians,
                                             self.cohort_support, self.freeze, budget, shift_count, SHIFT_HOURS)
        audit = handover_audit(lines, shifts, budget)
        replan = replan_basis(lines, shifts)
        return {
            'budget': budget, 'shift_count': shift_count, 'shift': CURRENT_SHIFT,
            'as_of': moment.isoformat(), 'freeze': self.freeze.isoformat(),
            'audit': audit, 'shifts': [shift.present() for shift in shifts], 'replan': replan,
            'stale_progress': late_progress_summary(self.progress_book.load(), moment),
            'rows': [line.present() for line in lines],
        }

    def preview_handover(self, budget=DEFAULT_BUDGET, shift_count=4, as_of=None):
        sheet = self.handover_sheet(budget, shift_count, as_of)
        return {'plan': sheet, 'document': digest(sheet), 'backcheck': self.tide_clearance_report.serialize(),
                'dataset': self.barge_manifest_population.counts(), 'model': MODEL_LABEL,
                'capacity_label': CAPACITY_LABEL, 'target': TARGET_NAME, 'channels': CHANNELS,
                'progress': self.progress_snapshot(sheet['as_of'])}

    def progress_snapshot(self, as_of=None):
        moment = as_of if isinstance(as_of, datetime) else (datetime.fromisoformat(as_of) if as_of else self.handover_as_of())
        latest = self.progress_book.latest_received()
        return {
            'as_of': moment.isoformat(), 'latest_received': None if latest is None else latest.isoformat(),
            'records': len(self.progress_book.load()),
            'visible': len(resolve_progress(self.progress_book.load(), moment)),
            'working': sum(1 for snap in resolve_progress(self.progress_book.load(), moment).values() if snap.state == 'working'),
            'completed': sum(1 for snap in resolve_progress(self.progress_book.load(), moment).values() if snap.state == 'completed'),
            'missing': sum(1 for snap in resolve_progress(self.progress_book.load(), moment).values() if snap.missing_progress),
            'stale': len(late_progress_summary(self.progress_book.load(), moment)),
        }

    def _replay(self, budget):
        return compare(self.dock_stay_estimate_model, self.tide_clearance_report, self.barge_manifest_population.tide_clearance_holdout, self.tidal_berth_sheet_capacity(budget)).json()

    def tidal_berth_sheet_capacity(self, budget):
        if not isinstance(budget, int) or not 0 <= budget <= 150:
            raise ValueError('budget_out_of_range')
        return TidalBerthSheetCapacity(budget, CHANNEL_LIMITS, AREA_LIMIT)

    def tidal_berth_sheet(self, budget=DEFAULT_BUDGET):
        tidal_berth_sheet_capacity = self.tidal_berth_sheet_capacity(budget)
        choices = [propose_tidal_berth_sheet_line(row, self.forecasts[key], self.manifest_correction_window.manifest_correction_frozen_at) for key, row in self.active_barge_manifests.items()]
        tidal_berth_sheet = prepare_tidal_berth_sheet(choices, tidal_berth_sheet_capacity)
        audit = balance_tidal_berth_sheet(tidal_berth_sheet, tidal_berth_sheet_capacity)
        rows = []
        for item in tidal_berth_sheet.rows:
            key = item.propose_tidal_berth_sheet_line.key
            rows.append({**item.barge_manifest_reference(), **self.forecasts[key].serialize(),
                         'revision': self.active_barge_manifests[key].manifest_revision, 'impact': self.active_barge_manifests[key].dredge_rank,
                         'operational_evidence': tidal_berth_sheet_physical_readout(self.active_barge_manifests[key], self.forecasts[key].chosen, item, self.dock_stay_estimate_model.barge_manifest_reference)})
        return {'budget': budget, 'freeze': self.manifest_correction_window.manifest_correction_frozen_at.isoformat(), 'audit': audit,
                'model_validated': self.tide_clearance_report.usable, 'rows': rows, 'districts': districts(tidal_berth_sheet)}

    def preview_tidal_berth_sheet(self, budget=DEFAULT_BUDGET):
        tidal_berth_sheet = self.tidal_berth_sheet(budget)
        return {'plan': tidal_berth_sheet, 'document': digest(tidal_berth_sheet), 'backcheck': self.tide_clearance_report.serialize(),
                'replay': self.replay(budget), 'dataset': self.barge_manifest_population.counts(),
                'model': MODEL_LABEL, 'capacity_label': CAPACITY_LABEL, 'target': TARGET_NAME, 'channels': CHANNELS}

    def survey(self):
        return {'counts': self.barge_manifest_population.counts(), 'retries': self.barge_manifest_intake.barge_manifest_retries,
                'rejected': [asdict(entry) for entry in self.barge_manifest_intake.barge_manifest_rejections],
                'invalid_receipts': [asdict(entry) for entry in self.berthing_receipt_rejections]}

    def detail(self, key):
        if key not in self.active_barge_manifests:
            evidence = trace_manifest_correction(self.barge_manifest_population, key)
            return {'key': key, 'evidence': evidence} if evidence else None
        row = self.active_barge_manifests[key]
        measurements = {label: value for (_, label, *_), value in zip(SIGNALS, row.values, strict=True)}
        return {'key': key, 'area': row.wharf_sector, 'cohort': row.hull_class, 'due_at': row.sail_tide_limit.isoformat(),
                'evidence': trace_manifest_correction(self.barge_manifest_population, key), 'measurements': measurements,
                'indicators': explain_indicators(self.dock_stay_estimate_model.barge_manifest_reference, row),
                'estimator': self.dock_stay_estimates[key].display(), 'review': self.forecasts[key].serialize()}

    def tidal_berth_sheet_channel_audit(self):
        from .dredge_balance.service import operations_readout
        from .dock_sked.service import prepare_tidal_berth_sheet, propose_tidal_berth_sheet_line
        choices = [propose_tidal_berth_sheet_line(row, self.forecasts[key], self.manifest_correction_window.manifest_correction_frozen_at) for key, row in self.active_barge_manifests.items()]
        sheet = prepare_tidal_berth_sheet(choices, self.tidal_berth_sheet_capacity(DEFAULT_BUDGET))
        berthing_receipt_outcomes = {key: dock_stay_estimate.value for key, dock_stay_estimate in self.dock_stay_estimates.items()}
        return operations_readout(sheet, berthing_receipt_outcomes)

    def features(self):
        return describe_dock_stay_estimate_inputs(self.dock_stay_estimate_model.barge_manifest_reference)

    def dock_stay_estimate_stability(self, key):
        from .mooring_poisson.service import dock_stay_estimate_sensitivity
        barge_manifest = self.active_barge_manifests.get(key)
        return dock_stay_estimate_sensitivity(self.dock_stay_estimate_model, barge_manifest) if barge_manifest else None

    def stamps(self, key):
        from .tide_clearance.service import barge_manifest_offered_versions
        return barge_manifest_offered_versions(self.barge_manifest_population, self.barge_manifest_intake.records, key)

    def tide_clearance_signal_summary(self):
        from .dock_signals.service import drift_report
        from .tide_replay.service import tide_clearance_register
        return {'population': drift_report(self.barge_manifest_population.dock_stay_estimate_training, self.active_barge_manifests.values()),
                'cohorts': tide_clearance_register(self.active_barge_manifests.values(), self.dock_stay_estimates, self.tide_clearance_report)}

    def alternatives(self, before, after):
        from .dock_sked.service import scenario
        tidal_berth_sheet_candidates = [propose_tidal_berth_sheet_line(row, self.forecasts[key], self.manifest_correction_window.manifest_correction_frozen_at) for key, row in self.active_barge_manifests.items()]
        return scenario(tidal_berth_sheet_candidates, self.tidal_berth_sheet_capacity(before), self.tidal_berth_sheet_capacity(after))
