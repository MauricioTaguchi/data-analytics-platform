"""Check published IBGE evidence and reject independently corrupted fixtures."""

import csv
from decimal import Decimal
from pathlib import Path
import shutil
import tempfile
import unittest

from verify_ibge_evidence import verify


SOURCE = Path(__file__).resolve().parent
MONTHLY = "ibge-books-monthly-2025.csv"
ANNUAL = "ibge-retail-2025.csv"
SNAPSHOT = "ibge-sidra-8882-books-2025.json"
ANNUAL_SNAPSHOT = "ibge-sidra-8882-annual-2025.json"
FILES = (MONTHLY, ANNUAL, SNAPSHOT, ANNUAL_SNAPSHOT)


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.restore_fixtures()

    def restore_fixtures(self):
        for filename in FILES:
            shutil.copyfile(SOURCE / filename, self.folder / filename)

    def change_rows(self, filename, change):
        path = self.folder / filename
        with path.open(encoding="utf-8", newline="") as source:
            reader = csv.DictReader(source)
            fields = reader.fieldnames
            rows = list(reader)
        change(rows)
        with path.open("w", encoding="utf-8", newline="") as target:
            writer = csv.DictWriter(target, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)

    def test_published_evidence_reproduces_the_analytical_findings(self):
        result = verify(self.folder)
        annual = result["annual"]
        monthly = result["monthly"]
        self.assertEqual(annual["activity_count"], 8)
        self.assertEqual(annual["qualifying_activity_ids"], ["6"])
        self.assertEqual(annual["books"], {
            "nominal_revenue_change_pct": "4.8",
            "sales_volume_change_pct": "-0.9",
            "gap_pp": "5.7",
        })
        self.assertEqual(monthly["observation_count"], 12)
        self.assertEqual(monthly["qualifying_months"], [
            "2025-01", "2025-02", "2025-04", "2025-06", "2025-09", "2025-12",
        ])
        self.assertEqual(monthly["longest_qualifying_streak"], ["2025-01", "2025-02"])
        self.assertEqual(monthly["both_rising_months"], [
            "2025-05", "2025-07", "2025-08", "2025-10", "2025-11",
        ])
        # March has a positive arithmetic gap, but both rates are negative.
        self.assertEqual(monthly["both_falling_months"], ["2025-03"])
        self.assertNotIn("2025-03", monthly["qualifying_months"])

    def test_all_annual_rates_compared_and_vintage_differences_reported(self):
        result = verify(self.folder)
        self.assertIn(ANNUAL_SNAPSHOT, result["files_sha256"])
        annual = result["annual"]
        self.assertEqual(annual["rates_compared"], 16)
        self.assertEqual(annual["rates_matching_sidra"], 14)
        self.assertEqual(annual["vintage_differences"], [
            {"activity_id": "4", "sidra_category": "2759", "measure": "nominal_revenue_change_pct",
             "published_pct": "4.0", "sidra_pct": "4.1", "difference_pp": "0.1"},
            {"activity_id": "4", "sidra_category": "2759", "measure": "sales_volume_change_pct",
             "published_pct": "4.5", "sidra_pct": "4.6", "difference_pp": "0.1"},
        ])

    def test_annual_snapshot_must_match_the_reviewed_source(self):
        path = self.folder / ANNUAL_SNAPSHOT
        path.write_bytes(path.read_bytes() + b"\n")
        with self.assertRaisesRegex(ValueError, "annual SIDRA"):
            verify(self.folder)

    def test_rate_change_with_valid_gap_rejected_for_each_activity(self):
        # Even replacing activity 4 with its newer rates preserves its gap but changes the release.
        def shift(row):
            for field in ("nominal_revenue_change_pct", "sales_volume_change_pct"):
                row[field] = str(Decimal(row[field]) + Decimal("0.1"))

        for index in range(8):
            with self.subTest(activity=index + 1):
                self.restore_fixtures()
                self.change_rows(ANNUAL, lambda rows: shift(rows[index]))
                with self.assertRaisesRegex(ValueError, "Unexpected annual"):
                    verify(self.folder)

    def test_annual_activity_names_are_checked_by_category(self):
        self.change_rows(ANNUAL, lambda rows: rows[0].update(activity_pt=rows[1]["activity_pt"]))
        with self.assertRaisesRegex(ValueError, "activity name"):
            verify(self.folder)

    def test_corrupted_frozen_source_is_rejected(self):
        path = self.folder / SNAPSHOT
        path.write_bytes(path.read_bytes() + b"\n")
        with self.assertRaises(ValueError):
            verify(self.folder)

    def test_changed_monthly_observation_is_rejected(self):
        self.change_rows(MONTHLY, lambda rows: rows[0].update(
            nominal_revenue_change_pct="4.9",
        ))
        with self.assertRaises(ValueError):
            verify(self.folder)

    def test_missing_duplicate_or_reordered_month_is_rejected(self):
        changes = {
            "missing": lambda rows: rows.pop(),
            "duplicate": lambda rows: rows[1].update(month=rows[0]["month"]),
            "reordered": lambda rows: rows.reverse(),
        }
        for case, change in changes.items():
            with self.subTest(case=case):
                self.restore_fixtures()
                self.change_rows(MONTHLY, change)
                with self.assertRaises(ValueError):
                    verify(self.folder)

    def test_monthly_schema_change_is_rejected(self):
        path = self.folder / MONTHLY
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace("month,", "period,", 1), encoding="utf-8")
        with self.assertRaises(ValueError):
            verify(self.folder)

    def test_annual_books_must_agree_with_december_year_to_date(self):
        # Keep the arithmetic gap valid so only the independent cross-check fails.
        self.change_rows(ANNUAL, lambda rows: rows[5].update(
            nominal_revenue_change_pct="4.9", gap_pp="5.8",
        ))
        with self.assertRaises(ValueError):
            verify(self.folder)

    def test_incorrect_gap_is_rejected(self):
        self.change_rows(ANNUAL, lambda rows: rows[0].update(gap_pp="4.7"))
        with self.assertRaises(ValueError):
            verify(self.folder)

    def test_annual_country_and_comparison_period_cannot_drift(self):
        changes = {"country": "Argentina", "year": "2026", "comparison_year": "2023"}
        for column, value in changes.items():
            with self.subTest(column=column):
                self.restore_fixtures()
                self.change_rows(ANNUAL, lambda rows: rows[0].update({column: value}))
                with self.assertRaises(ValueError):
                    verify(self.folder)

    def test_missing_or_duplicate_annual_activity_is_rejected(self):
        changes = {
            "missing": lambda rows: rows.pop(),
            "duplicate": lambda rows: rows[1].update(activity_id="1"),
        }
        for case, change in changes.items():
            with self.subTest(case=case):
                self.restore_fixtures()
                self.change_rows(ANNUAL, change)
                with self.assertRaises(ValueError):
                    verify(self.folder)

    def test_nonfinite_rates_are_rejected(self):
        for filename in (MONTHLY, ANNUAL):
            for value in ("NaN", "Infinity", "-Infinity"):
                with self.subTest(filename=filename, value=value):
                    self.restore_fixtures()
                    self.change_rows(filename, lambda rows: rows[0].update(
                        nominal_revenue_change_pct=value,
                    ))
                    with self.assertRaises(ValueError):
                        verify(self.folder)


if __name__ == "__main__":
    unittest.main()
