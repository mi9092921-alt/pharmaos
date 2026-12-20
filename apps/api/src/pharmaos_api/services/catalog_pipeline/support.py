"""Shared plumbing for the pipeline stages: batch lookup, transitions, events."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import CatalogBatch, CatalogBatchEvent, User

#: status -> the stage that moves a batch into it.
STAGE_FOR_STATUS: dict[str, str] = {
    "normalized": "normalize",
    "deduped": "dedupe",
    "validated": "validate",
    "reviewed": "review",
    "approved": "approve",
    "released": "release",
    "rolled_back": "rollback",
    "abandoned": "abandon",
}

#: status -> the timestamp column that records when it was reached.
STAMP_FOR_STATUS: dict[str, str] = {
    "normalized": "normalized_at",
    "deduped": "deduped_at",
    "validated": "validated_at",
    "reviewed": "reviewed_at",
    "approved": "approved_at",
    "released": "released_at",
    "rolled_back": "rolled_back_at",
}


def now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


async def get_batch(
    session: AsyncSession, batch_id: uuid.UUID, *, for_update: bool = False
) -> CatalogBatch:
    stmt = select(CatalogBatch).where(
        CatalogBatch.id == batch_id, CatalogBatch.is_deleted.is_(False)
    )
    if for_update:
        stmt = stmt.with_for_update()
    batch = (await session.execute(stmt)).scalar_one_or_none()
    if batch is None:
        raise ApiError(ErrorCode.NOT_FOUND, 404, message="Catalog batch not found.")
    return batch


def require_status(batch: CatalogBatch, *allowed: str) -> None:
    if batch.status not in allowed:
        raise ApiError(
            ErrorCode.CATALOG_BATCH_STAGE,
            409,
            message=(
                f"Catalog batch {batch.batch_code} is '{batch.status}'; "
                f"this action needs {' or '.join(allowed)}."
            ),
            details={"status": batch.status, "expected": list(allowed)},
        )


async def add_event(
    session: AsyncSession,
    *,
    batch: CatalogBatch,
    stage: str,
    actor: User | None,
    from_status: str | None,
    to_status: str | None,
    detail: dict[str, Any] | None = None,
) -> CatalogBatchEvent:
    event = CatalogBatchEvent(
        batch_id=batch.id,
        stage=stage,
        from_status=from_status,
        to_status=to_status,
        actor_id=actor.id if actor is not None else None,
        detail=detail or {},
        created_by=actor.id if actor is not None else None,
        updated_by=actor.id if actor is not None else None,
    )
    session.add(event)
    await session.flush()
    return event


async def advance(
    session: AsyncSession,
    *,
    batch: CatalogBatch,
    actor: User | None,
    to_status: str,
    detail: dict[str, Any] | None = None,
) -> None:
    """Move the batch forward one legal edge and log it.

    The legal edges live in the database (catalog_batch_transition_guard), so this
    helper cannot invent one; it only keeps the bookkeeping uniform.
    """
    from_status = batch.status
    stage = STAGE_FOR_STATUS[to_status]
    stamp_column = STAMP_FOR_STATUS.get(to_status)
    batch.status = to_status
    if stamp_column is not None:
        setattr(batch, stamp_column, now())
    await session.flush()
    await add_event(
        session,
        batch=batch,
        stage=stage,
        actor=actor,
        from_status=from_status,
        to_status=to_status,
        detail=detail,
    )
