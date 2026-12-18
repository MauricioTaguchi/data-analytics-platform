"""Content verification and opt-in retention of immutable dataset snapshots."""
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
from uuid import uuid4
from typing import BinaryIO

from sqlalchemy.orm import Session

from app.core.config import settings
from app.services.file_integrity import VerifiedFile, digest_file
from app.db.session import SessionLocal
from app.models.dataset import Dataset
from app.models.dataset_snapshot import DatasetSnapshot
from app.models.job import JobRecord
from app.models.project import Project
from app.models.transformation import Transformation
from app.services.job_service import CAPACITY_JOB_STATUSES, JobService


class SnapshotIntegrityError(ValueError):
    """A request cannot rely on the bytes for this revision."""


class SnapshotService:
    @staticmethod
    def verify_read(
        path: str | Path, expected: tuple[str, str, int] | None, *, copy_to: BinaryIO | None = None,
    ) -> VerifiedFile:
        """Check the bytes used for a live read. Exports stage exactly these bytes."""
        try:
            identity = digest_file(path, copy_to=copy_to)
        except ValueError as exc:
            raise SnapshotIntegrityError("The dataset snapshot is unavailable.") from exc
        if expected is not None and (identity.sha256, identity.size_bytes) != expected[1:]:
            raise SnapshotIntegrityError("The dataset snapshot failed integrity verification.")
        return identity

    @staticmethod
    def verify_unchanged(path: str | Path, identity: VerifiedFile) -> None:
        try:
            identity.assert_unchanged(path)
        except (OSError, ValueError) as exc:
            raise SnapshotIntegrityError("The dataset snapshot changed during the read.") from exc

    @staticmethod
    def digest(path: str | Path) -> VerifiedFile:
        return digest_file(path)

    @staticmethod
    def record(db: Session, *, dataset_id: int, path: str | Path, version: int, size_bytes: int, sha256: str) -> DatasetSnapshot:
        manifest = DatasetSnapshot(
            id=uuid4().hex, dataset_id=dataset_id, stored_path=os.path.abspath(path),
            version=version, size_bytes=size_bytes, sha256=sha256,
        )
        db.add(manifest)
        db.flush()
        return manifest

    @staticmethod
    def manifest(db: Session, dataset_id: int, path: str | Path, *, lock: bool = False) -> DatasetSnapshot | None:
        query = db.query(DatasetSnapshot).filter_by(dataset_id=dataset_id, stored_path=os.path.abspath(path))
        if lock:
            query = query.populate_existing().with_for_update()
        return query.first()

    @staticmethod
    def input_identity(db: Session, dataset_id: int, path: str | Path, *, lock: bool = False) -> tuple[str, str, int] | None:
        """Capture immutable values without carrying a mapped row across commits."""
        manifest = SnapshotService.manifest(db, dataset_id, path, lock=lock)
        if manifest is None:
            return None
        if manifest.availability != "AVAILABLE":
            raise SnapshotIntegrityError("The input snapshot has expired.")
        return str(manifest.id), str(manifest.sha256), int(manifest.size_bytes)

    @staticmethod
    def verify_input(path: str | Path, expected: tuple[str, str, int] | None) -> VerifiedFile:
        """Stream outside row locks. Legacy files have no origin digest to compare."""
        source = SnapshotService.digest(path)
        if expected and (source.sha256, source.size_bytes) != expected[1:]:
            raise ValueError("The transformation input failed integrity verification.")
        return source

    @staticmethod
    def verify(db: Session, dataset_id: int, path: str | Path) -> tuple[VerifiedFile, str | None]:
        manifest = SnapshotService.manifest(db, dataset_id, path)
        if manifest is not None and manifest.availability != "AVAILABLE":
            raise ValueError("The previous snapshot has expired under the retention policy; the active dataset was not changed.")
        identity = (manifest.id, manifest.size_bytes, manifest.sha256) if manifest else None
        # End the read transaction before potentially lengthy filesystem I/O.
        db.rollback()
        result = SnapshotService.digest(path)
        if identity and (result.size_bytes, result.sha256) != identity[1:]:
            raise ValueError("The previous snapshot failed integrity verification; the active dataset was not changed.")
        return result, identity[0] if identity else None

    @staticmethod
    def describe(db: Session, dataset: Dataset) -> list[dict]:
        target = (db.query(Transformation).filter_by(dataset_id=dataset.id, status="completed", output_path=dataset.stored_path)
                  .filter(Transformation.undone_at.is_(None)).order_by(Transformation.id.desc()).first())
        target_path = os.path.abspath(target.input_path) if target else None
        manifests = db.query(DatasetSnapshot).filter_by(dataset_id=dataset.id).order_by(DatasetSnapshot.version.desc()).all()
        entries = []
        known = set()
        for item in manifests:
            known.add(item.stored_path)
            entries.append({
                "id": item.id, "version": item.version, "sha256": item.sha256, "size_bytes": item.size_bytes,
                "integrity": "verified", "availability": item.availability, "pinned": item.pinned,
                "active": item.stored_path == os.path.abspath(dataset.stored_path),
                "restorable": item.stored_path == target_path and item.availability == "AVAILABLE",
                "created_at": item.created_at, "expired_at": item.expired_at,
            })
        legacy_paths = {os.path.abspath(dataset.stored_path)}
        for before, after in (db.query(Transformation.input_path, Transformation.output_path)
                              .filter(Transformation.dataset_id == dataset.id, Transformation.status.in_({"completed", "undone"}))):
            legacy_paths.update(os.path.abspath(p) for p in (before, after) if p)
        for path in sorted(legacy_paths - known):
            entries.append({
                "id": None, "version": None, "sha256": None, "size_bytes": None,
                "integrity": "unverified", "availability": "AVAILABLE", "pinned": False,
                "active": path == os.path.abspath(dataset.stored_path), "restorable": path == target_path,
                "created_at": None, "expired_at": None,
            })
        return entries

    @staticmethod
    def expire_history(*, limit: int = 100) -> dict:
        """Expire old unpinned history atomically with durable deletion intent.

        Legacy paths have no trustworthy original digest and are never expired
        automatically. Any active job conservatively protects its whole dataset.
        """
        from app.services.artifact_service import ArtifactService

        days = settings.SNAPSHOT_RETENTION_DAYS
        if days <= 0:
            return {"expired": 0, "enabled": False}
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        expired = 0
        with SessionLocal() as db:
            candidates = (db.query(DatasetSnapshot.id, DatasetSnapshot.dataset_id, Project.owner_id)
                          .join(Dataset, Dataset.id == DatasetSnapshot.dataset_id)
                          .join(Project, Project.id == Dataset.project_id)
                          .filter(DatasetSnapshot.availability == "AVAILABLE", DatasetSnapshot.pinned.is_(False),
                                  DatasetSnapshot.created_at < cutoff)
                          .order_by(DatasetSnapshot.retention_checked_at.asc().nulls_first(), DatasetSnapshot.created_at, DatasetSnapshot.id)
                          .limit(min(max(limit, 1), 1000)).all())
            db.rollback()
            for snapshot_id, dataset_id, owner_id in candidates:
                try:
                    JobService.lock_owner(db, owner_id)
                    dataset = db.query(Dataset).filter_by(id=dataset_id).populate_existing().with_for_update().one()
                    snapshot = db.query(DatasetSnapshot).filter_by(id=snapshot_id).populate_existing().with_for_update().one()
                    snapshot.retention_checked_at = datetime.now(timezone.utc)
                    recent = {value for (value,) in db.query(DatasetSnapshot.id).filter_by(dataset_id=dataset_id, availability="AVAILABLE")
                              .order_by(DatasetSnapshot.version.desc()).limit(settings.SNAPSHOT_RETENTION_KEEP_LAST)}
                    inflight = db.query(JobRecord.task_id).filter(JobRecord.dataset_id == dataset_id, JobRecord.status.in_(CAPACITY_JOB_STATUSES)).first()
                    if (snapshot.availability != "AVAILABLE" or snapshot.pinned or snapshot.id in recent or inflight or
                            snapshot.stored_path == os.path.abspath(dataset.stored_path)):
                        db.commit()
                        continue
                    snapshot.availability = "EXPIRED"
                    snapshot.expired_at = datetime.now(timezone.utc)
                    # Derived presentation data has no audit value after its
                    # source expires; retain only the original manifest.
                    snapshot.preview_cache_json = None
                    snapshot.preview_cache_sha256 = None
                    ArtifactService.schedule_delete(db, snapshot.stored_path, owner_id=owner_id)
                    db.commit()
                    expired += 1
                except Exception:
                    db.rollback()
                    raise
        return {"expired": expired, "enabled": True}
