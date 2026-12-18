"""A checked import must not yield fresh results from divergent file contents."""
from pathlib import Path

import pytest

from app.db.session import SessionLocal
from app.models.dataset import Dataset
from app.models.dataset_snapshot import DatasetSnapshot
from app.services.storage_service import storage
from tests.conftest import wait_for_job


@pytest.mark.parametrize("cached", [True, False])
def test_source_change_blocks_export_profile_chart_and_preview(client, auth_headers, tmp_path, monkeypatch, cached):
    monkeypatch.setattr(storage, "root", tmp_path)
    project = client.post("/api/v1/projects", headers=auth_headers, json={"name": "Sales"}).json()
    uploaded = client.post(f"/api/v1/datasets/project/{project['id']}", headers=auth_headers,
                           files={"file": ("sales.csv", b"item,total\nA,10\n", "text/csv")}).json()
    wait_for_job(client, auth_headers, uploaded["task_id"])
    dataset_id = uploaded["dataset_id"]
    route = f"/api/v1/datasets/{dataset_id}"
    dashboard = client.post("/api/v1/dashboards", headers=auth_headers,
                            json={"project_id": project["id"], "name": "Sales"}).json()
    chart = client.post(f"/api/v1/dashboards/{dashboard['id']}/charts", headers=auth_headers, json={
        "dataset_id": dataset_id, "chart_type": "bar", "title": "Sales",
        "x_column": "item", "y_column": "total", "aggregation": "sum",
    }).json()
    chart_url = f"/api/v1/dashboards/charts/{chart['id']}/data"
    if cached:
        assert client.get(chart_url, headers=auth_headers).json()["values"] == [10]
        admitted = client.post(route + "/profile", headers=auth_headers).json()
        wait_for_job(client, auth_headers, admitted["task_id"])
    with SessionLocal() as db:
        manifest = db.query(DatasetSnapshot).filter_by(dataset_id=dataset_id).one()
        path = Path(manifest.stored_path)
        assert path.is_relative_to(tmp_path)
        if not cached:
            manifest.preview_cache_json = manifest.preview_cache_sha256 = None
            db.commit()
    path.write_bytes(b"item,total\nA,90\n")
    for endpoint in (route + "/preview", route + "/export", chart_url):
        result = client.get(endpoint, headers=auth_headers)
        assert result.status_code == 409, result.text
        assert "integrity" in result.text.lower()
    profile = client.post(route + "/profile", headers=auth_headers)
    if cached:
        assert profile.status_code == 409
        assert client.get(route + "/profile", headers=auth_headers).status_code == 409
    else:
        assert profile.status_code == 202
        status = client.get(f"/api/v1/datasets/jobs/{profile.json()['task_id']}", headers=auth_headers).json()
        assert status["status"] == "FAILURE"
        with SessionLocal() as db:
            dataset = db.get(Dataset, dataset_id)
            assert dataset.profile_json is None
            assert dataset.status == "ready"
