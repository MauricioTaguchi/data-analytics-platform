"""CSV integrity regressions using synthetic orders and temporary files only."""

from types import SimpleNamespace

import pytest

from app.services.dataset_service import DatasetService
from app.services.quality_service import evaluate_quality


def csv_options(*text_columns):
    return {"delimiter": ",", "decimal": ".", "text_columns": list(text_columns)}


@pytest.mark.parametrize("options", [csv_options(), csv_options("id")], ids=["automatic", "explicit-text"])
def test_late_long_identifiers_and_a_missing_id_survive_deduplication(tmp_path, options):
    path = tmp_path / "orders.csv"
    # The import dialog infers types from the first eight orders.
    lines = ["id,total", *(f"{i},10" for i in range(1, 9))]
    lines.extend(["9007199254740992,25", "9007199254740993,25", ",5"])
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    source = SimpleNamespace(stored_path=str(path), csv_options=options)
    assert DatasetService.inspect_staged_dataset(source)["rows"] == 11

    frame = DatasetService.read_snapshot(source)
    clean = DatasetService.apply_operation(frame, "drop_duplicates", {})
    assert (len(clean), clean["total"].sum()) == (11, 135)
    # JSON numbers cannot carry these two identifiers distinctly into JavaScript.
    assert [row["id"] for row in DatasetService.preview_records(clean.tail(3))] == [
        "9007199254740992", "9007199254740993", None,
    ]


@pytest.mark.parametrize("options", [None, csv_options()], ids=["default", "explicit-dialect"])
def test_extra_fields_cannot_silently_turn_order_ids_into_an_index(tmp_path, options):
    path = tmp_path / "extra_fields.csv"
    path.write_text("id,total\nA,10,20\nB,10,20\n", encoding="utf-8")
    source = SimpleNamespace(stored_path=str(path), csv_options=options)
    with pytest.raises(ValueError, match=r"(?i)fields|columns"):
        DatasetService.inspect_staged_dataset(source)


def test_uniqueness_and_parquet_agree_across_csv_parser_blocks(tmp_path):
    path = tmp_path / "mixed_ids.csv"
    # A numeric-looking identifier repeats in the block containing a text code.
    numeric_orders = 262_144
    with path.open("w", encoding="utf-8", newline="") as output:
        output.write("id,total\n")
        output.writelines(f"{i},10\n" for i in range(1, numeric_orders + 1))
        output.write("1,10\nA,20\n")

    options = csv_options()
    rules = [{"id": "order_id_unique", "kind": "unique", "column": "id"}]
    rule = evaluate_quality(path, rules, options)["rules"][0]
    assert rule["checked_count"] == numeric_orders + 2
    assert rule["violation_count"] == 1
    assert rule["passed"] is False

    frame = DatasetService.read_dataframe(path, options)
    clean = DatasetService.apply_operation(frame, "drop_duplicates", {})
    snapshot = tmp_path / "clean.parquet"
    DatasetService.write_dataframe_limited(
        clean, snapshot, expanded_limit_bytes=16 * 1024**2, quota_remaining_bytes=16 * 1024**2,
    )
    restored = DatasetService.read_dataframe(snapshot)
    assert len(restored) == numeric_orders + 1
    assert restored["id"].tolist().count("1") == 1
    assert restored["total"].sum() == numeric_orders * 10 + 20
