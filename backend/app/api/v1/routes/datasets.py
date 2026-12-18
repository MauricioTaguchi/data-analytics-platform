import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import ValidationError
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from app.api.deps import get_current_user
from app.core.config import settings
from app.db.session import SessionLocal, get_db
from app.models.dataset import Dataset
from app.models.dataset_event import DatasetEvent
from app.models.job import JobRecord
from app.models.project import Project
from app.models.report import Report
from app.models.transformation import Transformation
from app.models.user import User
from app.schemas.dataset import (
    CsvImportOptions,
    DatasetProfileResponse,
    DatasetEventResponse,
    DatasetResponse,
    DatasetUploadJobResponse,
    JobResponse,
    PreviewResponse,
    TransformationJobResponse,
    TransformationRequest,
    TransformationResponse,
    UndoRequest,
    UndoResponse,
)
from app.services.artifact_service import ArtifactService
from app.services.dataset_audit_service import DatasetAuditService
from app.services.preview_cache_service import PreviewCacheService
from app.services.snapshot_service import SnapshotService
from app.services.dataset_service import (
    DatasetExpansionLimitError,
    DatasetService,
    PreviewCapacityError,
    UserStorageQuotaError,
)
from app.services.job_service import (
    ACTIVE_JOB_STATUSES,
    JobCapacityExceeded,
    JobService,
    TERMINAL_JOB_STATUSES,
    database_now,
)
from app.services.outbox_service import OutboxService
from app.services.operations import operation_catalog, validate_operation_capability
from app.services.engines import EngineCapabilityError, EngineResourceLimitError
from app.services.storage_service import (
    StorageCapacityError,
    UploadSizeLimitError,
    storage,
)
from app.tasks.dataset_tasks import (
    import_dataset_task,
    preview_transformation_task,
    profile_dataset_task,
    transform_dataset_task,
)
from app.worker import celery_app

router = APIRouter()
logger = logging.getLogger("dataflow.jobs")


@router.get("/operations")
def list_operation_contracts(user: User = Depends(get_current_user)):
    """Discover versioned parameter schemas and supported engine/input pairs."""
    return operation_catalog()


def resolve_task_id(requested_task_id: UUID | None) -> str:
    return str(requested_task_id or uuid4())


def owned_dataset(db: Session, dataset_id: int, owner_id: int) -> Dataset:
    dataset = (
        db.query(Dataset)
        .join(Project)
        .filter(
            Dataset.id == dataset_id,
            Dataset.deleted_at.is_(None),
            Project.owner_id == owner_id, Project.deleted_at.is_(None),
        )
        .first()
    )
    if not dataset:
        raise HTTPException(status_code=404, detail="Dataset not found.")
    return dataset


def register_job(
    db: Session,
    task_id: str,
    user_id: int,
    dataset_id: int,
    kind: str,
    task_args: list,
    **extra,
) -> JobRecord:
    try:
        job = JobService.create(
            db,
            task_id=task_id,
            owner_id=user_id,
            dataset_id=dataset_id,
            kind=kind,
            report_id=extra.get("report_id"),
            transformation_id=extra.get("transformation_id"),
        )
    except JobCapacityExceeded as exc:
        db.rollback()
        raise HTTPException(
            status_code=429,
            detail=str(exc),
            headers={"Retry-After": str(settings.UPLOAD_RATE_LIMIT_WINDOW_SECONDS)},
        ) from exc
    OutboxService.enqueue(db, task_id=task_id, kind=kind, args=task_args)
    return job


def dispatch_or_defer(db: Session, task_id: str, task) -> None:
    try:
        if not OutboxService.dispatch_task(db, task_id, task):
            logger.warning("Task %s remains in the transactional outbox for retry.", task_id)
    except Exception:
        # The domain state and outbox were committed before this best-effort
        # fast path. Keep the accepted 202 response and let the scheduler retry.
        db.rollback()
        logger.exception("Immediate dispatch failed for task %s; the outbox will retry.", task_id)


def fail_reserved_import(db: Session, task_id: str, owner_id: int, message: str) -> None:
    """Only an unattached reservation can fail during admission."""
    db.rollback()
    JobService.fail_upload_reservation(db, task_id, owner_id, message)
    db.commit()


