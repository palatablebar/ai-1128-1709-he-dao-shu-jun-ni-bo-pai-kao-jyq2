from collections import defaultdict


def index_barge_manifests(barge_manifests):
    ledger = defaultdict(list)
    for item in barge_manifests:
        ledger[item.key].append(item)
    for entries in ledger.values():
        entries.sort(key=lambda item: item.manifest_revision, reverse=True)
    return ledger


def barge_manifest_available_at(versions, moment):
    for tidal_berth_sheet_candidate in versions:
        if tidal_berth_sheet_candidate.port_received <= moment and tidal_berth_sheet_candidate.declared_at <= moment:
            return tidal_berth_sheet_candidate
    return None


def barge_manifest_first_arrival(versions):
    return min(versions, key=lambda item: (item.port_received, item.manifest_revision))


def berthing_receipt_index(berthing_receipts):
    ledger = defaultdict(list)
    for result in berthing_receipts:
        ledger[result.key, result.manifest_revision].append(result)
    return {key: sorted(values, key=lambda item: (item.port_received, item.berthing_receipt_confirmed_at, item.value))
            for key, values in ledger.items()}


def match_berthing_receipt(record, results, horizon):
    tidal_berth_sheet_candidates = results.get(record.barge_manifest_identity)
    if tidal_berth_sheet_candidates is None:
        return None, 'no_receipt'
    arrived = [item for item in tidal_berth_sheet_candidates if item.port_received <= horizon]
    if not arrived:
        return None, 'late_receipt'
    valid = [item for item in arrived if item.berthing_receipt_confirmed_at > record.declared_at]
    if not valid:
        return None, 'premature_receipt'
    if len({item.value for item in valid}) != 1:
        return None, 'conflicting_receipts'
    return valid[-1], None
