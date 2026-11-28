from collections import defaultdict
import csv
from io import StringIO
from itertools import groupby
from operator import attrgetter
from pathlib import Path

from .contracts import BargeManifestIntake, BargeManifestRejection
from .csvio import READING_FIELDS, RECEIPT_FIELDS, barge_manifest_csv_stream, inbound_key, parse_berthing_receipt, parse_barge_manifest, barge_manifest_layout_matches


def _decode(text, barge_manifest_columns, decode, receipt_book=False):
    table = barge_manifest_csv_stream(StringIO(text), barge_manifest_columns)
    good, invalid = [], []
    try:
        for cells in table:
            record_id = inbound_key(cells)
            if not barge_manifest_layout_matches(cells):
                invalid.append(BargeManifestRejection(table.line_num, record_id, 'invalid_columns'))
                continue
            try:
                good.append((table.line_num, decode(cells)))
            except ValueError as failure:
                invalid.append(BargeManifestRejection(table.line_num, record_id, str(failure)))
    except csv.Error as failure:
        kind = 'malformed_receipts' if receipt_book else 'malformed_csv'
        raise ValueError(f'{kind} at line {table.line_num}') from failure
    return good, invalid


def _resolve_release(revisions):
    approved, inconsistent = [], []
    retry_count = 0
    for _, lines in groupby(revisions, key=lambda pair: pair[1].manifest_revision):
        first_line, claimed = next(lines)
        dissent_found = False
        for line, contender in lines:
            if dissent_found or contender != claimed:
                if not dissent_found:
                    inconsistent.append(BargeManifestRejection(first_line, claimed.key, 'conflicting_revision'))
                dissent_found = True
                inconsistent.append(BargeManifestRejection(line, contender.key, 'conflicting_revision'))
            else:
                retry_count += 1
        if not dissent_found:
            approved.append(claimed)
    return approved if not inconsistent else [], inconsistent, retry_count


def import_barge_manifests(text):
    entries, invalid = _decode(text, READING_FIELDS, parse_barge_manifest)
    ledgers = defaultdict(list)
    for ticket_line, barge_manifest in entries:
        ledgers[barge_manifest.key].append((ticket_line, barge_manifest))
    verified = []
    repeated = 0
    for key in sorted(ledgers):
        ordered = sorted(ledgers[key], key=lambda pair: pair[1].manifest_revision)
        accepted, barge_manifest_rejections, barge_manifest_retries = _resolve_release(ordered)
        verified.extend(accepted)
        invalid.extend(barge_manifest_rejections)
        repeated += barge_manifest_retries
    return BargeManifestIntake(tuple(verified), tuple(sorted(invalid, key=attrgetter('line'))), repeated)


def import_berthing_receipts(text):
    valid, barge_manifest_rejections = _decode(text, RECEIPT_FIELDS, parse_berthing_receipt, receipt_book=True)
    return tuple(result for _, result in valid), tuple(barge_manifest_rejections)


def load_barge_manifest_packet(directory: Path):
    release_book = directory.joinpath('barge_manifests.csv').read_text(encoding='utf-8')
    result_book = directory.joinpath('tide_clearance_receipts.csv').read_text(encoding='utf-8')
    confirmed, failures = import_berthing_receipts(result_book)
    return import_barge_manifests(release_book), confirmed, failures
