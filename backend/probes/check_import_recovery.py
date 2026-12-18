"""Run from backend with python -I -B probes/check_import_recovery.py.

The probe uses pytest without the repository's database-reset fixture.
Celery runs eagerly. The normal Pandas child handler runs in this process.
No server, network service or existing database is needed.
"""
import asyncio
import os
import sys
from contextlib import chdir, suppress
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest

CSV = b"item,amount\na,120\nb,200\n"


def main():
    script = Path(__file__).resolve()
    sys.path.insert(0, str(script.parents[1]))
    with TemporaryDirectory(prefix="dataflow-recovery-") as directory, chdir(directory):
        root = Path.cwd()
        isolated = {
            "ENVIRONMENT": "test",
            "DATABASE_URL": "sqlite:///:memory:",
            "CELERY_EAGER": "true",
            "REDIS_URL": f"unix://{root}/unused.sock",
            "UPLOAD_DIR": str(root / "uploads"),
            "REPORT_DIR": str(root / "reports"),
            "TMPDIR": str(root),
            "HOME": str(root),
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        }
        with patch.dict(os.environ, isolated, clear=True), patch("tempfile.tempdir", str(root)):
            (root / ".probe-local").touch()
            return pytest.main([str(script), "-q", "--tb=short", "--noconftest", "-p", "no:cacheprovider"])


@pytest.fixture
def workspace(monkeypatch):
    if not Path(".probe-local").is_file():
        pytest.fail("Run this probe directly with python -I -B probes/check_import_recovery.py")
    if os.environ.get("DATABASE_URL") != "sqlite:///:memory:" or os.environ.get("CELERY_EAGER") != "true":
        pytest.fail("Run this probe directly with python -I -B probes/check_import_recovery.py")
    from fastapi import UploadFile
    from app.api.v1.routes import datasets
    from app.db.base import Base
    from app.db.session import SessionLocal, engine
    from app.models import Project, User
    from app.services.engines import runner

    def inline_job(payload, policy, directory, checkpoint, *, output_path=None):
        if checkpoint:
            checkpoint()
        result = runner._child_dispatch(
            dict(payload, settings=runner._execution_settings(), spill_path=str(directory)), policy,
        )
        if checkpoint:
            checkpoint()
        return result

    monkeypatch.setattr(runner, "_run_job", inline_job)
    assert engine.dialect.name == "sqlite" and engine.url.database == ":memory:"
    Base.metadata.create_all(engine)
    try:
        with SessionLocal() as db:
            user = User(name="Example", email="test@example.org", password_hash="unused")
            project = Project(name="Local", owner=user)
            db.add_all([user, project])
            db.commit()

            def upload(task_id):
                file = UploadFile(filename="sample.csv", file=BytesIO(CSV), headers={"content-type": "text/csv"})
                return asyncio.run(datasets.upload_dataset(
                    project.id, file, requested_task_id=task_id, db=db, user=user,
                ))

            yield SimpleNamespace(db=db, user=user, upload=upload, api=datasets)
    finally:
        # Dispose only this in-memory database. Never drop tables.
        engine.dispose()


def test_ack_lost_after_upload_commit_preserves_source(workspace, monkeypatch):
    from app.models import Dataset, JobRecord, TaskOutbox

    db = workspace.db
    task = uuid4()
    commit = db.commit
    injected = False

    class LostAcknowledgment(ConnectionError):
        pass

    def lose_ack_once():
        nonlocal injected
        admitting = any(isinstance(row, TaskOutbox) and row.task_id == str(task) for row in db.new)
        commit()
        if admitting and not injected:
            injected = True
            raise LostAcknowledgment("Upload committed before the connection closed")

    monkeypatch.setattr(db, "commit", lose_ack_once)
    with suppress(LostAcknowledgment):
        workspace.upload(task)
    assert injected
    db.rollback()
    job = db.get(JobRecord, str(task))
    dataset = db.get(Dataset, job.dataset_id)
    source = Path(dataset.stored_path)
    outbox = db.query(TaskOutbox).filter_by(task_id=str(task)).one()
    assert source.is_file(), (job.status, dataset.status, outbox.status, "committed input missing")
    assert source.read_bytes() == CSV
    assert job.status in {"PENDING", "STARTED", "SUCCESS"}
    assert workspace.upload(task)["dataset_id"] == dataset.id
    assert db.query(Dataset).count() == 1


def test_abandoned_upload_releases_capacity(workspace, monkeypatch):
    from app.models import JobRecord
    from app.services.job_service import JobService
    from app.tasks.maintenance_tasks import reconcile_jobs, remove_orphaned_storage_files

    async def interrupted(*args, **kwargs):
        raise asyncio.CancelledError

    monkeypatch.setattr(workspace.api.DatasetService, "stage_upload", interrupted)
    task = uuid4()
    with pytest.raises(asyncio.CancelledError):
        workspace.upload(task)
    db = workspace.db
    db.rollback()
    job = db.get(JobRecord, str(task))
    if job is not None:
        old = datetime.now(timezone.utc) - timedelta(days=40)
        job.updated_at = job.created_at = old
        if job.lease_expires_at is not None:
            job.lease_expires_at = old
        db.commit()
    reconcile_jobs()
    remove_orphaned_storage_files.run()
    db.expire_all()
    assert JobService.active_count(db, workspace.user.id) == 0


@pytest.mark.parametrize("changed", [False, True], ids=["intact", "same-size-change"])
def test_transform_requires_original_content(workspace, changed):
    from fastapi import HTTPException
    from app.models import Dataset, DatasetEvent, DatasetSnapshot, JobRecord
    from app.schemas.dataset import TransformationRequest

    db = workspace.db
    result = workspace.upload(uuid4())
    dataset_id = result["dataset_id"]
    dataset = db.get(Dataset, dataset_id)
    assert (dataset.status, dataset.version) == ("ready", 1)
    original = db.query(DatasetSnapshot).filter_by(dataset_id=dataset_id).one()
    source = Path(dataset.stored_path)
    assert original.sha256 == sha256(CSV).hexdigest()
    if changed:
        source.write_bytes(CSV.replace(b"120", b"920"))
        assert source.stat().st_size == original.size_bytes
        assert sha256(source.read_bytes()).hexdigest() != original.sha256

    request = TransformationRequest(operation="drop_duplicates", parameters={}, expected_version=1)
    task = uuid4()
    try:
        workspace.api.transform_dataset(
            dataset_id, request, idempotency_key="source-check", requested_task_id=task, db=db, user=workspace.user,
        )
    except HTTPException as exc:
        assert changed and exc.status_code == 409
        db.rollback()
    db.expire_all()
    job = db.get(JobRecord, str(task))
    state = (dataset.version, db.query(DatasetEvent).count(), db.query(DatasetSnapshot).count())
    if changed:
        assert state == (1, 0, 1), "A changed source must never produce a new revision or audit event"
        assert Path(dataset.stored_path) == source
        assert job is None or job.status == "FAILURE"
    else:
        assert state == (2, 1, 2)
        assert job.status == "SUCCESS"


if __name__ == "__main__":
    raise SystemExit(main())
