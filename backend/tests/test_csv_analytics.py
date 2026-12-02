"""A saved CSV interpretation must reach analytics and snapshot-bound workers."""
import json

from app.core.config import settings
from app.services.outbox_service import OutboxService
from app.services.report_service import ReportService
from app.services.storage_service import storage
from app.tasks.report_tasks import generate_report_task
from tests.conftest import wait_for_job
from tests.test_quality_contracts import evaluate, save_contract


def test_csv_options_reach_charts_quality_and_queued_report(client, auth_headers, monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "root", tmp_path / "uploads")
    monkeypatch.setattr(settings, "REPORT_DIR", str(tmp_path / "reports"))
    project = client.post("/api/v1/projects", headers=auth_headers, json={"name": "Store revenue"}).json()
    uploaded = client.post(
        f"/api/v1/datasets/project/{project['id']}", headers=auth_headers,
        files={"file": ("lojas.csv", b"loja;valor\n0012;19,90\n12;10,25\n", "text/csv")},
        data={"csv_options": json.dumps({"delimiter": ";", "decimal": ",", "text_columns": ["loja"]})},
    )
    assert uploaded.status_code == 202, uploaded.text
    wait_for_job(client, auth_headers, uploaded.json()["task_id"])
    dataset_id = uploaded.json()["dataset_id"]

    dashboard = client.post("/api/v1/dashboards", headers=auth_headers,
                            json={"project_id": project["id"], "name": "Revenue"}).json()
    chart = client.post(
        f"/api/v1/dashboards/{dashboard['id']}/charts", headers=auth_headers,
        json={"dataset_id": dataset_id, "chart_type": "bar", "title": "Revenue by store",
              "x_column": "loja", "y_column": "valor", "aggregation": "sum"},
    )
    assert chart.status_code == 201, chart.text
    data = client.get(f"/api/v1/dashboards/charts/{chart.json()['id']}/data", headers=auth_headers)
    assert data.status_code == 200, data.text
    assert dict(zip(data.json()["labels"], data.json()["values"], strict=True)) == {"0012": 19.90, "12": 10.25}

    contract = save_contract(client, auth_headers, dataset_id, [
        {"id": "stores", "kind": "unique", "column": "loja"},
        {"id": "amount", "kind": "range", "column": "valor", "min": 10, "max": 20},
    ])
    evaluation = evaluate(client, auth_headers, dataset_id, contract["id"])
    assert evaluation.status_code == 202, evaluation.text
    assert wait_for_job(client, auth_headers, evaluation.json()["task_id"])["passed"]

    with monkeypatch.context() as pending:
        pending.setattr(OutboxService, "dispatch_task", lambda *_: False)
        report = client.post(f"/api/v1/reports/project/{project['id']}/dataset/{dataset_id}", headers=auth_headers)
    assert report.status_code == 202, report.text
    transform = client.post(
        f"/api/v1/datasets/{dataset_id}/transform", headers={**auth_headers, "Idempotency-Key": "remove-amount"},
        json={"operation": "drop_columns", "parameters": {"columns": ["valor"]}, "expected_version": 1},
    )
    assert transform.status_code == 202, transform.text
    wait_for_job(client, auth_headers, transform.json()["task_id"])

    generate = ReportService.generate_pdf

    def verify_admitted_profile(project_snapshot, source, destination):
        assert source.dataset_version == 1
        columns = {entry["name"]: entry for entry in source.profile_json["columns"]}
        assert columns["loja"]["unique_count"] == 2
        assert columns["valor"]["mean"] == 15.075
        generate(project_snapshot, source, destination)

    monkeypatch.setattr(ReportService, "generate_pdf", verify_admitted_profile)
    job = generate_report_task.apply(args=[report.json()["report_id"]], task_id=report.json()["task_id"], throw=True)
    assert job.result["status"] == "completed"
