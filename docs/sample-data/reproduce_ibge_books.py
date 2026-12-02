"""Rebuild monthly books and stationery rates from the frozen 2025 SIDRA series."""
import argparse
import csv
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import sys
from urllib.request import urlopen


FOLDER = Path(__file__).resolve().parent
SNAPSHOT = FOLDER / "ibge-sidra-8882-books-2025.json"
SHA256 = "405274c1c7198a51c3d8d7c46fa02554770620d85c4ec5270ba578d90ca70188"
URL = (
    "https://servicodados.ibge.gov.br/api/v3/agregados/8882/periodos/202501-202512/"
    "variaveis/11709%7C11710?localidades=N1%5Ball%5D&classificacao=11046%5B56733,56734%5D%7C85%5B103156%5D"
)
MONTHS = tuple(f"2025{month:02d}" for month in range(1, 13))
REVENUE, VOLUME = "56733", "56734"
MONTHLY, YEAR_TO_DATE = "11709", "11710"


def series(raw):
    result = {}
    for measure in json.loads(raw):
        if measure["unidade"] != "%":
            raise ValueError("Expected percentage rates in SIDRA table 8882")
        for item in measure["resultados"]:
            classifications = {group["id"]: list(group["categoria"]) for group in item["classificacoes"]}
            index, = classifications["11046"]
            observation, = item["series"]
            period = observation["serie"]
            key = (measure["id"], index)
            if (key in result or classifications["85"] != ["103156"]
                    or observation["localidade"]["id"] != "1" or observation["localidade"]["nivel"]["id"] != "N1"
                    or set(period) != set(MONTHS)):
                raise ValueError("Unexpected geography, activity, time coverage or repeated series")
            values = {month: Decimal(period[month]) for month in MONTHS}
            if not all(value.is_finite() for value in values.values()):
                raise ValueError("Non-finite rate in the books and stationery series")
            result[key] = values
    if set(result) != {(measure, index) for measure in (MONTHLY, YEAR_TO_DATE) for index in (REVENUE, VOLUME)}:
        raise ValueError("Expected monthly and year-to-date rates for revenue and sales volume")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-live", action="store_true", help="Check the four source series against SIDRA")
    args = parser.parse_args()
    raw = SNAPSHOT.read_bytes()
    if hashlib.sha256(raw).hexdigest() != SHA256:
        raise ValueError("The saved SIDRA response differs from the reviewed snapshot")
    rates = series(raw)
    if args.check_live:
        with urlopen(URL, timeout=30) as response:
            if series(response.read()) != rates:
                raise ValueError("SIDRA observations have changed since the 2 December 2026 snapshot")
    with (FOLDER / "ibge-retail-2025.csv").open(encoding="utf-8", newline="") as source:
        books, = [row for row in csv.DictReader(source) if row["activity_id"] == "6"]
    for index, column in ((REVENUE, "nominal_revenue_change_pct"), (VOLUME, "sales_volume_change_pct")):
        if rates[YEAR_TO_DATE, index]["202512"] != Decimal(books[column]):
            raise ValueError("The December year-to-date rate differs from the annual study")
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(["month", "nominal_revenue_change_pct", "sales_volume_change_pct"])
    for month in MONTHS:
        writer.writerow([f"{month[:4]}-{month[4:]}", rates[MONTHLY, REVENUE][month], rates[MONTHLY, VOLUME][month]])


if __name__ == "__main__":
    main()
