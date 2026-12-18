"""Failure windows between staging, committing, publishing and consuming an upload."""
import asyncio
from datetime import timedelta
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import HTTPException, UploadFile

from app.api.v1.routes import datasets
from app.db.session import SessionLocal
from app.models import Dataset, DatasetEvent, DatasetSnapshot, JobRecord, Project, StorageArtifact, TaskOutbox, User
from app.services.artifact_service import ArtifactService
from app.services.job_service import JobService, database_now
from app.services.outbox_service import OutboxService
from app.services.storage_service import storage
from app.tasks.dataset_tasks import transform_dataset_task
from tests.test_transformation_publication import _prepared

CSV = b"item,amount\na,120\nb,200\n"


@pytest.fixture
def upload(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "root", tmp_path)
    with SessionLocal() as db:
        user = User(name="Example", email="upload@example.org", password_hash="unused")
        project = Project(name="Import", owner=user)
        db.add(project)
        db.commit()
        task = uuid4()

        def send():
            return asyncio.run(datasets.upload_dataset(
                project.id, UploadFile(filename="input.csv", file=BytesIO(CSV), headers={"content-type": "text/csv"}),
                requested_task_id=task, db=db, user=user,
            ))

        yield db, str(task), send


@pytest.mark.parametrize("failure", ["before_commit", "lost_ack", "lost_ack_without_recovery"])
def test_upload_commit_outcome_controls_collection(upload, monkeypatch, failure):
    db, task_id, send = upload
    commit = db.commit

    def interrupted():
        binding = any(isinstance(row, TaskOutbox) and row.task_id == task_id for row in db.new)
        if binding and failure == "before_commit":
            raise ConnectionError("Commit never reached the database")
        commit()
        if binding:
            raise ConnectionError("Commit acknowledgement lost")

    def unavailable():
        raise ConnectionError("Database unavailable during reconciliation")

    monkeypatch.setattr(db, "commit", interrupted)
    if failure == "lost_ack_without_recovery":
        monkeypatch.setattr(datasets, "SessionLocal", unavailable)
    if failure == "lost_ack":
        assert send()["task_id"] == task_id
    else:
        with pytest.raises(HTTPException) as error:
            send()
        assert error.value.status_code == 503
    db.rollback()
    job = db.get(JobRecord, task_id)
    if failure == "before_commit":
        assert job.status == "FAILURE" and job.dataset_id is None
        assert db.query(Dataset).count() == db.query(TaskOutbox).count() == 0
        path = Path(db.query(StorageArtifact).one().final_path)
        db.rollback()
        ArtifactService.cleanup()
        assert not path.exists()
        return
    assert job.status == "PENDING" and job.lease_expires_at is None
    assert db.query(TaskOutbox).one().status == "PENDING"
    path = Path(db.query(DatasetSnapshot).one().stored_path)
    assert path.read_bytes() == CSV
    assert send()["dataset_id"] == job.dataset_id
    assert db.query(Dataset).count() == 1
    assert not JobService.fail_upload_reservation(db, task_id, job.owner_id, "late failure")
    db.rollback()
    assert OutboxService.dispatch_task(db, task_id)
    db.expire_all()
    assert job.status == "SUCCESS"
    assert db.get(Dataset, job.dataset_id).status == "ready"


@pytest.mark.parametrize("legacy", [False, True])
def test_reconcile_only_abandoned_uploads(upload, monkeypatch, legacy):
    db, task_id, send = upload

    async def interrupted(*args, **kwargs):
        raise asyncio.CancelledError

    monkeypatch.setattr(datasets.DatasetService, "stage_upload", interrupted)
    with pytest.raises(asyncio.CancelledError):
        send()
    db.rollback()
    job = db.get(JobRecord, task_id)
    assert job.lease_expires_at is not None
    if legacy:
        job.lease_expires_at = None
        db.commit()
    now = database_now(db)
    assert OutboxService.reconcile(db, now=now)["failed"] == []
    assert JobService.active_count(db, job.owner_id) == 1
    later = now + timedelta(seconds=datasets.settings.UPLOAD_STAGING_TIMEOUT_SECONDS + 5)
    assert OutboxService.reconcile(db, now=later) == {"failed": [task_id], "requeued": []}
    db.commit()
    assert job.status == "FAILURE" and job.stage == "upload_expired"
    assert JobService.active_count(db, job.owner_id) == 0
    assert not datasets.attach_reserved_import(db, task_id, job.owner_id, 999_999)
    assert OutboxService.reconcile(db, now=later)["failed"] == []


@pytest.mark.parametrize("when", ["before_read", "during_read", "before_publish"])
def test_changed_input_never_publishes_a_transformation(tmp_path, monkeypatch, when):
    monkeypatch.setattr(storage, "root", tmp_path)
    prepared = _prepared(tmp_path, source=CSV.decode())
    path = prepared.input_path
    snapshots = datasets.SnapshotService
    identity = snapshots.digest(path)
    with SessionLocal() as db:
        snapshots.record(db, dataset_id=prepared.dataset_id, path=path, version=1,
                         size_bytes=identity.size_bytes, sha256=identity.sha256)
        db.commit()

    def change():
        path.write_bytes(CSV.replace(b"120", b"920"))

    if when == "before_read":
        change()
    elif when == "during_read":
        verify = snapshots.verify_input

        def change_after_first_hash(*args):
            result = verify(*args)
            change()
            return result

        monkeypatch.setattr(snapshots, "verify_input", staticmethod(change_after_first_hash))
    else:
        capture = snapshots.input_identity

        def replace_before_publication(*args, **kwargs):
            if kwargs.get("lock"):
                replacement = tmp_path / "replacement.csv"
                replacement.write_bytes(CSV.replace(b"120", b"920"))
                replacement.replace(path)
            return capture(*args, **kwargs)

        monkeypatch.setattr(snapshots, "input_identity", staticmethod(replace_before_publication))
    result = transform_dataset_task.apply(args=[prepared.transformation_id], task_id=prepared.task_id, throw=False)
    assert result.failed()
    with SessionLocal() as db:
        assert db.get(JobRecord, prepared.task_id).status == "FAILURE"
        dataset = db.get(Dataset, prepared.dataset_id)
        assert (dataset.version, dataset.status, dataset.stored_path) == (1, "ready", str(path))
        assert db.query(DatasetEvent).count() == 0
        assert db.query(DatasetSnapshot).count() == 1
        assert db.query(StorageArtifact).filter_by(state="LIVE").count() == 0
        assert not list(tmp_path.glob("*.parquet"))
