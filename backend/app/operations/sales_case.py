"""Replay the synthetic sales case through the actual transformation and chart engines."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace

import pandas as pd

from app.services.chart_query import json_value, query_parquet
from app.services.dashboard_service import DashboardService
from app.services.dataset_service import DatasetService

SOURCE = Path(__file__).resolve().parents[3] / "frontend/src/samples/sales-replay.csv"
ORDER_FIELDS = ("order_date", "customer", "product", "category", "total", "channel", "state")
_MONITOR = ("2024-01-02", "Carla Lima", "24-inch Monitor", "Computers", 699, "Online", "MG")
EXPECTED_ORDERS = {
    100002: ("2024-01-02", "John Santos", "Office Chair", "Furniture", 899.90, "Retail", "RJ"),
    100003: _MONITOR,
    100004: ("2024-01-03", "Lucas Rocha", "Mechanical Keyboard", "Accessories", None, "Online", "SP"),
    100005: _MONITOR,
}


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
    if duplicates != [100002] or not orders.index.is_unique or set(orders.index) != set(EXPECTED_ORDERS):
        raise ValueError("The duplicate and remaining IDs must match the documented orders.")
    for order_id, expected in EXPECTED_ORDERS.items():
        observed = tuple(None if pd.isna(item) else item for item in orders.loc[order_id, list(ORDER_FIELDS)])
        if observed != expected:
            raise ValueError("The purchases no longer match the documented orders.")


def reproduce_case(source: Path = SOURCE):
    original = source.read_bytes()
    frame = DatasetService.read_dataframe(source)
    if set(frame.columns) != {"order_id", *ORDER_FIELDS}:
        raise ValueError("The columns no longer match the documented orders.")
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
            or actual != expected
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
