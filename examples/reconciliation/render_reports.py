"""Render only controlled labels, aggregate counts and numeric evidence."""

import json
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas

INK = "132B44"
TEAL = "007669"
AMBER = "A44D00"
GUIDE = {
    "Repeated invoice": "Verify the original invoice and remove any duplicate export.",
    "Repeated transaction": "Trace the bank ID across all affected cases.",
    "Multiple receipts": "Check for repeat charges or installments before posting.",
    "Missing reference": "Request the invoice ID from the payer.",
    "Unknown invoice": "Find the missing invoice or correct the reference.",
    "No receipt": "Check the payment window and any unreferenced receipts.",
    "Amount mismatch": "Confirm the amount and investigate partial payments.",
}


def workbook(path, cases, metrics):
    book = Workbook()
    summary = book.active
    summary.title = "Overview"
    summary.append(["Reconciliation", "Result"])
    for key, value in metrics:
        summary.append([key, value])
    evidence = book.create_sheet("Evidence")
    evidence.append(["Case", "Decision", "Reason", "Source CSV", "Record", "BRL cents"])
    for number, case in enumerate(cases, 1):
        for source, rows in [("invoices", case.invoices), ("receipts", case.receipts)]:
            for item in rows:
                evidence.append(
                    [
                        number,
                        "Review" if case.issues else "Matched",
                        " / ".join(case.issues),
                        source,
                        item.number,
                        item.cents,
                    ]
                )
    evidence.auto_filter.ref = evidence.dimensions
    for sheet, widths in [(summary, [30, 32]), (evidence, [10, 16, 72, 19, 12, 18])]:
        sheet.freeze_panes = "A2"
        sheet.row_dimensions[1].height = 24
        for cell, width in zip(sheet[1], widths, strict=True):
            sheet.column_dimensions[cell.column_letter].width = width
            cell.fill = PatternFill("solid", fgColor=INK)
            cell.font = Font(color="FFFFFF", bold=True)
    book.save(path)


def pdf(path, when, metrics, flags, source):
    doc = Canvas(str(path), pagesize=A4)
    doc.setTitle("DataFlow | Receipt reconciliation")
    doc.setAuthor("DataFlow")

    def label(x, top, text, size=10, color=INK, bold=False):
        doc.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        doc.setFillColor(HexColor("#" + color))
        doc.drawString(x, A4[1] - top, str(text))

    label(40, 58, "DATAFLOW   /   RECONCILIATION", 10, TEAL, True)
    label(40, 102, "Which payments need review?", 25, bold=True)
    label(40, 130, f"{source}    /    {when}")
    for i, (key, value) in enumerate(metrics):
        x, y = 40 + (i % 2) * 265, 180 + (i // 2) * 65
        label(x, y, key)
        label(x, y + 25, value, 18, AMBER if key == "Cases to review" else TEAL, True)
    label(40, 332, "Review queue", 16, bold=True)
    label(40, 354, "One case can have several flags. The matched total excludes every flagged case.")
    for i, (reason, count) in enumerate(flags):
        y = 397 + 42 * i
        label(40, y, count, 13, AMBER, True)
        label(96, y, reason, 11, bold=True)
        label(96, y + 16, GUIDE[reason])
    if not flags:
        label(40, 397, "All invoice references and amounts matched one to one.")
    label(40, 742, "How to review", 12, bold=True)
    label(40, 764, "In the Excel Evidence sheet, filter Decision to Review. Follow each source record to its CSV.")
    label(40, 781, "A match checks references and cents only. Confirm settlement separately.")
    doc.save()


def publish(folder: Path, cases, summary):
    when = summary["utc"][:19].replace("T", " ") + " UTC"
    whole, cents = divmod(summary["matched_cents"], 100)
    metrics = [
        ("Cases", summary["cases"]),
        ("Matched", summary["matched"]),
        ("Cases to review", summary["review"]),
        ("Matched value", f"BRL {whole:,}.{cents:02d}"),
    ]
    flags = [(name, summary[name]) for name in GUIDE if name in summary]
    source = "Synthetic sample" if summary["sample"] else "Local CSV inputs"
    workbook(folder / "evidence.xlsx", cases, metrics + flags + [("Source", source), ("Created", when)])
    pdf(folder / "summary.pdf", when, metrics, flags, source)
    (folder / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    cards = "".join(f"<div>{k}<strong>{v}</strong></div>" for k, v in metrics)
    details = "".join(f"<details><summary>{k} ({v})</summary>{GUIDE[k]}</details>" for k, v in flags)
    page = f"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<link rel="icon" href="data:,"><title>DataFlow | Receipt reconciliation</title>
<style>
body{{margin:5vh auto;padding:0 5%;max-width:880px;font:1rem/1.5 system-ui;color:#{INK};background:#f3f7fa}}
section{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,160px),1fr));gap:12px}}
strong{{display:block;font-size:clamp(1.15rem, 3vw, 1.4rem);color:#{TEAL};overflow-wrap:anywhere}}
div,details{{padding:16px;background:white;border-radius:8px}}
details{{margin:8px 0}}
summary{{font-weight:600;cursor:pointer}}
a{{display:inline-block;padding:12px 15px;background:#{INK};color:white;border-radius:5px;margin:6px 6px 0 0}}
</style><main>DATAFLOW &nbsp; / &nbsp; {source}<br>{when}
<h1>Which payments need review?</h1><section>{cards}</section>
<h2>Review queue</h2>
<p>Only unique references with matching amounts count. A case can have several flags.</p>
{details or "<p>All cases matched.</p>"}
<p>Filter the Excel Evidence sheet by decision. Each record number points to the original CSV.</p>
<a href="evidence.xlsx">Excel evidence</a><a href="summary.pdf">PDF summary</a>
</main></html>
"""
    (folder / "index.html").write_text(page, encoding="utf-8")