def recover_import_commit(task_id: str, owner_id: int, dataset_id: int, staged_path: Path) -> str | None:
    """Resolve an ambiguous upload commit without unlinking a committed input."""
    with SessionLocal() as recovery:
        job = (recovery.query(JobRecord)
               .filter_by(task_id=task_id, owner_id=owner_id, kind="import")
               .with_for_update().first())
        if job is None:
            return None
        if job.dataset_id == dataset_id:
            # The worker may already have completed, or even advanced the head.
            # The manifest retains the exact file admitted with this job.
            if SnapshotService.manifest(recovery, dataset_id, staged_path) is not None:
                return str(job.status)
            return None
        if job.dataset_id is None:
            JobService.fail_upload_reservation(
                recovery, task_id, owner_id, "Upload admission did not commit.",
            )
            ArtifactService.schedule_delete(recovery, staged_path, owner_id=owner_id)
            recovery.commit()
        return None


def attach_reserved_import(
    db: Session,
    task_id: str,
    owner_id: int,
    dataset_id: int,
) -> bool:
    """Attach a staged dataset only while its import reservation is pending."""
    # Measure the deadline after any wait for cancellation or reconciliation.
    JobService._lock_job(db, task_id)
    updated = (
        db.query(JobRecord)
        .filter(
            JobRecord.task_id == task_id,
            JobRecord.owner_id == owner_id,
            JobRecord.kind == "import",
            JobRecord.status == "PENDING",
            JobRecord.stage == "uploading",
            JobRecord.dataset_id.is_(None),
            JobRecord.lease_expires_at > database_now(db),
        )
        .update(
            {
                JobRecord.dataset_id: dataset_id,
                JobRecord.stage: "dispatch_pending",
                JobRecord.lease_expires_at: None,
            },
            synchronize_session=False,
        )
    )
    return updated == 1


