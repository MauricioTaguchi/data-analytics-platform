"""Offline, one-to-one reconciliation of BRL credits and issued invoices."""

import argparse
import csv
import json
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from render_reports import GUIDE, publish

HERE = Path(__file__).resolve().parent
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,63}")


@dataclass(frozen=True)
class Row:
    number: int
    invoice: str
    cents: int
    transaction: str = ""


@dataclass(frozen=True)
class Case:
    invoices: list[Row]
    receipts: list[Row]
    issues: list[str]


def read_rows(path, *, bank=False):
    columns = ["invoice_id", "amount_cents"]
    if bank:
        columns.insert(0, "transaction_id")
    source = "receipts" if bank else "invoices"
    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.reader(file, strict=True)
        if next(reader, None) != columns:
            raise ValueError(f"{source} needs header {','.join(columns)}")
        for number, cells in enumerate(reader, 2):
            if len(cells) != len(columns):
                raise ValueError(f"{source} record {number} has an unexpected column count")
            invoice, cents = cells[-2:]
            tx = cells[0] if bank else ""
            # Blank bank references are reviewable, never candidates for matching.
            if (invoice or not bank) and not IDENTIFIER.fullmatch(invoice):
                raise ValueError(f"{source} record {number} has an invalid invoice ID")
            if bank and not IDENTIFIER.fullmatch(tx):
                raise ValueError(f"receipts record {number} has an invalid transaction ID")
            if not re.fullmatch(r"[0-9]{1,12}", cents) or int(cents) == 0:
                raise ValueError(f"{source} record {number} requires positive integer cents")
            yield Row(number, invoice, int(cents), tx)


def reconcile(invoices, receipts):
    groups = defaultdict(lambda: ([], []))
    transactions = Counter()
    for invoice in invoices:
        groups[invoice.invoice][0].append(invoice)
    for receipt in receipts:
        transactions[receipt.transaction] += 1
        # Integers cannot collide with string invoice IDs, even numeric ones.
        groups[receipt.invoice or receipt.number][1].append(receipt)

    cases = []
    for issued, paid in groups.values():
        issues = []
        if not issued:
            issues.append("Unknown invoice" if paid[0].invoice else "Missing reference")
        if not paid:
            issues.append("No receipt")
        if len(issued) > 1:
            issues.append("Repeated invoice")
        if len(paid) > 1:
            issues.append("Multiple receipts")
        if any(transactions[row.transaction] > 1 for row in paid):
            issues.append("Repeated transaction")
        if len(issued) == len(paid) == 1 and issued[0].cents != paid[0].cents:
            issues.append("Amount mismatch")
        cases.append(Case(issued, paid, issues))
    return cases


def run(invoices, receipts, out):
    cases = reconcile(read_rows(invoices), read_rows(receipts, bank=True))
    if not cases:
        raise ValueError("Both inputs are empty")
    issues = Counter(issue for c in cases for issue in c.issues)
    successful = [c for c in cases if not c.issues]
    now = datetime.now(timezone.utc)
    summary = {
        "utc": now.isoformat(timespec="microseconds"),
        "sample": invoices.resolve() == HERE / "invoices.csv" and receipts.resolve() == HERE / "receipts.csv",
        "cases": len(cases),
        "matched": len(successful),
        "review": len(cases) - len(successful),
        "matched_cents": sum(c.receipts[0].cents for c in successful),
        **issues,
    }
    out.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out) as temp:
        folder = Path(temp)
        publish(folder, cases, summary)
        final = out / now.strftime("%Y%m%dT%H%M%S.%fZ")
        folder.rename(final)
    return final


def history(out, stream):
    """List completed runs without opening workbooks or source records."""
    writer = csv.writer(stream)
    keys = ["utc", "sample", "cases", "matched", "review", "matched_cents"]
    writer.writerow([*keys, *GUIDE])
    for path in sorted(out.glob("20*T*Z/summary.json")):
        entry = json.loads(path.read_text(encoding="utf-8"))
        timestamp = datetime.fromisoformat(entry["utc"]).isoformat()
        counts = [int(entry[key]) for key in keys[1:]] + [int(entry.get(key, 0)) for key in GUIDE]
        writer.writerow([timestamp, *counts])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, default=HERE, help="Directory with invoices.csv and receipts.csv")
    parser.add_argument("--out", type=Path, default=HERE / "reports")
    parser.add_argument("--history", action="store_true", help="Print existing run statistics as CSV")
    options = parser.parse_args()
    try:
        if options.history:
            history(options.out, sys.stdout)
        else:
            print(run(options.inputs / "invoices.csv", options.inputs / "receipts.csv", options.out))
    except (OSError, ValueError, KeyError, TypeError, csv.Error) as exc:
        parser.error(str(exc))
