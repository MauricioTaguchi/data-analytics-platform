"""Verify the published IBGE case offline and emit its calculated evidence as JSON."""

import argparse
import csv
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import sys

import reproduce_ibge_books as books


FOLDER = Path(__file__).resolve().parent
MONTHLY_FILE = "ibge-books-monthly-2025.csv"
ANNUAL_FILE = "ibge-retail-2025.csv"
SNAPSHOT_FILE = "ibge-sidra-8882-books-2025.json"
RATE_COLUMNS = ("nominal_revenue_change_pct", "sales_volume_change_pct")


def read_rows(path, columns):
    with path.open(encoding="utf-8", newline="") as source:
        reader = csv.DictReader(source)
        if reader.fieldnames != list(columns):
            raise ValueError(f"Unexpected CSV columns in {path.name}")
        rows = list(reader)
    if any(set(row) != set(columns) or any(value is None for value in row.values()) for row in rows):
        raise ValueError(f"Incomplete or extra CSV fields in {path.name}")
    return rows


def rate(value):
    try:
        number = Decimal(value)
    except InvalidOperation as error:
        raise ValueError(f"Invalid percentage rate: {value!r}") from error
    if not number.is_finite():
        raise ValueError("Percentage rates must be finite")
    return number


def verify(folder=FOLDER):
    folder = Path(folder)
    raw = (folder / SNAPSHOT_FILE).read_bytes()
    if hashlib.sha256(raw).hexdigest() != books.SHA256:
        raise ValueError("The saved SIDRA response differs from the reviewed snapshot")
    rates = books.series(raw)
    monthly = read_rows(folder / MONTHLY_FILE, ("month", *RATE_COLUMNS))
    expected_months = [f"{month[:4]}-{month[4:]}" for month in books.MONTHS]
    if [row["month"] for row in monthly] != expected_months:
        raise ValueError("Expected all twelve unique months of 2025 in chronological order")

    qualifying, both_rising, both_falling, current, longest = [], [], [], [], []
    for row, period in zip(monthly, books.MONTHS):
        revenue, volume = (rate(row[column]) for column in RATE_COLUMNS)
        if (revenue, volume) != (rates[books.MONTHLY, books.REVENUE][period],
                                 rates[books.MONTHLY, books.VOLUME][period]):
            raise ValueError(f"Published monthly rates differ from SIDRA for {row['month']}")
        month = row["month"]
        if revenue > 0 and volume < 0:
            qualifying.append(month)
            current.append(month)
            if len(current) > len(longest):
                longest = current.copy()
        else:
            current = []
        if revenue > 0 and volume > 0:
            both_rising.append(month)
        if revenue < 0 and volume < 0:
            both_falling.append(month)

    annual = read_rows(folder / ANNUAL_FILE, (
        "country", "year", "comparison_year", "activity_id", "activity_pt", *RATE_COLUMNS, "gap_pp",
    ))
    if len(annual) != 8 or {row["activity_id"] for row in annual} != {str(i) for i in range(1, 9)}:
        raise ValueError("Expected eight unique retail activities, with IDs 1 through 8")
    annual_qualifying, annual_books = [], None
    for row in annual:
        if (row["country"], row["year"], row["comparison_year"]) != ("Brazil", "2025", "2024"):
            raise ValueError("Annual observations must compare Brazil 2025 with 2024")
        if not row["activity_pt"].strip():
            raise ValueError("Annual activity labels must not be empty")
        revenue, volume = (rate(row[column]) for column in RATE_COLUMNS)
        gap = rate(row["gap_pp"])
        if gap != revenue - volume:
            raise ValueError(f"Incorrect percentage-point gap for activity {row['activity_id']}")
        if revenue > 0 and volume < 0:
            annual_qualifying.append(row["activity_id"])
        if row["activity_id"] == "6":
            if (revenue, volume) != (rates[books.YEAR_TO_DATE, books.REVENUE]["202512"],
                                     rates[books.YEAR_TO_DATE, books.VOLUME]["202512"]):
                raise ValueError("The December year-to-date rate differs from the annual study")
            annual_books = dict(zip((*RATE_COLUMNS, "gap_pp"), map(str, (revenue, volume, gap))))

    return {
        "schema_version": 1,
        "status": "verified",
        "source": {"url": books.URL, "snapshot_retrieved_on": "2026-12-02"},
        "files_sha256": {
            name: hashlib.sha256((folder / name).read_bytes()).hexdigest()
            for name in (SNAPSHOT_FILE, MONTHLY_FILE, ANNUAL_FILE)
        },
        "monthly": {
            "observation_count": len(monthly),
            "qualifying_months": qualifying,
            "longest_qualifying_streak": longest,
            "both_rising_months": both_rising,
            "both_falling_months": both_falling,
        },
        "annual": {
            "activity_count": len(annual),
            "qualifying_activity_ids": sorted(annual_qualifying),
            "books": annual_books,
        },
        "verification_scope": {
            "monthly": "Published rates match the checksum-verified, frozen SIDRA response.",
            "annual": "Eight-activity CSV consistency; books rates also match SIDRA December year-to-date.",
            "limits": [
                "Other annual activities are not independently checked against source workbooks by this command.",
                "This is a historical snapshot check, not a check of the latest IBGE release.",
                "National sector observations do not establish store-level impact or realized savings.",
            ],
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Save JSON evidence after all checks pass; otherwise print it")
    args = parser.parse_args()
    try:
        evidence = verify()
    except (ValueError, OSError) as error:
        parser.exit(1, f"IBGE evidence verification failed: {error}\n")
    rendered = json.dumps(evidence, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)


if __name__ == "__main__":
    main()
