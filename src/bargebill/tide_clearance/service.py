from collections import Counter
from datetime import timedelta

from .contracts import BargeManifestWindowedPopulation, BargeManifestEvidence, ManifestCorrectionWindow
from .vintages import index_barge_manifests, barge_manifest_first_arrival, match_berthing_receipt, berthing_receipt_index, barge_manifest_available_at
from ..settings import HISTORIC_SNAPSHOT_HOURS


def reconstruct_barge_manifest_history(barge_manifests, berthing_receipts, manifest_correction_window: ManifestCorrectionWindow):
    historic = []
    tide_clearance_holdout = []
    live = []
    excluded = Counter()
    evidence = berthing_receipt_index(berthing_receipts)
    for key, versions in sorted(index_barge_manifests(barge_manifests).items()):
        original = barge_manifest_first_arrival(versions)
        if len({row.harbour_shift for row in versions}) > 1:
            excluded['mixed_phase_revision'] += 1
            continue
        if original.harbour_shift == 'current':
            row = barge_manifest_available_at(versions, manifest_correction_window.manifest_correction_frozen_at)
            if row is None:
                excluded['future_ticket'] += 1
            else:
                live.append(row)
            continue
        if original.declared_at >= manifest_correction_window.tide_clearance_holdout_end:
            excluded['outside_backcheck'] += 1
            continue
        dock_stay_estimate_fitting = original.declared_at < manifest_correction_window.dock_stay_estimate_fit_end
        if not dock_stay_estimate_fitting and original.declared_at < manifest_correction_window.tide_clearance_holdout_start:
            excluded['embargo'] += 1
            continue
        label_cutoff = manifest_correction_window.dock_stay_estimate_fit_end if dock_stay_estimate_fitting else manifest_correction_window.tide_clearance_holdout_end
        at_dispatch = min(label_cutoff, original.declared_at + timedelta(hours=HISTORIC_SNAPSHOT_HOURS))
        record = barge_manifest_available_at(versions, at_dispatch)
        if record is None:
            excluded['snapshot_absent'] += 1
            continue
        berthing_receipt_evidence, reason = match_berthing_receipt(record, evidence, label_cutoff)
        if berthing_receipt_evidence is None:
            excluded[reason] += 1
            continue
        (historic if dock_stay_estimate_fitting else tide_clearance_holdout).append(BargeManifestEvidence(record, berthing_receipt_evidence))
    sequence = lambda item: (item.barge_manifest.declared_at, item.barge_manifest.key)
    return BargeManifestWindowedPopulation(tuple(sorted(historic, key=sequence)), tuple(sorted(tide_clearance_holdout, key=sequence)), tuple(live), dict(excluded), manifest_correction_window)


def trace_manifest_correction(barge_manifest_population: BargeManifestWindowedPopulation, key: str):
    for role, items in [('training', barge_manifest_population.dock_stay_estimate_training), ('holdout', barge_manifest_population.tide_clearance_holdout)]:
        for pair in items:
            if pair.barge_manifest.key == key:
                return {
                    'role': role, 'revision': pair.barge_manifest.manifest_revision,
                    'snapshot_received': pair.barge_manifest.port_received.isoformat(),
                    'receipt_received': pair.berthing_receipt.port_received.isoformat(),
                    'known_target': pair.target,
                }
    for item in barge_manifest_population.active_barge_manifests:
        if item.key == key:
            return {'role': 'current', 'revision': item.manifest_revision, 'snapshot_received': item.port_received.isoformat()}
    return None


def barge_manifest_offered_versions(barge_manifest_population, barge_manifests, key):
    tidal_berth_sheet_selected = trace_manifest_correction(barge_manifest_population, key)
    events = []
    for row in sorted((r for r in barge_manifests if r.key == key), key=lambda item: (item.port_received, item.manifest_revision)):
        if row.port_received > barge_manifest_population.manifest_correction_window.manifest_correction_frozen_at:
            continue
        events.append({'revision': row.manifest_revision, 'received_at': row.port_received.isoformat(),
                       'observed_at': row.declared_at.isoformat(), 'locked': row.water_gauge_pending,
                       'selected': tidal_berth_sheet_selected is not None and tidal_berth_sheet_selected['revision'] == row.manifest_revision})
    return events


def barge_manifest_dispatch_history(barge_manifest_population, barge_manifests, wharf_sector, limit=18):
    if limit < 1 or limit > 50:
        raise ValueError('invalid_history_limit')
    candidates = sorted((row for row in barge_manifests if row.harbour_shift == 'history' and row.wharf_sector == wharf_sector),
                        key=lambda row: row.declared_at, reverse=True)
    rows = []
    for row in candidates[:limit]:
        known = next((pair for pair in (*barge_manifest_population.dock_stay_estimate_training, *barge_manifest_population.tide_clearance_holdout) if pair.barge_manifest.key == row.key), None)
        rows.append({'key': row.key, 'observed_at': row.declared_at.isoformat(),
                     'revision': row.manifest_revision, 'status': 'matured' if known else 'waiting_evidence',
                     'cohort': row.hull_class, 'impact': row.dredge_rank})
    return {'area': wharf_sector, 'rows': rows}


def compare_manifest_corrections(first, second):
    if first.key != second.key:
        raise ValueError('different_work_orders')
    if second.manifest_revision <= first.manifest_revision:
        raise ValueError('revision_not_forward')
    def tracked(ticket):
        return {'area': ticket.wharf_sector, 'cohort': ticket.hull_class, 'demand': ticket.shift_slots, 'impact': ticket.dredge_rank,
                'locked': ticket.water_gauge_pending, 'clearance': ticket.navigator_signed, 'phase': ticket.harbour_shift}
    prior, later = tracked(first), tracked(second)
    differences = [{'field': field, 'before': initial, 'after': later[field]}
                   for field, initial in prior.items() if initial != later[field]]
    if first.values != second.values:
        differences.append({'field': 'readings', 'before': len(first.values), 'after': len(second.values)})
    created, barge_manifest_received = second.declared_at - first.declared_at, second.port_received - first.port_received
    return {'key': first.key, 'from': first.manifest_revision, 'to': second.manifest_revision, 'changes': differences,
            'observed_gap_hours': round(created.total_seconds() / 3600, 6),
            'received_gap_hours': round(barge_manifest_received.total_seconds() / 3600, 6),
            'corrects_after_entry': barge_manifest_received > created}