@router.post(
    "/project/{project_id}",
    response_model=DatasetUploadJobResponse,
    status_code=202,
)
async def upload_dataset(
    project_id: int,
    file: UploadFile = File(...),
    csv_options: Annotated[str | None, Form(max_length=256_000)] = None,
    requested_task_id: UUID | None = Header(default=None, alias="X-Task-ID"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    # Validate the parent while authenticated admission holds the owner lock,
    # before reserving a job or staging bytes for a removed/foreign project.
    owner_id = int(user.id)
    try:
        DatasetService.ensure_project(db, project_id, owner_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Project not found.") from exc
    options = None
    if csv_options is not None:
        if Path(file.filename or "").suffix.lower() != ".csv":
            raise HTTPException(status_code=422, detail="CSV options can only be used with a CSV file.")
        try:
            options = CsvImportOptions.model_validate_json(csv_options).model_dump()
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail="Invalid CSV options: " + exc.errors()[0]["msg"]) from exc
    task_id = resolve_task_id(requested_task_id)
    existing = JobService.owned(db, task_id, owner_id)
    if existing:
        if existing.kind != "import":
            raise HTTPException(status_code=409, detail="X-Task-ID is already in use.")
        if existing.dataset_id is None:
            if existing.status in TERMINAL_JOB_STATUSES:
                raise HTTPException(
                    status_code=409,
                    detail=f"The reserved upload finished with status {existing.status}.",
                )
            raise HTTPException(
                status_code=425,
                detail="The upload associated with X-Task-ID is still being staged.",
                headers={"Retry-After": "1"},
            )
        prior_dataset = db.get(Dataset, existing.dataset_id)
        prior_project = db.get(Project, prior_dataset.project_id) if prior_dataset else None
        if (not prior_dataset or prior_dataset.deleted_at is not None or not prior_project
                or prior_project.deleted_at is not None or prior_project.id != project_id
                or prior_dataset.csv_options != options):
            raise HTTPException(status_code=409, detail="X-Task-ID is already in use. Start a new upload.")
        return {
            "dataset_id": existing.dataset_id,
            "task_id": existing.task_id,
            "status": existing.status,
        }

    try:
        reservation = JobService.create(
            db,
            task_id=task_id,
            owner_id=owner_id,
            dataset_id=None,
            kind="import",
        )
        reservation.stage = "uploading"
        # FastAPI has already received the body. Bound only local staging,
        # including validation, hashing and the final admission transaction.
        reservation.lease_expires_at = database_now(db) + timedelta(seconds=settings.UPLOAD_STAGING_TIMEOUT_SECONDS)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="X-Task-ID is already in use. Start a new upload.") from exc
    except JobCapacityExceeded as exc:
        db.rollback()
        raise HTTPException(
            status_code=429,
            detail=str(exc),
            headers={"Retry-After": str(settings.UPLOAD_RATE_LIMIT_WINDOW_SECONDS)},
        ) from exc

    dataset = None
    staged_path: Path | None = None
    try:
        dataset = await DatasetService.stage_upload(
            db,
            project_id,
            owner_id,
            file,
            capacity_task_id=task_id,
        )
        dataset.csv_options = options
        dataset_id = int(dataset.id)
        staged_path = Path(dataset.stored_path)
        if not attach_reserved_import(db, task_id, owner_id, dataset_id):
            raise HTTPException(
                status_code=409,
                detail="The upload was cancelled or expired before staging completed.",
            )
        OutboxService.enqueue(db, task_id=task_id, kind="import", args=[dataset_id])
    except JobCapacityExceeded as exc:
        fail_reserved_import(db, task_id, owner_id, str(exc))
        raise HTTPException(
            status_code=429,
            detail=str(exc),
            headers={"Retry-After": str(settings.UPLOAD_RATE_LIMIT_WINDOW_SECONDS)},
        ) from exc
    except (UploadSizeLimitError, DatasetExpansionLimitError, UserStorageQuotaError) as exc:
        fail_reserved_import(db, task_id, owner_id, str(exc))
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except StorageCapacityError as exc:
        fail_reserved_import(db, task_id, owner_id, str(exc))
        raise HTTPException(status_code=507, detail=str(exc)) from exc
    except ValueError as exc:
        fail_reserved_import(db, task_id, owner_id, str(exc))
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        fail_reserved_import(db, task_id, owner_id, str(exc))
        if staged_path:
            storage.delete(staged_path)
        raise

    # Once commit starts a connection error cannot establish whether it applied.
    # Keep the file on disk even if the independent recovery read also fails.
    try:
        db.commit()
    except Exception as exc:
        try:
            db.rollback()
            status = recover_import_commit(task_id, owner_id, dataset_id, staged_path)
        except Exception:
            logger.exception("Could not confirm upload admission for task %s.", task_id)
            status = None
        if status is None:
            raise HTTPException(
                status_code=503, detail="Upload could not be confirmed. Check the task before retrying.",
            ) from exc
        # The durable outbox owns delivery, even if the scheduler beat this read.
        return {"dataset_id": dataset_id, "task_id": task_id, "status": status}

    dispatch_or_defer(db, task_id, import_dataset_task)
    return {"dataset_id": dataset_id, "task_id": task_id, "status": "PENDING"}


@router.get("/project/{project_id}", response_model=list[DatasetResponse])
def list_datasets(
    project_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    try:
        DatasetService.ensure_project(db, project_id, user.id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Project not found.") from exc
    return (
        db.query(Dataset)
        .filter(Dataset.project_id == project_id, Dataset.deleted_at.is_(None))
        .order_by(Dataset.created_at.desc())
        .all()
    )


@router.get("/{dataset_id}", response_model=DatasetResponse)
def get_dataset(
    dataset_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return owned_dataset(db, dataset_id, user.id)


@router.get("/{dataset_id}/preview", response_model=PreviewResponse)
def preview_dataset(
    dataset_id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    try:
        dataset = owned_dataset(db, dataset_id, user.id)
        manifest = SnapshotService.manifest(db, dataset.id, dataset.stored_path)
        metadata = PreviewCacheService.metadata(manifest)
        if manifest is not None and metadata is None:
            if manifest.availability != "AVAILABLE":
                raise ValueError("The input snapshot has expired.")
            metadata = {"source_sha256": manifest.sha256, "source_size_bytes": manifest.size_bytes}
        source = SimpleNamespace(
            stored_path=dataset.stored_path, status=dataset.status,
            preview_cache=metadata, csv_options=dataset.csv_options,
        )
        # No database transaction/connection is held while a parser runs.
        db.rollback()
        return DatasetService.preview(source, page, page_size)
    except PreviewCapacityError as exc:
        raise HTTPException(status_code=429, detail=str(exc), headers={"Retry-After": "1"}) from exc
    except EngineResourceLimitError as exc:
        raise HTTPException(
            status_code=503, detail="The dataset preview exceeded its execution budget.",
            headers={"Retry-After": "1"},
        ) from exc
    except DatasetExpansionLimitError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


def _check_profile_source(db: Session, dataset: Dataset) -> None:
    try:
        path = dataset.stored_path
        expected = SnapshotService.input_identity(db, dataset.id, path)
        db.rollback()  # Release admission locks before hashing a cached profile's source.
        if expected:
            SnapshotService.verify_read(path, expected)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/{dataset_id}/profile", response_model=JobResponse, status_code=202)
def start_profile(
    dataset_id: int,
    requested_task_id: UUID | None = Header(default=None, alias="X-Task-ID"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    # Serialize admission with transformation/UNDO before changing dataset state.
    JobService.lock_owner(db, user.id)
    dataset = (
        db.query(Dataset)
        .join(Project, Project.id == Dataset.project_id)
        .filter(Dataset.id == dataset_id, Dataset.deleted_at.is_(None), Project.owner_id == user.id, Project.deleted_at.is_(None))
        .execution_options(populate_existing=True)
        .with_for_update(of=Dataset)
        .first()
    )
    if dataset is None:
        raise HTTPException(status_code=404, detail="Dataset not found.")
    if dataset.profile_json:
        _check_profile_source(db, dataset)
        return {"task_id": "cached", "status": "SUCCESS", "progress": 100}

    active_job = (
        db.query(JobRecord)
        .filter(
            JobRecord.dataset_id == dataset.id,
            JobRecord.kind == "profile",
            JobRecord.status.in_(ACTIVE_JOB_STATUSES),
        )
        .order_by(JobRecord.created_at.desc())
        .first()
    )
    if active_job:
        return {
            "task_id": active_job.task_id,
            "status": active_job.status,
            "progress": active_job.progress,
        }

    try:
        DatasetService.ensure_ready(dataset)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    # Persist the operation-specific state before dispatching the task. In eager
    # test mode (and with a fast worker in production), the task may start as
    # soon as apply_async is called and must not observe an ambiguous import
    # queue state.
    dataset.status = "profiling"
    task_id = resolve_task_id(requested_task_id)
    register_job(
        db,
        task_id,
        user.id,
        dataset_id,
        "profile",
        task_args=[dataset_id],
    )
    db.commit()
    dispatch_or_defer(db, task_id, profile_dataset_task)
    return {"task_id": task_id, "status": "PENDING", "progress": 0}


@router.get("/{dataset_id}/profile", response_model=DatasetProfileResponse)
def get_profile(
    dataset_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    dataset = owned_dataset(db, dataset_id, user.id)
    # The profile and revision are published in one database transaction. An
    # unversioned cache can be repopulated by a delayed worker after a mutation.
    profile = dataset.profile_json
    if not profile:
        raise HTTPException(status_code=404, detail="Profiling is not available yet.")
    _check_profile_source(db, dataset)
    return {"dataset_id": dataset_id, "profile": profile}


@router.get("/jobs/{task_id}", response_model=JobResponse)
def get_job_status(
    task_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if task_id == "cached":
        return {
            "task_id": task_id,
            "status": "SUCCESS",
            "progress": 100,
            "result": {"cached": True},
        }
    job = JobService.owned(db, task_id, user.id)
    if not job:
        archived = DatasetAuditService.archived_job(db, task_id, user.id)
        if archived is not None:
            return archived
        raise HTTPException(status_code=404, detail="Job not found.")
    if job.dataset_id is not None:
        dataset = db.get(Dataset, job.dataset_id)
        project = db.get(Project, dataset.project_id) if dataset else None
        # A cancelled import already used deleted_at before lifecycle removal;
        # preserve its terminal cancellation receipt, never removed dataset data.
        if (not dataset or not project or project.deleted_at is not None
                or (dataset.deleted_at is not None and dataset.status != "cancelled")):
            raise HTTPException(status_code=404, detail="Job not found.")
    return {
        "task_id": task_id,
        "status": job.status,
        "progress": job.progress,
        "stage": job.stage,
        "correlation_id": job.correlation_id,
        "error_message": job.error_message,
        "result": job.result_json,
    }


@router.delete("/jobs/{task_id}", status_code=204)
def cancel_job(
    task_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    job = JobService.owned(db, task_id, user.id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    if job.status in TERMINAL_JOB_STATUSES - {"CANCELLED"}:
        raise HTTPException(status_code=409, detail="Job has already finished.")
    if job.status == "CANCELLED":
        return None

    cancelled_upload_path = None
    if JobService.cancel_pending(db, task_id):
        job = (
            db.query(JobRecord)
            .execution_options(populate_existing=True)
            .filter(
                JobRecord.task_id == task_id,
                JobRecord.owner_id == user.id,
            )
            .first()
        )
        if not job:
            db.rollback()
            raise HTTPException(status_code=404, detail="Job not found.")
        dataset = db.query(Dataset).filter(Dataset.id == job.dataset_id).first()
        if job.kind == "profile" and dataset:
            dataset.status = "ready"
        elif job.kind == "import" and dataset:
            dataset.status = "cancelled"
            dataset.deleted_at = datetime.now(timezone.utc)
            cancelled_upload_path = Path(dataset.stored_path)
        elif job.kind == "transformation":
            transformation = db.query(Transformation).filter(
                Transformation.id == job.transformation_id
            ).first()
            if transformation:
                transformation.status = "cancelled"
                transformation.error_message = None
            if dataset and transformation and dataset.version == transformation.expected_version:
                dataset.status = "ready"
        elif job.kind == "report":
            report = db.query(Report).filter(Report.id == job.report_id).first()
            if report:
                report.status = "cancelled"
                report.error_message = None
        OutboxService.cancel(db, task_id)
        db.commit()
    else:
        # The worker may have acquired the row between the ownership read and
        # the cancellation request. Re-read after the failed PENDING CAS and
        # request cooperative cancellation only from the current state.
        db.rollback()
        current = JobService.owned(db, task_id, user.id)
        if not current or current.status in TERMINAL_JOB_STATUSES:
            if current and current.status == "CANCELLED":
                return None
            raise HTTPException(status_code=409, detail="Job has already finished.")
        if not JobService.request_cancellation(db, current):
            db.rollback()
            raise HTTPException(status_code=409, detail="Job has already finished.")
        db.commit()
    if cancelled_upload_path:
        try:
            storage.delete(cancelled_upload_path)
        except OSError:
            logger.warning(
                "Cancelled upload %s could not be removed immediately; scheduled cleanup will retry.",
                cancelled_upload_path,
            )
    try:
        celery_app.control.revoke(task_id, terminate=False)
    except Exception:
        logger.warning("Unable to send a broker revoke for job %s; durable cancellation remains active.", task_id)
    return None


@router.post(
    "/{dataset_id}/transform/preview",
    response_model=JobResponse,
    status_code=202,
)
def preview_transform(
    dataset_id: int,
    payload: TransformationRequest,
    requested_task_id: UUID | None = Header(default=None, alias="X-Task-ID"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    dataset = owned_dataset(db, dataset_id, user.id)
    if dataset.version != payload.expected_version:
        raise HTTPException(status_code=409, detail="Dataset version changed. Refresh and try again.")
    try:
        DatasetService.ensure_ready(dataset)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    engine_name = payload.engine or settings.TRANSFORMATION_ENGINE
    try:
        plan = validate_operation_capability(
            payload.operation, payload.parameters,
            engine_name=engine_name, input_path=Path(dataset.stored_path),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    task_id = resolve_task_id(requested_task_id)
    register_job(
        db,
        task_id,
        user.id,
        dataset_id,
        "transformation-preview",
        task_args=[dataset_id, payload.operation, payload.parameters, payload.expected_version, engine_name, plan.operation_version],
    )
    db.commit()
    dispatch_or_defer(db, task_id, preview_transformation_task)
    return {"task_id": task_id, "status": "PENDING", "progress": 0}


@router.post(
    "/{dataset_id}/transform",
    response_model=TransformationJobResponse,
    status_code=202,
)
def transform_dataset(
    dataset_id: int,
    payload: TransformationRequest,
    idempotency_key: str = Header(alias="Idempotency-Key"),
    requested_task_id: UUID | None = Header(default=None, alias="X-Task-ID"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if not idempotency_key.strip() or len(idempotency_key) > 120:
        raise HTTPException(status_code=400, detail="Idempotency-Key must contain 1 to 120 characters.")
    dataset = owned_dataset(db, dataset_id, user.id)
    try:
        transformation, created = DatasetService.prepare_transformation(
            db,
            dataset,
            payload.operation,
            payload.parameters,
            user.id,
            payload.expected_version,
            idempotency_key,
            engine_name=payload.engine,
        )
    except EngineCapabilityError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (ValueError, KeyError, TypeError) as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    if not created and transformation.task_id:
        return {
            "transformation_id": transformation.id,
            "task_id": transformation.task_id,
            "status": transformation.status,
            "reused": True,
        }

    transformation_id = int(transformation.id)
    task_id = resolve_task_id(requested_task_id)
    transformation.task_id = task_id
    register_job(
        db,
        task_id,
        user.id,
        dataset_id,
        "transformation",
        task_args=[transformation_id],
        transformation_id=transformation_id,
    )
    db.commit()
    dispatch_or_defer(db, task_id, transform_dataset_task)
    return {
        "transformation_id": transformation_id,
        "task_id": task_id,
        "status": "PENDING",
        "reused": not created,
    }


@router.get("/{dataset_id}/transformations", response_model=list[TransformationResponse])
def transformation_history(
    dataset_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    owned_dataset(db, dataset_id, user.id)
    return (
        db.query(Transformation)
        .filter(Transformation.dataset_id == dataset_id)
        .order_by(Transformation.created_at.desc())
        .all()
    )


@router.get("/{dataset_id}/events", response_model=list[DatasetEventResponse])
def dataset_events(
    dataset_id: int,
    after_version: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    owned_dataset(db, dataset_id, user.id)
    return (
        db.query(DatasetEvent)
        .filter(DatasetEvent.dataset_id == dataset_id, DatasetEvent.result_version > after_version)
        .order_by(DatasetEvent.result_version)
        .limit(limit)
        .all()
    )


@router.post("/{dataset_id}/transformations/undo", response_model=UndoResponse)
def undo_transformation(
    dataset_id: int,
    payload: UndoRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    dataset = owned_dataset(db, dataset_id, user.id)
    try:
        item = DatasetService.undo_last(
            db, dataset, user.id, expected_version=payload.expected_version,
            idempotency_key=idempotency_key,
        )
        return item
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc


def _download_path():
    # A request-scoped directory lives through streaming and is reclaimed on
    # disconnect. A replaced source path cannot change a verified response.
    with TemporaryDirectory(prefix="dataset-export-") as directory:
        yield Path(directory) / "verified"


@router.get("/{dataset_id}/export")
def export_dataset(
    dataset_id: int,
    destination: Path = Depends(_download_path),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    dataset = owned_dataset(db, dataset_id, user.id)
    try:
        DatasetService.ensure_ready(dataset)
        path = Path(dataset.stored_path)
        filename = f"processed-{Path(dataset.original_filename).stem}{path.suffix}"
        expected = SnapshotService.input_identity(db, dataset.id, path)
        db.rollback()
        with destination.open("xb") as output:
            SnapshotService.verify_read(path, expected, copy_to=output)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=503, detail="Could not prepare the download.") from exc
    return FileResponse(destination, filename=filename, media_type="application/octet-stream")
