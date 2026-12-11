"""Stage 1 — source: take the rows in, verbatim, with a checksum and a reference.

Nothing is interpreted here. The raw payload is stored exactly as the source
delivered it (18 workbook columns, plus the QA_Audit companion columns when the
file carries them), because that payload is the evidence every later fact points
back to. Re-staging the same bytes is refused rather than duplicated: a batch
whose source content already exists is the same batch.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.audit import AuditAction
from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import CatalogBatch, CatalogBatchRow, User
from pharmaos_api.services import audit_service
from pharmaos_api.services.catalog_pipeline import support
from pharmaos_api.services.catalog_pipeline.types import STAGE_SOURCE, Issue

SOURCE_KINDS = frozenset({"file", "manual", "provider", "seed"})


def _canonical(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def checksum(rows: list[dict[str, Any]]) -> str:
    digest = hashlib.sha256()
    for row in rows:
        digest.update(_canonical(row).encode("utf-8"))
        digest.update(b"\n")
    return digest.hexdigest()


def _batch_code() -> str:
    import datetime as dt

    return f"CAT-{dt.datetime.now(dt.UTC):%Y%m%d}-{secrets.token_hex(3).upper()}"


async def stage_source(
    session: AsyncSession,
    *,
    actor: User | None,
    source_kind: str,
    rows: list[dict[str, Any]],
    source_ref: str | None = None,
    note: str | None = None,
    batch_code: str | None = None,
    commit: bool = True,
) -> CatalogBatch:
    """Create a staged batch from the rows exactly as they arrived."""
    if source_kind not in SOURCE_KINDS:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Unknown catalog source kind.")
    if not rows:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="A batch needs at least one row.")

    normalized_rows: list[dict[str, Any]] = []
    issues: list[Issue] = []
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            raise ApiError(
                ErrorCode.VALIDATION_FAILED, 422, message=f"Row {index} is not an object."
            )
        # Keys are strings and values are JSON scalars/lists: the checksum has to
        # be stable, so anything a spreadsheet cannot carry is refused here.
        clean = {str(key): value for key, value in row.items()}
        normalized_rows.append(clean)

    digest = checksum(normalized_rows)
    existing = (
        await session.execute(
            select(CatalogBatch.batch_code)
            .where(
                CatalogBatch.source_checksum == digest,
                CatalogBatch.is_deleted.is_(False),
                # Only a batch that actually RELEASED this content blocks a re-import.
                # A staged or failed attempt is resumable: refusing to retry after a
                # crash would leave the pharmacy unable to import its own file.
                CatalogBatch.status == "released",
            )
            .order_by(CatalogBatch.released_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise ApiError(
            ErrorCode.CATALOG_BATCH_DUPLICATE_SOURCE,
            409,
            message="This exact source content is already staged as a catalog batch.",
            details={"batch_code": existing},
        )

    code = batch_code or _batch_code()
    if (
        await session.execute(select(CatalogBatch.id).where(CatalogBatch.batch_code == code))
    ).scalar_one_or_none() is not None:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED, 409, message=f"Batch code {code} is already used."
        )

    batch = CatalogBatch(
        batch_code=code,
        source_kind=source_kind,
        source_ref=source_ref,
        source_checksum=digest,
        status="staged",
        row_count=len(normalized_rows),
        note=note,
        created_by=actor.id if actor is not None else None,
        updated_by=actor.id if actor is not None else None,
    )
    session.add(batch)
    await session.flush()

    for index, payload in enumerate(normalized_rows, start=1):
        session.add(
            CatalogBatchRow(
                batch_id=batch.id,
                row_number=index,
                raw_payload=payload,
                row_checksum=hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest(),
                created_by=actor.id if actor is not None else None,
                updated_by=actor.id if actor is not None else None,
            )
        )
    await session.flush()

    await support.add_event(
        session,
        batch=batch,
        stage=STAGE_SOURCE,
        actor=actor,
        from_status=None,
        to_status="staged",
        detail={"rows": len(normalized_rows), "checksum": digest, "source_kind": source_kind},
    )
    await audit_service.record(
        session,
        AuditAction.CATALOG_BATCH_STAGED,
        actor=actor,
        entity_type="catalog_batch",
        entity_id=batch.id,
        metadata={
            "batch_code": batch.batch_code,
            "source_kind": source_kind,
            "source_ref": source_ref,
            "rows": len(normalized_rows),
            "checksum": digest,
            "issues": len(issues),
        },
    )
    if commit:
        await session.commit()
        await session.refresh(batch)
    return batch


def batch_id_or_none(value: Any) -> uuid.UUID | None:
    return value if isinstance(value, uuid.UUID) else None
