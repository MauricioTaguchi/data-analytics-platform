"""Round-trip identifiers and structured duplicates through the actual job path."""
from io import BytesIO
import json

from openpyxl import Workbook
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from app.services.dataset_service import DatasetService
from app.services.operation_handlers import duplicate_mask
from app.services.quality_service import evaluate_quality
from app.services.storage_service import storage
from app.services.typed_import import arrow_frame
from tests.conftest import wait_for_job


def _apply(client, headers, path, mime):
    project_id = client.post("/api/v1/projects", headers=headers, json={"name": "Orders"}).json()["id"]
    import_job = client.post(
        f"/api/v1/datasets/project/{project_id}", files={"file": (path.name, path.read_bytes(), mime)}, headers=headers,
    )
    assert import_job.status_code == 202, import_job.text
    uploaded = import_job.json()
    wait_for_job(client, headers, uploaded["task_id"])
    route = f"/api/v1/datasets/{uploaded['dataset_id']}"
    before = client.get(route + "/preview", headers=headers).json()["rows"]
    profile_job = client.post(route + "/profile", headers=headers).json()
    wait_for_job(client, headers, profile_job["task_id"])
    profile = client.get(route + "/profile", headers=headers).json()["profile"]["summary"]
    payload = {"operation": "drop_duplicates", "parameters": {}, "expected_version": 1}
    preview = client.post(route + "/transform/preview", json=payload, headers=headers)
    proposed = wait_for_job(client, headers, preview.json()["task_id"])
    applied = client.post(route + "/transform", json=payload, headers={**headers, "Idempotency-Key": "clean"})
    wait_for_job(client, headers, applied.json()["task_id"])
    assert client.get(route + "/preview", headers=headers).json()["rows"] == proposed["rows"]
    assert len(proposed["rows"]) == len(before) - profile["duplicate_rows"]
    export = client.get(route + "/export", headers=headers)
    assert export.status_code == 200
    result = pq.read_table(BytesIO(export.content))
    assert not duplicate_mask(arrow_frame(result)).any()
    return before, proposed["rows"], result.to_pylist()


@pytest.mark.parametrize("extension", ["xlsx", "json", "parquet"])
def test_distinct_identifiers_survive_profile_deduplication_and_export(client, auth_headers, monkeypatch, tmp_path, extension):
    monkeypatch.setattr(storage, "root", tmp_path / "uploads")
    path = tmp_path / f"orders.{extension}"
    large = [2**53, 2**53 + 1]
    if extension == "parquet":
        identifiers = [*large, None]
        mime = "application/vnd.apache.parquet"
        pq.write_table(pa.table({"id": pa.array(identifiers, type=pa.int64()), "total": [10, 10, 10]}), path)
    else:
        identifiers = ["0012", "12", *map(str, large), "NA", "NULL"]
        if extension == "xlsx":
            mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            workbook = Workbook()
            workbook.active.append(["id", "total"])
            for value in identifiers:
                workbook.active.append([value, 10])
            workbook.save(path)
            workbook.close()
        else:
            mime = "application/json"
            path.write_text(json.dumps([{"id": value, "total": 10} for value in identifiers]), encoding="utf-8")

    checks = evaluate_quality(path, [{"id": "ids", "kind": "unique", "column": "id"}])
    assert checks["rules"][0]["passed"]
    before, preview, exported = _apply(client, auth_headers, path, mime)
    assert before == preview == [{"id": str(value) if value is not None else None, "total": 10} for value in identifiers]
    assert exported == [{"id": value, "total": 10} for value in identifiers]


@pytest.mark.parametrize("orientation", ["records", "columns", "indexed"])
def test_json_integer_before_a_null_never_goes_through_float(tmp_path, orientation):
    values = [2**53, 2**53 + 1, None]
    source = {
        "records": [{"id": value} for value in values],
        "columns": {"id": values},
        "indexed": {"id": dict(enumerate(values))},
    }
    path = tmp_path / "orders.json"
    path.write_text(json.dumps(source[orientation]), encoding="utf-8")
    assert DatasetService.read_dataframe(path).to_dict("records") == source["records"]


def test_refuse_mixed_unsafe_integers_and_decimals(tmp_path):
    path = tmp_path / "orders.json"
    path.write_text('[{"id":9007199254740993},{"id":0.25}]', encoding="utf-8")
    with pytest.raises(ValueError, match="large integers"):
        DatasetService.read_dataframe(path)


def test_nested_rows_keep_the_first_unmodified_record(client, auth_headers, monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "root", tmp_path / "uploads")
    first = {"id": "A", "tags": ["retail", "store"], "detail": {"id": 1, "qty": 2}}
    same = {**first, "detail": {"qty": 2, "id": 1}}
    last = {**first, "tags": ["store", "retail"]}
    path = tmp_path / "orders.json"
    path.write_text(json.dumps([first, same, last]), encoding="utf-8")
    before, preview, exported = _apply(client, auth_headers, path, "application/json")
    assert before == [first, same, last]
    assert preview == exported == [first, last]


@pytest.mark.parametrize("keys", [
    [{"id": 2**53}, {"id": 2**53 + 1}, {"id": None}],
    [[2**53, None], [2**53 + 1, None], [None, None]],
])
def test_nullable_nested_integer_ids_survive_json_and_parquet_round_trips(
    client, auth_headers, monkeypatch, tmp_path, keys,
):
    monkeypatch.setattr(storage, "root", tmp_path / "uploads")
    rows = [{"id": key, "total": 10} for key in keys]
    source = tmp_path / "orders.json"
    source.write_text(json.dumps(rows), encoding="utf-8")
    parquet = tmp_path / "orders.parquet"
    pq.write_table(pa.table({"id": keys, "total": [10, 10, 10]}), parquet)

    expected_preview = DatasetService.preview_records(DatasetService.read_dataframe(source))
    assert expected_preview[0] != expected_preview[1]
    for path in (source, parquet):
        frame = DatasetService.read_dataframe(path)
        assert duplicate_mask(frame).tolist() == [False, False, False]
        assert frame.to_dict("records") == rows
        assert evaluate_quality(path, [{"id": "ids", "kind": "unique", "column": "id"}])["rules"][0]["passed"]

    before, preview, exported = _apply(client, auth_headers, source, "application/json")
    assert before == preview == expected_preview
    assert exported == rows
    assert DatasetService.preview_records(DatasetService.read_dataframe(parquet)) == expected_preview


@pytest.mark.parametrize("number", ["9007199254740993.0", "9.007199254740993e15", "-9007199254740992.0"])
def test_unsafe_decimal_identifiers_are_rejected_before_rounding(tmp_path, number):
    path = tmp_path / "orders.json"
    path.write_text('[{"id":9007199254740992},{"id":' + number + '}]', encoding="utf-8")
    with pytest.raises(ValueError, match="Unsafe JSON"):
        DatasetService.read_dataframe(path)


@pytest.mark.parametrize("keys", [
    [{"a": 1}, {"a": 1, "b": None}],
    [[{"a": 1}], [{"a": 1, "b": None}]],
])
def test_nested_struct_does_not_merge_missing_keys_and_explicit_nulls(tmp_path, keys):
    path = tmp_path / "orders.json"
    path.write_text(json.dumps([{"id": key} for key in keys]), encoding="utf-8")
    with pytest.raises(ValueError, match="identical fields"):
        DatasetService.read_dataframe(path)
