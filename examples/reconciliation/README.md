# Which receipts can be reconciled automatically?

Two payments of BRL 240 each belong to two different invoices. Both count. A third invoice has two receipts against it, which might be a duplicate charge or two installments. That entire group needs review.

This standalone Python example compares two local CSV exports. It runs offline after installation and uses synthetic records by default. It does not post entries, initiate payments or update the DataFlow application.

## Run the example

From this directory with Python 3.12, use an isolated environment.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python reconcile.py
python reconcile.py --history
python -m unittest -v
```

In Windows PowerShell, activate with `./.venv/Scripts/Activate.ps1`. Open `index.html` in the printed run directory. Expand a reason to see what to check next. The sample produces **9 cases, 2 matches worth BRL 480.00 and 7 cases to review**. Case counts group source rows by invoice reference.

| Local file | What it contains |
|---|---|
| `index.html` | Indicators, expandable guidance and report links |
| `evidence.xlsx` | Overview and filterable source records. Filter Decision to Review and group by Case. Record 1 is the CSV header. |
| `summary.pdf` | One-page review brief |
| `summary.json` | Aggregate counts and matched cents. Each run gets its own UTC directory. |

## Compare another pair of exports

Use `python reconcile.py --inputs /path/to/csvs --out /private/reports`. Provide both files with these exact UTF-8, comma-separated headers.

| Filename | Header |
|---|---|
| `invoices.csv` | `invoice_id,amount_cents` |
| `receipts.csv` | `transaction_id,invoice_id,amount_cents` |

Use positive integer BRL cents, up to 12 digits. IDs are case-sensitive and keep leading zeroes. Use 1 to 64 ASCII characters starting with a letter or digit, followed by letters, digits, dots, underscores, slashes or hyphens. Only a receipt's invoice reference may be blank.

A match requires a unique invoice row, exactly one receipt naming it, a globally unique bank transaction ID and equal cents. A missing reference stays separate even if its amount matches an unpaid invoice. Repeated transaction IDs block all affected groups. Multiple receipts and repeated invoices are held for manual review. A group can have multiple flags. The matched total counts each matched pair once. Verify settlement independently.

Run `python reconcile.py --out /private/reports --history` to compare aggregate counts across successful runs, including counts by reason. The sample column is 1 for the bundled input paths and 0 for other paths. Keep the original input pair for each review. Workbook record numbers refer to the order of that particular export. Reports omit identifiers, but the workbook still contains individual amounts. Keep exports and results private and outside version control. To retain only run history, keep each run's `summary.json` in its original directory.

This small example assumes one currency and one payment per invoice. Refunds, partial allocations, fees, missing exchange rates and accounting cutoffs require explicit rules before operational use. Use separate input directories for different businesses.
