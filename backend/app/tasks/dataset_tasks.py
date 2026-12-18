import logging
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from app.db.session import SessionLocal
from app.models.dataset import Dataset
from app.models.transformation import Transformation
from app.services.dataset_service import DatasetService
from app.services.engines import ResourcePolicy, SnapshotRef
from app.services.engines.runner import run_inspection, run_profile
from app.core.config import settings
from app.services.artifact_service import ArtifactService
from app.services.job_service import (
    CANCELLATION_JOB_STATUSES,
    JobCancellationRequested,
    JobLeaseUnavailable,
    JobService,
    JobStateConflict,
)
from app.services.storage_service import storage
from app.services.snapshot_service import SnapshotService
from app.worker import celery_app


logger = logging.getLogger("dataflow.jobs")


def _validate_job_target(db, task_id: str, *, dataset_id=None, transformation_id=None, kind=None) -> None:
    """Treat broker arguments as selectors, never as ownership authority."""
    job = JobService.get(db, task_id)
    if job is None:
        raise JobStateConflict("The task has no durable job record.")
    if kind is not None and job.kind != kind:
        raise JobStateConflict("The task kind does not match its durable job.")
    if dataset_id is not None and job.dataset_id != dataset_id:
        raise JobStateConflict("The task arguments do not match the job's dataset.")
    if transformation_id is not None:
        if job.kind != "transformation":
            raise JobStateConflict("The task kind does not match its durable job.")
        transformation = db.query(Transformation).filter(Transformation.id == transformation_id).first()
        if transformation is not None and (
            job.transformation_id != transformation.id
            or job.dataset_id != transformation.dataset_id
            or job.owner_id != transformation.user_id
            or transformation.task_id != task_id
        ):
            raise JobStateConflict("The task arguments do not match the job's transformation.")


def _cancellation_pending(db, task_id: str) -> bool:
    job = JobService.get(db, task_id)
    return bool(job and job.status in CANCELLATION_JOB_STATUSES)


def _retry_exhausted(task, db) -> bool:
    job = JobService.get(db, str(task.request.id))
    return bool(
        (task.max_retries is not None and task.request.retries >= task.max_retries)
        or (job and job.attempt_count >= job.max_attempts)
    )


def _fail_transformation(db, transformation_id: int, error_message: str) -> None:
    """Called only after acquiring the durable job's terminal-state fence."""
    transformation = db.query(Transformation).filter(Transformation.id == transformation_id).first()
    if transformation is None or transformation.status in {"completed", "undone"}:
        return
    if transformation.task_id:
        job = JobService.get(db, transformation.task_id)
        if job and job.attempt_token:
            ArtifactService.abandon_attempt(db, job.task_id, job.attempt_token)
    transformation.status = "failed"
    transformation.error_message = error_message[:2_000]
    dataset = db.query(Dataset).filter(Dataset.id == transformation.dataset_id).first()
    if (dataset and dataset.version == transformation.expected_version
            and dataset.stored_path == transformation.input_path):
        dataset.status = "ready"


