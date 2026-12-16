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
ANNUAL_SNAPSHOT = "ibge-sidra-8882-annual-2025.json"
ANNUAL_SHA256 = "7bf7683c6aa32a5319c8a0c20ea75128792af7a80c1158a01a061acc4f89dcd4"
# Map the workbook's top-level rows to SIDRA classification 85. Exclude overlapping subgroups.
ACTIVITIES = dict(enumerate(("90671", "90672", "90673", "2759", "103155", "103156", "103157", "103158"), 1))
ANNUAL_URL = (
    "https://servicodados.ibge.gov.br/api/v3/agregados/8882/periodos/202512/"
    "variaveis/11710?localidades=N1%5Ball%5D&classificacao=11046%5B56733,56734%5D%7C85%5B"
    + ",".join(ACTIVITIES.values()) + "%5D"
)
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


def annual_series(raw):
    """Read both national December year-to-date rates for each of the eight activities."""
    if hashlib.sha256(raw).hexdigest() != ANNUAL_SHA256:
        raise ValueError("The saved annual SIDRA response differs from the reviewed snapshot")
    measure, = json.loads(raw)
    if measure["id"] != books.YEAR_TO_DATE or measure["unidade"] != "%":
        raise ValueError("Expected year-to-date percentage rates")
    result = {}
    for item in measure["resultados"]:
        groups = {group["id"]: group["categoria"] for group in item["classificacoes"]}
        index, = groups["11046"]
        activity, = groups["85"]
        observation, = item["series"]
        place = observation["localidade"]
        if place["id"] != "1" or place["nivel"]["id"] != "N1" or set(observation["serie"]) != {"202512"}:
            raise ValueError("Expected national rates for December 2025")
        key = (activity, index)
        if key in result:
            raise ValueError(f"Duplicate annual rate for {key}")
        result[key] = (groups["85"][activity], rate(observation["serie"]["202512"]))
    if set(result) != {(a, i) for a in ACTIVITIES.values() for i in (books.REVENUE, books.VOLUME)}:
        raise ValueError("Expected the 16 annual rates for the eight top-level activities")
    return result


def compare_annual_row(row, published, source):
    """Keep the rates from the original release and surface known vintage differences."""
    activity = ACTIVITIES[int(row["activity_id"])]
    differences = []
    for column, index, value in zip(RATE_COLUMNS, (books.REVENUE, books.VOLUME), published):
        name, sidra = source[activity, index]
        # The workbook omits one comma present in SIDRA's grocery sector label.
        if activity == "90672":
            name = name.replace("alimentícios, bebidas", "alimentícios bebidas")
        if row["activity_pt"] != name:
            raise ValueError(f"Wrong workbook activity name for SIDRA category {activity}")
        if value != sidra:
            differences.append({
                "activity_id": row["activity_id"], "sidra_category": activity, "measure": column,
                "published_pct": str(value), "sidra_pct": str(sidra), "difference_pp": str(sidra - value),
            })
        if activity == "2759":
            # Preserve the two rates independently reproduced from the December 2025 workbooks.
            expected = {books.REVENUE: Decimal("4.0"), books.VOLUME: Decimal("4.5")}[index]
        else:
            expected = sidra
        if value != expected:
            raise ValueError(f"Unexpected annual {column} for SIDRA category {activity}")
    return differences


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
    annual_rates = annual_series((folder / ANNUAL_SNAPSHOT).read_bytes())
    differences = []
    annual_qualifying, annual_books = [], None
    for row in annual:
        if (row["country"], row["year"], row["comparison_year"]) != ("Brazil", "2025", "2024"):
            raise ValueError("Annual observations must compare Brazil 2025 with 2024")
        if not row["activity_pt"].strip():
            raise ValueError("Annual activity labels must not be empty")
        revenue, volume = (rate(row[column]) for column in RATE_COLUMNS)
        differences.extend(compare_annual_row(row, (revenue, volume), annual_rates))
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
        "annual_source": {"url": ANNUAL_URL, "snapshot_retrieved_on_utc": "2026-12-16"},
        "files_sha256": {
            name: hashlib.sha256((folder / name).read_bytes()).hexdigest()
            for name in (SNAPSHOT_FILE, ANNUAL_SNAPSHOT, MONTHLY_FILE, ANNUAL_FILE)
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
            "rates_compared": len(annual_rates),
            "rates_matching_sidra": len(annual_rates) - len(differences),
            "vintage_differences": differences,
        },
        "verification_scope": {
            "monthly": "Published rates match the checksum-verified, frozen SIDRA response.",
            "annual": "All eight activities are compared to frozen December year-to-date rates. Original workbook values are retained.",
            "limits": [
                "Run reproduce_ibge_retail.py to rebuild the annual release directly from the two workbooks.",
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
