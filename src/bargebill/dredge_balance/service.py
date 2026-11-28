from collections import defaultdict

from ..dock_sked.contracts import TidalBerthSheetCapacity
from ..dock_sked.service import prepare_tidal_berth_sheet, propose_tidal_berth_sheet_line
from ..tide_replay.service import review_dock_stay_estimate as make_decision
from ..mooring_poisson.service import estimate_barge_manifest_batch
from .accounting import dock_stay_estimate_observed_risk, balance_tidal_berth_sheet, settle_tidal_berth_sheet
from .contracts import Comparison, Readout


def tidal_berth_sheet_replay_shift(barge_manifest_observed):
    """泥驳适航批。"""
    manifest_correction_stamp = barge_manifest_observed.declared_at
    return (manifest_correction_stamp.date(), int((barge_manifest_observed.values[1] or 0) >= 3.5))


def tidal_berth_sheet_replay_batches(dock_stay_estimate_fit, tide_clearance_report, barge_manifest_history, tidal_berth_sheet_capacity):
    batch = tuple(barge_manifest_history)
    scores = estimate_barge_manifest_batch(dock_stay_estimate_fit, [entry.barge_manifest for entry in batch])
    route_books = {}
    for example, estimate in zip(batch, scores, strict=True):
        route_key = tidal_berth_sheet_replay_shift(example.barge_manifest)
        route_books.setdefault(route_key, []).append((example, estimate))
    for route in sorted(route_books):
        claims = route_books[route]
        anchor = max(example.barge_manifest.port_received for example, _ in claims)
        labels = {example.barge_manifest.key: example.target for example, _ in claims}
        decisions = [(example.barge_manifest, estimate, make_decision(example.barge_manifest, estimate, tide_clearance_report))
                     for example, estimate in claims]
        predicted = prepare_tidal_berth_sheet((propose_tidal_berth_sheet_line(entry, decision, anchor) for entry, _, decision in decisions), tidal_berth_sheet_capacity)
        barge_manifest_reference = prepare_tidal_berth_sheet((propose_tidal_berth_sheet_line(entry, decision, anchor, dock_stay_estimate_observed_risk(estimate.dock_stay_estimate_baseline))
                              for entry, estimate, decision in decisions), tidal_berth_sheet_capacity)
        for schedule in (predicted, barge_manifest_reference):
            balance_tidal_berth_sheet(schedule, tidal_berth_sheet_capacity)
        yield predicted, barge_manifest_reference, labels


def _aggregate(readouts):
    barge_manifest_population = defaultdict(lambda: defaultdict(int))
    for sheet in readouts:
        for group, counters in sheet.per_group.items():
            for name, delta in counters.items():
                barge_manifest_population[group][name] += delta
    return Readout(sum(sheet.tidal_berth_sheet_selected for sheet in readouts), sum(sheet.exposed for sheet in readouts),
                   sum(sheet.missed for sheet in readouts), sum(sheet.held_exposure for sheet in readouts),
                   round(sum(sheet.value for sheet in readouts), 4), {key: dict(value) for key, value in barge_manifest_population.items()})


def compare(dock_stay_estimate_fit, tide_clearance_report, barge_manifest_history, tidal_berth_sheet_capacity):
    dock_stay_estimate_model, dock_stay_estimate_baseline, gained, lost = [], [], set(), set()
    for dock_stay_estimate, prior, outcome in tidal_berth_sheet_replay_batches(dock_stay_estimate_fit, tide_clearance_report, barge_manifest_history, tidal_berth_sheet_capacity):
        dock_stay_estimate_model.append(settle_tidal_berth_sheet(dock_stay_estimate, outcome))
        dock_stay_estimate_baseline.append(settle_tidal_berth_sheet(prior, outcome))
        a = {row.propose_tidal_berth_sheet_line.key for row in dock_stay_estimate.tidal_berth_sheet_selected()}
        b = {row.propose_tidal_berth_sheet_line.key for row in prior.tidal_berth_sheet_selected()}
        gained.update(a - b)
        lost.update(b - a)
    return Comparison(_aggregate(dock_stay_estimate_model), _aggregate(dock_stay_estimate_baseline), tuple(sorted(lost)), tuple(sorted(gained)))


def districts(tidal_berth_sheet):
    from .accounting import tidal_berth_sheet_totals
    return tidal_berth_sheet_totals(tidal_berth_sheet)


def tidal_berth_sheet_budget_curve(dock_stay_estimate_fit, tide_clearance_report, barge_manifest_history, maximum=30, step=5):
    if not 0 < maximum <= 150 or step < 1:
        raise ValueError('invalid_curve_range')
    curve = []
    for amount in range(0, maximum + 1, step):
        result = compare(dock_stay_estimate_fit, tide_clearance_report, barge_manifest_history, TidalBerthSheetCapacity(amount, tuple([amount * 3] * 3), 6)).json()
        curve.append({'budget': amount, 'selected': result['model']['selected'], 'exposed': result['model']['exposed'],
                      'missed': result['model']['missed'], 'value': result['model']['value'],
                      'delta': result['delta']})
    return curve


def operations_readout(tidal_berth_sheet, berthing_receipt_outcomes):
    from .audit import tidal_berth_sheet_channel_summary, dock_stay_estimate_exposure_by_group, order_key
    accepted = tidal_berth_sheet.tidal_berth_sheet_selected()
    ordered = sorted(
        (order_key(row.propose_tidal_berth_sheet_line.tidal_berth_sheet_priority, row.propose_tidal_berth_sheet_line.tidal_berth_sheet_hours_left, row.propose_tidal_berth_sheet_line.key) for row in accepted)
    )
    return {'channels': tidal_berth_sheet_channel_summary(tidal_berth_sheet), 'groups': dock_stay_estimate_exposure_by_group(tidal_berth_sheet.rows, berthing_receipt_outcomes),
            'first_scheduled': ordered[0][2] if ordered else None,
            'last_scheduled': ordered[-1][2] if ordered else None}


def tidal_berth_sheet_physical_readout(barge_manifest, estimate, assignment, barge_manifest_reference):
    from .physical_cost import tidal_berth_sheet_dispatch_evidence
    centers = tuple(scale.center for scale in barge_manifest_reference.barge_manifest_scales)
    return tidal_berth_sheet_dispatch_evidence(barge_manifest, estimate, assignment.propose_tidal_berth_sheet_line.tidal_berth_sheet_resource_units, centers, assignment.status != 'held')