def _lease_checkpoint(db, task_id: str, attempt_token: str) -> None:
    """Renew a job lease in its own short transaction."""
    try:
        JobService.ensure_active(
            db,
            task_id,
            attempt_token=attempt_token,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise


def _recover_transformation_finalization(
    task_id: str,
    attempt_token: str,
    transformation_id: int,
    error_message: str,
) -> str:
    """Resolve a failed or acknowledgement-ambiguous final commit safely."""
    recovery = SessionLocal()
    output_path: Path | None = None
    outcome = "failed"
    try:
        _validate_job_target(recovery, task_id, transformation_id=transformation_id)
        job = JobService.get(recovery, task_id)
        transformation = (
            recovery.query(Transformation)
            .execution_options(populate_existing=True)
            .filter(Transformation.id == transformation_id)
            .first()
        )
        dataset = None
        if transformation is not None:
            dataset = (
                recovery.query(Dataset)
                .execution_options(populate_existing=True)
                .filter(Dataset.id == transformation.dataset_id)
                .first()
            )
        if (
            job is not None
            and job.status == "SUCCESS"
            and transformation is not None
            and transformation.status in {"completed", "undone"}
            and job.transformation_id == transformation.id
            and job.dataset_id == transformation.dataset_id
            and job.owner_id == transformation.user_id
            and transformation.task_id == task_id
        ):
            recovery.rollback()
            return "completed"

        cancellation_requested = bool(
            job is not None and job.status == "CANCELLATION_REQUESTED"
        )
        if cancellation_requested:
            transitioned = JobService.cancel(
                recovery,
                task_id,
                attempt_token=attempt_token,
                enforce_attempt=True,
            )
            outcome = "cancelled"
        else:
            transitioned = JobService.fail(
                recovery,
                task_id,
                error_message,
                attempt_token=attempt_token,
            )
        if not transitioned:
            recovery.rollback()
            return "superseded"

        if transformation is not None:
            output_path = Path(transformation.output_path)
            transformation.status = "cancelled" if cancellation_requested else "failed"
            transformation.error_message = None if cancellation_requested else error_message[:2_000]
            if (
                dataset is not None
                and dataset.version == transformation.expected_version
                and dataset.stored_path == transformation.input_path
            ):
                dataset.status = "ready"
        if output_path is not None:
            ArtifactService.schedule_delete(recovery, output_path)
        ArtifactService.abandon_attempt(recovery, task_id, attempt_token)
        recovery.commit()
    except Exception:
        recovery.rollback()
        logger.exception(
            "Could not reconcile transformation %s after finalization failed.",
            transformation_id,
        )
        return "unknown"
    finally:
        recovery.close()

    if output_path is not None:
        try:
            storage.delete(output_path)
        except OSError:
            logger.warning(
                "Failed transformation artifact %s will be retried by orphan cleanup.",
                output_path,
            )
    return outcome


@celery_app.task(
    bind=True,
    name="datasets.import",
    autoretry_for=(OSError,),
    retry_backoff=True,
    max_retries=3,
    soft_time_limit=240,
    time_limit=300,
)
def import_dataset_task(self, dataset_id: int):
    task_id = str(self.request.id)
    attempt_token = uuid4().hex
    db = SessionLocal()
    try:
        _validate_job_target(db, task_id, dataset_id=dataset_id, kind="import")
        job, acquired = JobService.start(
            db,
            task_id,
            attempt_token=attempt_token,
            stage="loading",
        )
        if not acquired:
            return job.result_json or {"status": job.status.lower()}
        db.commit()
        dataset = db.query(Dataset).filter(Dataset.id == dataset_id).first()
        if not dataset:
            raise ValueError("Dataset no longer exists.")
        if dataset.status == "ready":
            result = {
                "status": "completed",
                "dataset_id": dataset.id,
                "rows": dataset.row_count,
                "columns": dataset.column_count,
                "version": dataset.version,
                "cached": True,
            }
            JobService.succeed(db, task_id, result, attempt_token=attempt_token)
            db.commit()
            return result

        dataset.status = "processing"
        JobService.progress(
            db,
            task_id,
            attempt_token=attempt_token,
            progress=25,
            stage="validating",
        )
        dataset_snapshot = SimpleNamespace(stored_path=str(dataset.stored_path), csv_options=dataset.csv_options)
        manifest = SnapshotService.manifest(db, dataset_id, dataset_snapshot.stored_path)
        manifest_identity = (manifest.sha256, manifest.size_bytes) if manifest else (None, None)
        db.commit()
        dimensions = run_inspection(
            SnapshotRef.from_dataset(dataset_snapshot), ResourcePolicy.configured(),
            checkpoint=lambda: _lease_checkpoint(db, task_id, attempt_token),
            build_preview_cache=manifest is not None,
            expected_sha256=manifest_identity[0], expected_size_bytes=manifest_identity[1],
        )
        _lease_checkpoint(db, task_id, attempt_token)
        dataset = (
            db.query(Dataset)
            .execution_options(populate_existing=True)
            .filter(Dataset.id == dataset_id)
            .first()
        )
        if not dataset:
            raise ValueError("Dataset no longer exists during import finalization.")
        JobService.progress(
            db,
            task_id,
            attempt_token=attempt_token,
            progress=80,
            stage="persisting",
        )
        if dataset.stored_path != dataset_snapshot.stored_path:
            raise ValueError("Dataset changed during import finalization.")
        cache = dimensions.get("preview_cache")
        if cache is not None:
            manifest = SnapshotService.manifest(db, dataset_id, dataset_snapshot.stored_path, lock=True)
            if manifest is None or manifest.availability != "AVAILABLE":
                raise ValueError("The import snapshot is no longer available.")
            manifest.preview_cache_json = cache["body"]
            manifest.preview_cache_sha256 = cache["sha256"]
        dataset.row_count = dimensions["rows"]
        dataset.column_count = dimensions["columns"]
        dataset.status = "ready"
        result = {
            "status": "completed",
            "dataset_id": dataset.id,
            "rows": dataset.row_count,
            "columns": dataset.column_count,
            "version": dataset.version,
            "progress": 100,
        }
        JobService.succeed(db, task_id, result, attempt_token=attempt_token)
        db.commit()
        return result
    except JobCancellationRequested:
        db.rollback()
        if not JobService.cancel(
            db,
            task_id,
            attempt_token=attempt_token,
            enforce_attempt=True,
        ):
            db.rollback()
            return {"status": "superseded", "dataset_id": dataset_id}
        cancelled = db.query(Dataset).filter(Dataset.id == dataset_id).first()
        cancelled_path: Path | None = None
        if cancelled and cancelled.status not in {"ready", "profiled"}:
            cancelled.status = "cancelled"
            cancelled.deleted_at = datetime.now(timezone.utc)
            cancelled_path = Path(cancelled.stored_path)
        if cancelled_path:
            ArtifactService.schedule_delete(db, cancelled_path)
        db.commit()
        if cancelled_path:
            storage.delete(cancelled_path)
        return {"status": "cancelled", "dataset_id": dataset_id}
    except JobLeaseUnavailable as exc:
        db.rollback()
        raise self.retry(
            exc=exc,
            countdown=exc.retry_after_seconds,
            max_retries=10,
        ) from exc
    except JobStateConflict:
        db.rollback()
        return {"status": "superseded", "dataset_id": dataset_id}
    except OSError as exc:
        db.rollback()
        if _cancellation_pending(db, task_id):
            if not JobService.cancel(
                db,
                task_id,
                attempt_token=attempt_token,
                enforce_attempt=True,
            ):
                db.rollback()
                return {"status": "superseded", "dataset_id": dataset_id}
            cancelled = db.query(Dataset).filter(Dataset.id == dataset_id).first()
            cancelled_path = None
            if cancelled and cancelled.status not in {"ready", "profiled"}:
                cancelled.status = "cancelled"
                cancelled.deleted_at = datetime.now(timezone.utc)
                cancelled_path = Path(cancelled.stored_path)
            if cancelled_path:
                ArtifactService.schedule_delete(db, cancelled_path)
            db.commit()
            if cancelled_path:
                storage.delete(cancelled_path)
            return {"status": "cancelled", "dataset_id": dataset_id}
        retryable = db.query(Dataset).filter(Dataset.id == dataset_id).first()
        failed_path: Path | None = None
        if _retry_exhausted(self, db):
            transitioned = JobService.fail(
                db,
                task_id,
                str(exc),
                attempt_token=attempt_token,
            )
            if not transitioned:
                db.rollback()
                return {"status": "superseded", "dataset_id": dataset_id}
            if retryable:
                retryable.status = "failed"
                failed_path = Path(retryable.stored_path)
        else:
            transitioned = JobService.retry(db, task_id, str(exc), attempt_token=attempt_token)
            if not transitioned:
                db.rollback()
                return {"status": "superseded", "dataset_id": dataset_id}
            if retryable:
                retryable.status = "queued"
        if failed_path:
            ArtifactService.schedule_delete(db, failed_path)
        db.commit()
        if failed_path:
            storage.delete(failed_path)
        raise
    except Exception as exc:
        db.rollback()
        failed = db.query(Dataset).filter(Dataset.id == dataset_id).first()
        failed_path = None
        transitioned = JobService.fail(
            db,
            task_id,
            str(exc),
            attempt_token=attempt_token,
        )
        if not transitioned:
            db.rollback()
            return {"status": "superseded", "dataset_id": dataset_id}
        if failed:
            failed.status = "failed"
            failed_path = Path(failed.stored_path)
        if failed_path:
            ArtifactService.schedule_delete(db, failed_path)
        db.commit()
        if failed_path:
            storage.delete(failed_path)
        raise
    finally:
        db.close()


@celery_app.task(
    bind=True,
    name="datasets.profile",
    autoretry_for=(OSError,),
    retry_backoff=True,
    max_retries=3,
    soft_time_limit=240,
    time_limit=300,
)
def profile_dataset_task(self, dataset_id: int):
    task_id = str(self.request.id)
    attempt_token = uuid4().hex
    db = SessionLocal()
    expected_version: int | None = None
    input_path: str | None = None

    def restore_ready() -> None:
        # The caller already fenced the job. Never reset a newer operation's
        # state when this attempt failed after its source snapshot changed.
        if expected_version is not None and input_path is not None:
            db.query(Dataset).filter(
                Dataset.id == dataset_id,
                Dataset.version == expected_version,
                Dataset.stored_path == input_path,
                Dataset.status == "profiling",
                Dataset.deleted_at.is_(None),
            ).update({Dataset.status: "ready"}, synchronize_session=False)

    try:
        _validate_job_target(db, task_id, dataset_id=dataset_id, kind="profile")
        identity = JobService.get(db, task_id)
        if identity is None:
            raise JobStateConflict("The profile task has no durable job record.")
        owner_id = int(identity.owner_id)
        JobService.lock_owner(db, owner_id)
        job, acquired = JobService.start(
            db,
            task_id,
            attempt_token=attempt_token,
            stage="loading",
        )
        if not acquired:
            return job.result_json or {"status": job.status.lower()}
        db.commit()
        JobService.lock_owner(db, owner_id)
        JobService.ensure_active(db, task_id, attempt_token=attempt_token)
        dataset = (
            db.query(Dataset)
            .execution_options(populate_existing=True)
            .filter(Dataset.id == dataset_id, Dataset.deleted_at.is_(None))
            .with_for_update()
            .first()
        )
        if dataset is None:
            raise ValueError("Dataset no longer exists.")
        expected_version = int(dataset.version)
        input_path = str(dataset.stored_path)
        if dataset.profile_json:
            result = {"status": "completed", "dataset_id": dataset.id, "cached": True}
            JobService.succeed(db, task_id, result, attempt_token=attempt_token)
            db.commit()
            return result
        if dataset.status != "profiling":
            DatasetService.ensure_ready(dataset)
        dataset.status = "profiling"
        JobService.progress(
            db,
            task_id,
            attempt_token=attempt_token,
            progress=15,
            stage="reading",
        )
        dataset_snapshot = SimpleNamespace(stored_path=input_path, csv_options=dataset.csv_options)
        expected = SnapshotService.input_identity(db, dataset_id, input_path)
        db.commit()
        profile = run_profile(
            SnapshotRef.from_dataset(dataset_snapshot), ResourcePolicy.configured(),
            checkpoint=lambda: _lease_checkpoint(db, task_id, attempt_token),
            expected_sha256=expected[1] if expected else None, expected_size_bytes=expected[2] if expected else None,
        )
        verified = SnapshotService.verify_read(input_path, expected) if expected else None
        JobService.ensure_result_size(profile, label="Dataset profile")
        _lease_checkpoint(db, task_id, attempt_token)
        JobService.lock_owner(db, owner_id)
        JobService.progress(
            db,
            task_id,
            attempt_token=attempt_token,
            progress=80,
            stage="persisting",
        )
        dataset = (
            db.query(Dataset)
            .execution_options(populate_existing=True)
            .filter(Dataset.id == dataset_id)
            .with_for_update()
            .first()
        )
        if (
            dataset is None or dataset.deleted_at is not None
            or dataset.version != expected_version or dataset.stored_path != input_path
            or dataset.status != "profiling"
        ):
            raise ValueError("Dataset changed while its profile was being built.")
        if SnapshotService.input_identity(db, dataset_id, input_path, lock=True) != expected:
            raise ValueError("The input snapshot manifest changed while profiling.")
        if verified:
            SnapshotService.verify_unchanged(input_path, verified)
        dataset.profile_json = profile
        dataset.status = "profiled"
        result = {"status": "completed", "dataset_id": dataset.id, "progress": 100}
        JobService.succeed(db, task_id, result, attempt_token=attempt_token)
        db.commit()
        return result
    except JobCancellationRequested:
        db.rollback()
        if not JobService.cancel(
            db,
            task_id,
            attempt_token=attempt_token,
            enforce_attempt=True,
        ):
            db.rollback()
            return {"status": "superseded", "dataset_id": dataset_id}
        restore_ready()
        db.commit()
        return {"status": "cancelled", "dataset_id": dataset_id}
    except JobLeaseUnavailable as exc:
        db.rollback()
        raise self.retry(
            exc=exc,
            countdown=exc.retry_after_seconds,
            max_retries=10,
        ) from exc
    except JobStateConflict:
        db.rollback()
        return {"status": "superseded", "dataset_id": dataset_id}
    except OSError as exc:
        db.rollback()
        if _cancellation_pending(db, task_id):
            if not JobService.cancel(
                db,
                task_id,
                attempt_token=attempt_token,
                enforce_attempt=True,
            ):
                db.rollback()
                return {"status": "superseded", "dataset_id": dataset_id}
            restore_ready()
            db.commit()
            return {"status": "cancelled", "dataset_id": dataset_id}
        if _retry_exhausted(self, db):
            transitioned = JobService.fail(
                db,
                task_id,
                str(exc),
                attempt_token=attempt_token,
            )
            if not transitioned:
                db.rollback()
                return {"status": "superseded", "dataset_id": dataset_id}
        else:
            transitioned = JobService.retry(db, task_id, str(exc), attempt_token=attempt_token)
            if not transitioned:
                db.rollback()
                return {"status": "superseded", "dataset_id": dataset_id}
        restore_ready()
        db.commit()
        raise
    except Exception as exc:
        db.rollback()
        transitioned = JobService.fail(
            db,
            task_id,
            str(exc),
            attempt_token=attempt_token,
        )
        if not transitioned:
            db.rollback()
            return {"status": "superseded", "dataset_id": dataset_id}
        restore_ready()
        db.commit()
        raise
    finally:
        db.close()


@celery_app.task(
    bind=True,
    name="datasets.transform_preview",
    autoretry_for=(OSError,),
    retry_backoff=True,
    max_retries=2,
    soft_time_limit=180,
    time_limit=240,
)
def preview_transformation_task(
    self,
    dataset_id: int,
    operation: str,
    parameters: dict,
    expected_version: int,
    engine_name: str = "pandas",
    operation_version: str = "1.0.0",
):
    task_id = str(self.request.id)
    attempt_token = uuid4().hex
    db = SessionLocal()
    preview_path: Path | None = None
    try:
        _validate_job_target(db, task_id, dataset_id=dataset_id, kind="transformation-preview")
        job, acquired = JobService.start(
            db,
            task_id,
            attempt_token=attempt_token,
            progress=20,
            stage="reading",
        )
        if not acquired:
            return job.result_json or {"status": job.status.lower()}
        db.commit()
        dataset = db.query(Dataset).filter(Dataset.id == dataset_id).first()
        if not dataset:
            raise ValueError("Dataset not found.")
        if dataset.version != expected_version:
            raise ValueError("Dataset version changed before preview execution.")
        stored_path = str(dataset.stored_path)
        expected = SnapshotService.input_identity(db, dataset_id, stored_path)
        dataset_snapshot = SimpleNamespace(status=str(dataset.status), stored_path=stored_path, csv_options=dataset.csv_options)
        owner_id = int(job.owner_id)
        final_path = storage.root / f"preview-{uuid4().hex}.parquet"
        preview_path = storage.temporary_version_path(final_path)
        ArtifactService.reserve(
            db, owner_id=owner_id, task_id=task_id, attempt_token=attempt_token,
            final_path=final_path, temporary_path=preview_path,
        )
        quota_remaining = max(
            0, settings.USER_STORAGE_QUOTA_MB * 1024 * 1024
            - DatasetService.tracked_storage_usage_bytes(db, owner_id),
        )
        db.commit()
        verified = SnapshotService.verify_read(stored_path, expected) if expected else None
        result = DatasetService.preview_transformation(
            dataset_snapshot, operation, parameters, engine_name=engine_name, operation_version=operation_version,
            output_path=preview_path, quota_remaining_bytes=quota_remaining,
            checkpoint=lambda: _lease_checkpoint(db, task_id, attempt_token),
        )
        if verified:
            SnapshotService.verify_unchanged(stored_path, verified)
        _lease_checkpoint(db, task_id, attempt_token)
        current_dataset = (
            db.query(Dataset)
            .execution_options(populate_existing=True)
            .filter(Dataset.id == dataset_id)
            .first()
        )
        if (
            not current_dataset
            or current_dataset.version != expected_version
            or current_dataset.stored_path != stored_path
        ):
            raise ValueError("Dataset changed while the transformation preview was being built.")
        JobService.succeed(db, task_id, result, attempt_token=attempt_token)
        db.commit()
        return result
    except JobCancellationRequested:
        db.rollback()
        if not JobService.cancel(
            db,
            task_id,
            attempt_token=attempt_token,
            enforce_attempt=True,
        ):
            db.rollback()
            return {"status": "superseded", "dataset_id": dataset_id}
        db.commit()
        return {"status": "cancelled", "dataset_id": dataset_id}
    except JobLeaseUnavailable as exc:
        db.rollback()
        raise self.retry(
            exc=exc,
            countdown=exc.retry_after_seconds,
            max_retries=10,
        ) from exc
    except JobStateConflict:
        db.rollback()
        return {"status": "superseded", "dataset_id": dataset_id}
    except OSError as exc:
        db.rollback()
        if _cancellation_pending(db, task_id):
            if not JobService.cancel(
                db,
                task_id,
                attempt_token=attempt_token,
                enforce_attempt=True,
            ):
                db.rollback()
                return {"status": "superseded", "dataset_id": dataset_id}
            db.commit()
            return {"status": "cancelled", "dataset_id": dataset_id}
        if _retry_exhausted(self, db):
            transitioned = JobService.fail(
                db,
                task_id,
                str(exc),
                attempt_token=attempt_token,
            )
        else:
            transitioned = JobService.retry(db, task_id, str(exc), attempt_token=attempt_token)
        if not transitioned:
            db.rollback()
            return {"status": "superseded", "dataset_id": dataset_id}
        db.commit()
        raise
    except Exception as exc:
        db.rollback()
        transitioned = JobService.fail(
            db,
            task_id,
            str(exc),
            attempt_token=attempt_token,
        )
        if not transitioned:
            db.rollback()
            return {"status": "superseded", "dataset_id": dataset_id}
        db.commit()
        raise
    finally:
        if preview_path is not None:
            # Preview bytes never become a dataset head. Durable reservations
            # let the collector finish this work even after process termination.
            db.rollback()
            try:
                ArtifactService.abandon_attempt(db, task_id, attempt_token)
                db.commit()
                storage.delete(preview_path)
            except Exception:
                db.rollback()
                logger.warning("Preview artifact cleanup deferred for job %s.", task_id, exc_info=True)
        db.close()


@celery_app.task(
    bind=True,
    name="datasets.transform",
    autoretry_for=(OSError,),
    retry_backoff=True,
    max_retries=2,
    soft_time_limit=240,
    time_limit=300,
)
def transform_dataset_task(self, transformation_id: int):
    task_id = str(self.request.id)
    attempt_token = uuid4().hex
    db = SessionLocal()
    completed: Transformation | None = None
    result: dict | None = None
    try:
        _validate_job_target(db, task_id, transformation_id=transformation_id)
        job, acquired = JobService.start(
            db,
            task_id,
            attempt_token=attempt_token,
            progress=20,
            stage="reading",
        )
        if not acquired:
            return job.result_json or {"status": job.status.lower()}
        db.commit()
        transformation = db.query(Transformation).filter(Transformation.id == transformation_id).first()
        if not transformation:
            raise ValueError("Transformation no longer exists.")
        completed = DatasetService.execute_prepared_transformation(
            db,
            transformation_id,
            attempt_token=attempt_token,
            checkpoint=lambda: _lease_checkpoint(db, task_id, attempt_token),
            transaction_fence=lambda: JobService.progress(
                db,
                task_id,
                attempt_token=attempt_token,
                progress=90,
                stage="persisting",
            ),
        )
        result = {
            "status": "completed",
            "transformation_id": completed.id,
            "dataset_id": completed.dataset_id,
            "before_rows": completed.before_rows,
            "after_rows": completed.after_rows,
            "before_columns": completed.before_columns,
            "after_columns": completed.after_columns,
            "progress": 100,
        }
        JobService.succeed(db, task_id, result, attempt_token=attempt_token)
        db.commit()
        return result
    except JobCancellationRequested:
        db.rollback()
        if not JobService.cancel(
            db,
            task_id,
            attempt_token=attempt_token,
            enforce_attempt=True,
        ):
            db.rollback()
            return {"status": "superseded", "transformation_id": transformation_id}
        cancelled = db.query(Transformation).filter(Transformation.id == transformation_id).first()
        cancelled_path: Path | None = None
        if cancelled:
            cancelled_path = Path(cancelled.output_path)
            cancelled.status = "cancelled"
            cancelled.error_message = None
            dataset = db.query(Dataset).filter(Dataset.id == cancelled.dataset_id).first()
            if dataset and dataset.version == cancelled.expected_version:
                dataset.status = "ready"
        if cancelled_path:
            ArtifactService.schedule_delete(db, cancelled_path)
        db.commit()
        if cancelled_path:
            storage.delete(cancelled_path)
        return {"status": "cancelled", "transformation_id": transformation_id}
    except JobLeaseUnavailable as exc:
        db.rollback()
        raise self.retry(
            exc=exc,
            countdown=exc.retry_after_seconds,
            max_retries=10,
        ) from exc
    except JobStateConflict:
        db.rollback()
        if completed is not None:
            outcome = _recover_transformation_finalization(
                task_id,
                attempt_token,
                transformation_id,
                "The worker attempt lost ownership while finalizing the transformation.",
            )
            if outcome == "completed" and result is not None:
                return result
            if outcome == "cancelled":
                return {"status": "cancelled", "transformation_id": transformation_id}
        return {"status": "superseded", "transformation_id": transformation_id}
    except OSError as exc:
        db.rollback()
        if completed is not None:
            outcome = _recover_transformation_finalization(
                task_id,
                attempt_token,
                transformation_id,
                str(exc),
            )
            if outcome == "completed" and result is not None:
                return result
            if outcome in {"cancelled", "superseded"}:
                return {"status": outcome, "transformation_id": transformation_id}
            raise
        if _cancellation_pending(db, task_id):
            if not JobService.cancel(
                db,
                task_id,
                attempt_token=attempt_token,
                enforce_attempt=True,
            ):
                db.rollback()
                return {"status": "superseded", "transformation_id": transformation_id}
            cancelled = db.query(Transformation).filter(Transformation.id == transformation_id).first()
            cancelled_path = None
            if cancelled:
                cancelled_path = Path(cancelled.output_path)
                cancelled.status = "cancelled"
                cancelled.error_message = None
                dataset = db.query(Dataset).filter(Dataset.id == cancelled.dataset_id).first()
                if dataset and dataset.version == cancelled.expected_version:
                    dataset.status = "ready"
            if cancelled_path:
                ArtifactService.schedule_delete(db, cancelled_path)
            db.commit()
            if cancelled_path:
                storage.delete(cancelled_path)
            return {"status": "cancelled", "transformation_id": transformation_id}
        if _retry_exhausted(self, db):
            transitioned = JobService.fail(
                db,
                task_id,
                str(exc),
                attempt_token=attempt_token,
            )
        else:
            transitioned = JobService.retry(db, task_id, str(exc), attempt_token=attempt_token)
            if not transitioned:
                db.rollback()
                return {"status": "superseded", "transformation_id": transformation_id}
            retryable = db.query(Transformation).filter(Transformation.id == transformation_id).first()
            if retryable:
                retryable.status = "pending"
                retryable.error_message = str(exc)[:2_000]
                dataset = db.query(Dataset).filter(Dataset.id == retryable.dataset_id).first()
                if dataset and dataset.version == retryable.expected_version:
                    dataset.status = "transforming"
        if not transitioned:
            db.rollback()
            return {"status": "superseded", "transformation_id": transformation_id}
        if _retry_exhausted(self, db):
            _fail_transformation(db, transformation_id, str(exc))
        db.commit()
        raise
    except Exception as exc:
        db.rollback()
        if completed is not None:
            outcome = _recover_transformation_finalization(
                task_id,
                attempt_token,
                transformation_id,
                str(exc),
            )
            if outcome == "completed" and result is not None:
                return result
            if outcome in {"cancelled", "superseded"}:
                return {"status": outcome, "transformation_id": transformation_id}
            raise
        transitioned = JobService.fail(
            db,
            task_id,
            str(exc),
            attempt_token=attempt_token,
        )
        if not transitioned:
            db.rollback()
            return {"status": "superseded", "transformation_id": transformation_id}
        _fail_transformation(db, transformation_id, str(exc))
        db.commit()
        raise
    finally:
        db.close()
