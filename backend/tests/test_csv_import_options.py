import asyncio
from io import BytesIO
from types import SimpleNamespace
import json
from uuid import uuid4

from fastapi import UploadFile
import pandas as pd
import pytest

from app.services.dataset_service import DatasetService
from app.services.storage_service import LocalStorage, storage
from tests.conftest import wait_for_job


OPTIONS = {"delimiter": ";", "decimal": ",", "text_columns": ["loja"]}


def test_csv_options_preserve_codes_and_missing_values(tmp_path):
    path = tmp_path / "vendas.csv"
    path.write_text("loja;valor\n0012;19,90\n12;10,25\nNA;\n;\n", encoding="utf-8-sig")
    frame = DatasetService.read_dataframe(path, OPTIONS)
    assert frame["loja"].tolist() == ["0012", "12", "NA", None]
    assert frame["valor"].sum() == pytest.approx(30.15)

    with pytest.raises(ValueError, match="missing from the CSV"):
        DatasetService.read_dataframe(path, {**OPTIONS, "text_columns": ["missing"]})
    path.write_text("loja;valor\n0012;19;90\n", encoding="utf-8")
    with pytest.raises(ValueError, match="more fields"):
        DatasetService.read_dataframe(path, OPTIONS)
    path.write_text("loja;valor\n0012;19,90\n12\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Expected 2 fields in CSV record 3, found 1"):
        DatasetService.inspect_staged_dataset(SimpleNamespace(stored_path=str(path), csv_options=OPTIONS))


def test_csv_preview_transform_export_and_undo_keep_import_settings(client, auth_headers):
    project = client.post("/api/v1/projects", json={"name": "Vendas"}, headers=auth_headers).json()
    endpoint = f"/api/v1/datasets/project/{project['id']}"
    content = b"loja;valor\n0012;19,90\n12;10,25\n0012;19,90\n"
    file = {"file": ("vendas.csv", content, "text/csv")}
    headers = {**auth_headers, "X-Task-ID": str(uuid4())}
    response = client.post(endpoint, files=file, data={"csv_options": json.dumps(OPTIONS)}, headers=headers)
    assert response.status_code == 202, response.text
    result = response.json()
    wait_for_job(client, auth_headers, result["task_id"])
    url = f"/api/v1/datasets/{result['dataset_id']}"
    assert client.get(url, headers=auth_headers).json()["csv_options"] == OPTIONS
    expected = [{"loja": "0012", "valor": 19.9}, {"loja": "12", "valor": 10.25}]
    assert client.get(url + "/preview", headers=auth_headers).json()["rows"] == [*expected, expected[0]]
    conflict = client.post(endpoint, files=file, data={"csv_options": "{}"}, headers=headers)
    assert conflict.status_code == 409

    args = {"operation": "drop_duplicates", "parameters": {}, "expected_version": 1}
    preview = client.post(url + "/transform/preview", json=args, headers=auth_headers)
    assert preview.status_code == 202, preview.text
    assert wait_for_job(client, auth_headers, preview.json()["task_id"])["rows"] == expected
    applied = client.post(url + "/transform", headers={**auth_headers, "Idempotency-Key": "vendas-clean"}, json=args)
    assert applied.status_code == 202, applied.text
    wait_for_job(client, auth_headers, applied.json()["task_id"])
    parquet = client.get(url + "/export", headers=auth_headers)
    assert pd.read_parquet(BytesIO(parquet.content)).to_dict(orient="records") == expected
    undo = client.post(url + "/transformations/undo", json={"expected_version": 2},
                       headers={**auth_headers, "Idempotency-Key": "vendas-undo"})
    assert undo.status_code == 200, undo.text
    assert client.get(url + "/export", headers=auth_headers).content == content
    assert client.get(url + "/preview", headers=auth_headers).json()["rows"] == [*expected, expected[0]]


def test_csv_options_rejected_for_invalid_dialect_or_other_formats(client, auth_headers):
    project = client.post("/api/v1/projects", json={"name": "Reject invalid options"}, headers=auth_headers).json()
    endpoint = f"/api/v1/datasets/project/{project['id']}"
    for filename, mime, raw in [("a.csv", "text/csv", '{"delimiter":"**"}'),
                                ("a.csv", "text/csv", "invalid json"),
                                ("a.json", "application/json", "{}")]:
        result = client.post(endpoint, files={"file": (filename, b"data", mime)},
                             data={"csv_options": raw}, headers=auth_headers)
        assert result.status_code == 422


@pytest.mark.parametrize(("invalid_bytes", "message"), [
    (b"Centro\x00A;19,90\nCentro\x00B;10,25\n", "null bytes"),
    (b"Olinda;19,90\nS\xe3o Paulo;10,25\n", "UTF-8"),
    (b"Recife;19,90\nA;10,25\xc3", "UTF-8"),
])
def test_invalid_csv_bytes_are_rejected_before_creating_dataset(
    client, auth_headers, monkeypatch, tmp_path, invalid_bytes, message,
):
    monkeypatch.setattr(storage, "root", tmp_path)
    project = client.post("/api/v1/projects", json={"name": "Lojas"}, headers=auth_headers).json()
    url = f"/api/v1/datasets/project/{project['id']}"
    response = client.post(
        url,
        headers=auth_headers,
        data={"csv_options": json.dumps(OPTIONS)},
        files={"file": ("lojas.csv", b"loja;valor\n" + invalid_bytes, "text/csv")},
    )
    assert response.status_code == 400, response.text
    assert message in response.json()["detail"]
    assert client.get(url, headers=auth_headers).json() == []
    assert list(tmp_path.iterdir()) == []


def test_streamed_csv_preserves_utf8_across_single_byte_chunks(tmp_path):
    payload = "cidade\nSão Paulo\nBrasília\n".encode("utf-8-sig")
    path, size = asyncio.run(LocalStorage(str(tmp_path)).stage_upload(
        UploadFile(file=BytesIO(payload), filename="lojas.csv"), ".csv", len(payload), 1,
    ))
    assert size == len(payload)
    assert path.read_bytes() == payload
