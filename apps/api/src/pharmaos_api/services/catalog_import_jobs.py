"""Workbook import as a durable job, so it can be started from the app.

The importer (``catalog_workbook_import.import_workbook``) already has the
guarantees that matter and keeps them here unchanged — it is called as-is:

* idempotent: the same accepted rows hash to the same source checksum, and a
  second run reports "already imported" instead of writing anything;
* resumable: an attempt that died mid-pipeline left a parked batch, and the next
  run abandons that twin before importing (so quarantine rows are not counted
  twice);
* quarantine rather than silent acceptance: a row with no nameable licence
  holder never enters the active catalog, and the counts say how many.

What this module adds is only durability around it. A 33,000-row workbook takes
minutes; a browser request cannot hold that, and a till that restarts in the
middle must not leave a screen spinning forever. So:

* the uploaded bytes are written to the device first (``<data>/imports/…``), so
  a retry reads the same file — and therefore the same checksum — without
  asking the owner to find it again;
* one job row per attempt carries the status the screen shows and the counts the
  CLI would have printed;
* a job that was running when the API stopped is marked failed at boot, with a
  reason the screen can act on, instead of staying "running" forever;
* one import at a time (a partial unique index enforces it): two concurrent
  releases of overlapping products would fight over the same catalog rows.

Nothing here invents catalog data, and nothing here decides what a row means —
that stays in the importer.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import logging
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.audit import AuditAction
from pharmaos_api.catalog_workbook_import import import_workbook
from pharmaos_api.config import default_data_dir
from pharmaos_api.db import get_session_factory
from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import CatalogImportJob, User
from pharmaos_api.services import audit_service

logger = logging.getLogger(__name__)

#: Same ceiling as the pipeline's upload endpoint: a bigger file is not a
#: pharmacy catalog, it is a mistake (or not a workbook at all).
MAX_WORKBOOK_BYTES = 32 * 1024 * 1024

STATUS_QUEUED = "queued"
STATUS_RUNNING = "running"
STATUS_SUCCEEDED = "succeeded"
STATUS_ALREADY_IMPORTED = "already_imported"
STATUS_FAILED = "failed"

ACTIVE_STATUSES = (STATUS_QUEUED, STATUS_RUNNING)
DONE_STATUSES = (STATUS_SUCCEEDED, STATUS_ALREADY_IMPORTED)

#: Coarse stage labels. They are progress for a waiting human, not a log.
STAGE_SAVED = "saved"
STAGE_READING = "reading"
STAGE_IMPORTING = "importing"
STAGE_DONE = "done"

#: Background tasks are kept referenced: asyncio only holds a weak reference to
#: a task, and a garbage-collected import would stop mid-pipeline.
_running: set[asyncio.Task[None]] = set()


def imports_dir() -> Path:
    return default_data_dir() / "imports"


def _stored_path(job_id: uuid.UUID) -> Path:
    return imports_dir() / f"{job_id}.xlsx"


def checksum(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def view(job: CatalogImportJob) -> dict[str, Any]:
    """The job as the screen reads it. No file paths: the owner never sees one."""
    return {
        "id": str(job.id),
        "file_name": job.file_name,
        "status": job.status,
        "stage": job.stage,
        "counts": job.counts or {},
        "batch_code": job.batch_code,
        "error_code": job.error_code,
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "retryable": job.status == STATUS_FAILED and bool(job.stored_path),
    }


async def get(session: AsyncSession, job_id: uuid.UUID) -> CatalogImportJob | None:
    return (
        await session.execute(
            select(CatalogImportJob).where(
                CatalogImportJob.id == job_id, CatalogImportJob.is_deleted.is_(False)
            )
        )
    ).scalar_one_or_none()


async def list_recent(session: AsyncSession, *, limit: int = 20) -> list[CatalogImportJob]:
    return list(
        (
            await session.execute(
                select(CatalogImportJob)
                .where(CatalogImportJob.is_deleted.is_(False))
                .order_by(CatalogImportJob.created_at.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )


async def _active_job(session: AsyncSession) -> CatalogImportJob | None:
    return (
        await session.execute(
            select(CatalogImportJob).where(
                CatalogImportJob.status.in_(ACTIVE_STATUSES),
                CatalogImportJob.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()


async def start(
    session: AsyncSession, *, actor: User, file_name: str, raw: bytes
) -> tuple[CatalogImportJob, bool]:
    """Accept an upload. Returns (job, started_now).

    ``started_now`` is False when this exact file was already imported: the
    screen then says so plainly instead of pretending to work.
    """
    if not raw:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="The file is empty.")
    if len(raw) > MAX_WORKBOOK_BYTES:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED, 413, message="The workbook is too large to import."
        )

    digest = checksum(raw)
    already = (
        await session.execute(
            select(CatalogImportJob)
            .where(
                CatalogImportJob.file_sha256 == digest,
                CatalogImportJob.status.in_(DONE_STATUSES),
                CatalogImportJob.is_deleted.is_(False),
            )
            .order_by(CatalogImportJob.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if already is not None:
        return already, False

    if await _active_job(session) is not None:
        raise ApiError(
            ErrorCode.CATALOG_IMPORT_BUSY,
            409,
            message="Another import is still running on this device.",
        )

    job = CatalogImportJob(
        file_name=(file_name or "workbook.xlsx")[:255],
        stored_path="",
        file_sha256=digest,
        status=STATUS_QUEUED,
        stage=STAGE_SAVED,
        counts={},
    )
    job.created_by = actor.id
    job.updated_by = actor.id
    session.add(job)
    await session.flush()

    path = _stored_path(job.id)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Written before the row is committed: a job that points at a file that is
    # not there yet is a retry that cannot work.
    path.write_bytes(raw)
    job.stored_path = str(path)

    await audit_service.record(
        session,
        AuditAction.CATALOG_IMPORT_JOB_STARTED,
        actor=actor,
        entity_type="catalog_import_job",
        entity_id=job.id,
        metadata={"file_name": job.file_name, "bytes": len(raw), "sha256": digest},
    )
    await session.commit()
    await session.refresh(job)
    return job, True


async def _update(job_id: uuid.UUID, **values: Any) -> None:
    """Write job state in its own session.

    Its own session on purpose: the import commits internally (each pipeline
    stage is its own advance), so the job row cannot share its transaction.
    """
    async with get_session_factory()() as session:
        job = await session.get(CatalogImportJob, job_id)
        if job is None:
            return
        for key, value in values.items():
            setattr(job, key, value)
        await session.commit()


async def run(job_id: uuid.UUID) -> None:
    """Execute one queued job. Safe to call directly (tests do) or in a task."""
    async with get_session_factory()() as session:
        job = await session.get(CatalogImportJob, job_id)
        if job is None or job.status not in ACTIVE_STATUSES:
            return
        actor_id = job.created_by
        stored = Path(job.stored_path)
        source_name = job.file_name
        job.status = STATUS_RUNNING
        job.stage = STAGE_READING
        job.started_at = job.started_at or dt.datetime.now(dt.UTC)
        job.error_code = None
        job.error_detail = None
        await session.commit()

    if actor_id is None:
        await _fail(job_id, ErrorCode.CATALOG_IMPORT_INTERRUPTED, "the owner account is gone")
        return
    if not await asyncio.to_thread(stored.exists):
        # The device lost the stored file (a restore from before the import, a
        # manual wipe). Saying so lets the screen ask for the file again.
        await _fail(job_id, ErrorCode.CATALOG_IMPORT_RETRY_NOT_ALLOWED, "the stored file is gone")
        return

    await _update(job_id, stage=STAGE_IMPORTING)
    try:
        async with get_session_factory()() as session:
            actor = await session.get(User, actor_id)
            if actor is None:
                await _fail(
                    job_id, ErrorCode.CATALOG_IMPORT_INTERRUPTED, "the owner account is gone"
                )
                return
            counts = await import_workbook(
                session, actor=actor, path=stored, source_ref=source_name
            )
    except ApiError as error:
        logger.warning("workbook import job %s failed: %s", job_id, error.code)
        await _fail(job_id, error.code, error.message or "")
        return
    except Exception as exc:  # noqa: BLE001 - any failure is the job's outcome
        logger.exception("workbook import job %s crashed", job_id)
        await _fail(job_id, ErrorCode.CATALOG_IMPORT_FAILED, str(exc)[:500])
        return

    status = STATUS_ALREADY_IMPORTED if counts.already_imported else STATUS_SUCCEEDED
    await _update(
        job_id,
        status=status,
        stage=STAGE_DONE,
        counts=counts.as_dict(),
        batch_code=(counts.batches[0] if counts.batches else None),
        finished_at=dt.datetime.now(dt.UTC),
    )


async def _fail(job_id: uuid.UUID, code: str, detail: str) -> None:
    await _update(
        job_id,
        status=STATUS_FAILED,
        error_code=code,
        error_detail=detail[:500],
        finished_at=dt.datetime.now(dt.UTC),
    )


def schedule(job_id: uuid.UUID) -> None:
    """Run the job in the background, keeping a reference to the task."""
    task = asyncio.create_task(run(job_id))
    _running.add(task)
    task.add_done_callback(_running.discard)


async def retry(
    session: AsyncSession, *, job_id: uuid.UUID, actor: User
) -> tuple[CatalogImportJob, bool]:
    """Queue a failed job again from the file the device kept.

    Refuses when the file is gone or the job never failed: a retry has to have
    something to retry. The importer's own resume rules then apply (a parked
    twin is abandoned, a released checksum reports "already imported").
    """
    job = await get(session, job_id)
    if job is None:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 404, message="That import does not exist.")
    if job.status != STATUS_FAILED:
        raise ApiError(
            ErrorCode.CATALOG_IMPORT_RETRY_NOT_ALLOWED,
            409,
            message="This import did not fail, so there is nothing to retry.",
        )
    stored = Path(job.stored_path) if job.stored_path else None
    if stored is None or not await asyncio.to_thread(stored.exists):
        raise ApiError(
            ErrorCode.CATALOG_IMPORT_RETRY_NOT_ALLOWED,
            409,
            message="The stored workbook is gone; upload it again.",
        )
    if await _active_job(session) is not None:
        raise ApiError(
            ErrorCode.CATALOG_IMPORT_BUSY,
            409,
            message="Another import is still running on this device.",
        )
    job.status = STATUS_QUEUED
    job.stage = STAGE_SAVED
    job.error_code = None
    job.error_detail = None
    job.started_at = None
    job.finished_at = None
    job.updated_by = actor.id
    await audit_service.record(
        session,
        AuditAction.CATALOG_IMPORT_JOB_STARTED,
        actor=actor,
        entity_type="catalog_import_job",
        entity_id=job.id,
        metadata={"file_name": job.file_name, "retry": True},
    )
    await session.commit()
    await session.refresh(job)
    return job, True


async def mark_interrupted(session: AsyncSession) -> int:
    """Close jobs a stopped API left mid-flight (called once at boot).

    A 'running' job whose process is gone is not running. Leaving the row there
    would show a spinner forever and block every later import through the
    one-at-a-time rule, so the boot path fails it with a reason the owner can
    act on ("start it again").
    """
    rows = (
        await session.execute(
            select(CatalogImportJob).where(CatalogImportJob.status.in_(ACTIVE_STATUSES))
        )
    ).scalars()
    count = 0
    for job in rows:
        job.status = STATUS_FAILED
        job.error_code = ErrorCode.CATALOG_IMPORT_INTERRUPTED
        job.error_detail = "the app stopped before the import finished"
        job.finished_at = dt.datetime.now(dt.UTC)
        count += 1
    if count:
        await session.commit()
    return count
