"""Replay the synthetic sales case through the actual transformation and chart engines."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import tempfile
from types import SimpleNamespace

import pandas as pd

from app.services.chart_query import json_value, query_parquet
from app.services.dashboard_service import DashboardService
from app.services.dataset_service import DatasetService

SOURCE = Path(__file__).resolve().parents[3] / "frontend/src/samples/sales-replay.csv"


def _chart(kind, aggregation):
    return SimpleNamespace(
        chart_type=kind,
        aggregation=aggregation,
        x_column="channel",
        y_column="total",
        title="Recorded order value",
        filters_json={},
    )


def _snapshot(frame, path):
    frame.to_parquet(path, index=False)
    results = {}
    for name, chart in {
        "channels": _chart("bar", "sum"),
        "total": _chart("kpi", "sum"),
        "mean": _chart("kpi", "mean"),
    }.items():
        pandas_result = json_value(DashboardService._build_pandas_chart(frame, chart))
        if query_parquet(path, chart) != pandas_result:
            raise ValueError(f"Pandas/Parquet mismatch for {name}.")
        results[name] = pandas_result
    channels = results["channels"]
    return {
        "rows": len(frame),
        "duplicate_rows": int(frame.duplicated().sum()),
        "recorded_amounts": channels["valid_value_count"],
        "missing_amounts": channels["omitted_count"],
        "channel_totals_brl": dict(zip(channels["labels"], channels["values"], strict=True)),
        "known_total_brl": results["total"]["values"][0],
        "mean_recorded_order_brl": results["mean"]["values"][0],
    }


def _check_orders(frame: pd.DataFrame, cleaned: pd.DataFrame) -> None:
    """The same channel totals can hide different purchases or a different missing amount."""
    duplicates = frame.loc[frame.duplicated(), "order_id"].tolist()
    orders = cleaned.set_index("order_id")
    if duplicates != [100002] or set(orders.index) != {100002, 100003, 100004, 100005}:
        raise ValueError("The duplicate and remaining IDs must match the documented orders.")

    monitors = orders.loc[[100003, 100005]]
    same_purchase_details = (
        monitors["total"].eq(699).all()
        and monitors["channel"].eq("Online").all()
        and monitors["product"].eq("24-inch Monitor").all()
        and monitors[["customer", "order_date"]].notna().all().all()
        and monitors["customer"].nunique() == 1
        and monitors["order_date"].nunique() == 1
    )
    missing_keyboard_price = (
        pd.isna(orders.at[100004, "total"])
        and orders.at[100004, "channel"] == "Online"
        and orders.at[100004, "product"] == "Mechanical Keyboard"
    )
    if not same_purchase_details or not missing_keyboard_price or orders.at[100002, "product"] != "Office Chair":
        raise ValueError("The purchases no longer match the documented orders.")


def reproduce_case(source: Path = SOURCE):
    original = source.read_bytes()
    frame = pd.read_csv(source)
    cleaned = DatasetService.apply_operation(frame, "drop_duplicates", {})
    with tempfile.TemporaryDirectory() as directory:
        before = _snapshot(frame, Path(directory) / "before.parquet")
        after = _snapshot(cleaned, Path(directory) / "after.parquet")
    expected_before = {"Online": 1398.0, "Retail": 1799.8}
    expected_after = {"Online": 1398.0, "Retail": 899.9}
    for snapshot, expected, count in ((before, expected_before, 5), (after, expected_after, 4)):
        actual = snapshot["channel_totals_brl"]
        if (
            snapshot["rows"] != count
            or set(actual) != set(expected)
            or any(not math.isclose(actual[channel], value, abs_tol=1e-8) for channel, value in expected.items())
        ):
            raise ValueError("The synthetic case no longer matches its documented before/after values.")
        if snapshot["missing_amounts"] != 1:
            raise ValueError("The missing amount must remain visible after deduplication.")
    _check_orders(frame, cleaned)
    totals = after["channel_totals_brl"]
    lead = round(totals["Online"] - totals["Retail"], 2)
    if source.read_bytes() != original:
        raise ValueError("The source fixture changed during reproduction.")
    return {
        "status": "passed",
        "synthetic_data": True,
        "source_sha256": hashlib.sha256(original).hexdigest(),
        "engines_checked": ["Pandas", "DuckDB/Parquet"],
        "operation": "drop_duplicates (all columns)",
        "before": before,
        "after": after,
        "decision": {
            "leading_channel_after": "Online",
            "lead_on_recorded_amounts_brl": lead,
            "missing_amounts_need_follow_up": after["missing_amounts"],
        },
        "limits": "The five synthetic rows test the calculation. They cannot establish performance on a customer dataset.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=SOURCE)
    args = parser.parse_args()
    print(json.dumps(reproduce_case(args.source), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
