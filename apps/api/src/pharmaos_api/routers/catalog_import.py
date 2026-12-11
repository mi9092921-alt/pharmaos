"""Catalog workbook import from the app (not the command line).

The importer and its guarantees live in ``catalog_workbook_import``; the durable
job lives in ``services.catalog_import_jobs``. This router is the surface the
first-run screen and the catalog screen talk to, and it exists because the CLI
was the only way in:

    pharmaos-api catalog-workbook --file <path>

A pharmacy owner does not run that. They pick their workbook in the app, watch
it import, and read a report in Arabic: how many rows were accepted, how many
went to quarantine and why, how many were duplicates, and — when the same file
is picked again — that it was already imported rather than importing it twice.

Upload, then poll. The import takes minutes on a real workbook, so the POST
answers as soon as the file is safely stored (202) and the screen polls the job.
"""

import uuid
from typing import Any

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.db import get_session
from pharmaos_api.deps import get_current_user, require_permission
from pharmaos_api.errors import ApiError, ErrorCode, success_envelope
from pharmaos_api.models import User
from pharmaos_api.security.csrf import enforce_csrf
from pharmaos_api.services import catalog_import_jobs
from pharmaos_api.uploads import read_capped

router = APIRouter(prefix="/api/v1/catalog/workbook-imports", tags=["catalog-import"])

#: Reading the import history is reading the catalog (the same permission the
#: catalog screen needs); starting one is a catalog import, exactly like the CLI
#: command was.
_view = Depends(require_permission("inventory.view"))
_import = Depends(require_permission("catalog.import"))


@router.post("", status_code=202)
async def start_import(
    request: Request,
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
    _: None = _import,
) -> dict[str, Any]:
    """Accept a workbook and start importing it in the background."""
    enforce_csrf(request)
    raw = await read_capped(request, file, catalog_import_jobs.MAX_WORKBOOK_BYTES)
    job, started = await catalog_import_jobs.start(
        session, actor=user, file_name=file.filename or "workbook.xlsx", raw=raw
    )
    if started:
        catalog_import_jobs.schedule(job.id)
    return success_envelope(
        {
            **catalog_import_jobs.view(job),
            # False means this exact file was already imported: the screen says
            # so instead of showing a progress bar that will never move.
            "started": started,
        }
    )


@router.get("", dependencies=[_view])
async def list_imports(
    session: AsyncSession = Depends(get_session),
    limit: int = Query(default=20, ge=1, le=100),
) -> dict[str, Any]:
    jobs = await catalog_import_jobs.list_recent(session, limit=limit)
    return success_envelope([catalog_import_jobs.view(job) for job in jobs])


@router.get("/{job_id}", dependencies=[_view])
async def get_import(job_id: str, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    job = await catalog_import_jobs.get(session, _job_uuid(job_id))
    if job is None:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 404, message="That import does not exist.")
    return success_envelope(catalog_import_jobs.view(job))


@router.post("/{job_id}/retry", status_code=202)
async def retry_import(
    job_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
    _: None = _import,
) -> dict[str, Any]:
    """Retry a failed import from the file the device kept.

    The importer's resume rules apply unchanged: a parked twin batch is
    abandoned and a released checksum reports "already imported".
    """
    enforce_csrf(request)
    job, started = await catalog_import_jobs.retry(session, job_id=_job_uuid(job_id), actor=user)
    if started:
        catalog_import_jobs.schedule(job.id)
    return success_envelope({**catalog_import_jobs.view(job), "started": started})


def _job_uuid(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED, 404, message="That import does not exist."
        ) from exc
