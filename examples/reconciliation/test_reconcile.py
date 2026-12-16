import csv
import io
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from openpyxl import load_workbook

from reconcile import HERE, Row, history, read_rows, reconcile, run


class TestReconciliation(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.out = Path(work.name)

    def example(self):
        return run(HERE / "invoices.csv", HERE / "receipts.csv", self.out)

    def test_exports_preserve_all_rows_and_exclude_ids(self):
        folder = self.example()
        stats = json.loads((folder / "summary.json").read_text())
        self.assertEqual((stats["cases"], stats["matched"], stats["review"]), (9, 2, 7))
        self.assertEqual(stats["matched_cents"], 48000)
        self.assertEqual(stats["No receipt"], 2)
        self.assertEqual(stats["Amount mismatch"], 1)
        self.assertEqual(stats["Repeated invoice"], 1)
        self.assertEqual(stats["Multiple receipts"], 1)
        book = load_workbook(folder / "evidence.xlsx")
        rows = list(book["Evidence"].values)[1:]
        self.assertCountEqual(
            [(r[3], r[4]) for r in rows], [(s, n) for s in ("invoices", "receipts") for n in range(2, 10)]
        )
        self.assertEqual(sum(r[1] == "Matched" for r in rows), 4)
        text = str(rows) + str(stats) + (folder / "index.html").read_text()
        self.assertIn("Synthetic sample", text)
        self.assertNotIn("TX-01", text)
        self.assertNotIn("INV-B", text)
        self.assertIn("BRL 480.00", text)
        self.assertTrue((folder / "summary.pdf").read_bytes().startswith(b"%PDF"))

    def test_same_amount_different_references_never_join(self):
        a, b = reconcile([Row(2, "A", 99)], [Row(2, "B", 99, "TX")])
        self.assertEqual(a.issues, ["No receipt"])
        self.assertEqual(b.issues, ["Unknown invoice"])

    def test_reused_transaction_blocks_every_affected_reference(self):
        cases = reconcile([Row(2, "A", 1), Row(3, "B", 2)], [Row(2, "A", 1, "X"), Row(3, "B", 2, "X")])
        self.assertEqual([c.issues for c in cases], [["Repeated transaction"]] * 2)

    def test_missing_references_stay_separate(self):
        cases = reconcile([], [Row(2, "", 15, "T1"), Row(3, "", 15, "T2")])
        self.assertEqual([c.issues for c in cases], [["Missing reference"]] * 2)

    def test_duplicate_receipts_preserve_multiple_review_flags(self):
        (case,) = reconcile([Row(2, "A", 3100)], [Row(2, "A", 3100, "X"), Row(3, "A", 3100, "X")])
        self.assertCountEqual(case.issues, ["Multiple receipts", "Repeated transaction"])

    def test_invalid_data_never_leaves_a_run(self):
        for row in ["A,1.01", "A,-3", "A,0", "A,1e3", "A,100,extra", ",99", "=A1,90", " A,1"]:
            with self.subTest(row=row), self.assertRaises(ValueError):
                source = self.out / "invalid.csv"
                source.write_text("invoice_id,amount_cents\n" + row)
                run(source, HERE / "receipts.csv", self.out / "output")
        self.assertFalse((self.out / "output").exists())

    def test_bom_and_leading_zeroes(self):
        source = self.out / "source.csv"
        source.write_text("invoice_id,amount_cents\n001,55", encoding="utf-8-sig")
        self.assertEqual(list(read_rows(source)), [Row(2, "001", 55)])

    def test_report_failure_keeps_previous_history_intact(self):
        previous = self.example()
        with patch("reconcile.publish", side_effect=OSError), self.assertRaises(OSError):
            self.example()
        self.assertEqual(list(self.out.iterdir()), [previous])

    def test_exact_pair_and_blank_file_are_handled(self):
        inv = self.out / "invoices.csv"
        bank = self.out / "receipts.csv"
        inv.write_text("invoice_id,amount_cents\n")
        bank.write_text("transaction_id,invoice_id,amount_cents\n")
        with self.assertRaises(ValueError):
            run(inv, bank, self.out)
        inv.write_text("invoice_id,amount_cents\n001,1234567")
        bank.write_text("transaction_id,invoice_id,amount_cents\nABC,001,1234567")
        folder = run(inv, bank, self.out)
        summary = json.loads((folder / "summary.json").read_text())
        self.assertFalse(summary["sample"])
        self.assertEqual(summary["review"], 0)
        self.assertIn("BRL 12,345.67", (folder / "index.html").read_text())

    def test_history_keeps_both_runs_and_zero_counts(self):
        self.example()
        self.example()
        stream = io.StringIO()
        history(self.out, stream)
        rows = list(csv.DictReader(io.StringIO(stream.getvalue())))
        self.assertEqual(len(rows), 2)
        self.assertNotEqual(rows[0]["utc"], rows[1]["utc"])
        self.assertEqual(rows[1]["sample"], "1")
        self.assertEqual(rows[1]["Repeated transaction"], "0")
        self.assertEqual(rows[1]["Missing reference"], "1")


if __name__ == "__main__":
    unittest.main()
