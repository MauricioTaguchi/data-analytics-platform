"""Rebuild the Brazil 2025 retail activity extract from the December IBGE release."""

import argparse
import csv
from decimal import Decimal
from io import BytesIO
from pathlib import Path
import re
import sys
from urllib.request import urlopen

from openpyxl import load_workbook


SOURCE = "https://ftp.ibge.gov.br/Comercio_e_Servicos/Pesquisa_Mensal_de_Comercio/Tabelas/2025"


def read_table(number, source_dir):
    filename = f"pmc_202512_{number:02}.xlsx"
    if source_dir is None:
        with urlopen(f"{SOURCE}/{filename}", timeout=30) as response:
            source = BytesIO(response.read())
    else:
        source = source_dir / filename

    workbook = load_workbook(source, data_only=True, read_only=True)
    try:
        sheet = workbook[f"Tabela {number}"]
        if (sheet["A3"].value, sheet["H5"].value, sheet["J6"].value) != (
            "Dezembro 2025 - Variação (%)", "Acumulado no ano (3)", "JAN-DEZ",
        ):
            raise ValueError(f"Unexpected release or period in {filename}")
        activities = {}
        for row in sheet.iter_rows(min_row=7, max_col=10, values_only=True):
            label, value = row[0], row[9]
            match = re.fullmatch(r"([1-8])\.\s+(.+)", str(label).strip())
            if match:
                code, name = int(match[1]), match[2]
                if code in activities or not isinstance(value, (int, float)):
                    raise ValueError(f"Duplicate activity or missing observation in {filename}: {label}")
                activities[code] = (name, Decimal(str(value)))
        if set(activities) != set(range(1, 9)):
            raise ValueError(f"Expected IBGE activities 1 through 8 in {filename}")
        return activities
    finally:
        workbook.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", type=Path, help="Read previously downloaded workbooks from this directory")
    args = parser.parse_args()
    revenue = read_table(6, args.source_dir)
    volume = read_table(1, args.source_dir)
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(["country", "year", "comparison_year", "activity_id", "activity_pt",
                     "nominal_revenue_change_pct", "sales_volume_change_pct", "gap_pp"])
    for code in sorted(revenue):
        name, nominal_rate = revenue[code]
        volume_name, volume_rate = volume[code]
        if name != volume_name:
            raise ValueError(f"IBGE activity labels differ across source tables for code {code}")
        writer.writerow(["Brazil", 2025, 2024, code, name, f"{nominal_rate:.1f}",
                         f"{volume_rate:.1f}", f"{nominal_rate - volume_rate:.1f}"])


if __name__ == "__main__":
    main()
