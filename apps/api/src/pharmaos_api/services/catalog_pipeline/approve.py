"""Stage 6 — approve: the second signature, and the last gate before the catalog.

Approval is its own permission (`catalog.approve`) and its own row
(`approved_by`), because staging a batch and letting it into the live catalog are
different acts. When the same person does both — the normal case in a one-owner
pharmacy — the batch records it as a self-approval in the event detail instead of
pretending four eyes saw it.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.audit import AuditAction
from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import CatalogBatch, CatalogBatchFact, User
from pharmaos_api.services import audit_service
from pharmaos_api.services.catalog_pipeline import support
from pharmaos_api.services.catalog_pipeline.types import FACT_APPROVED, FACT_INVALID, FACT_READY


async def stage_approve(
    session: AsyncSession,
    *,
    actor: User,
    batch: CatalogBatch,
    note: str | None = None,
    commit: bool = True,
) -> dict[str, object]:
    support.require_status(batch, "reviewed")
    facts = list(
        (
            await session.execute(
                select(CatalogBatchFact).where(CatalogBatchFact.batch_id == batch.id)
            )
        )
        .scalars()
        .all()
    )
    releasable = [fact for fact in facts if fact.status == FACT_APPROVED]
    if not releasable:
        raise ApiError(
            ErrorCode.CATALOG_BATCH_STAGE,
            409,
            message="Nothing in this batch was accepted, so there is nothing to approve.",
        )
    stuck = [fact for fact in facts if fact.status in {FACT_READY, FACT_INVALID}]
    if stuck:
        raise ApiError(
            ErrorCode.CATALOG_BATCH_STAGE,
            409,
            message="The batch still holds undecided or invalid facts.",
            details={"count": len(stuck)},
        )

    self_approved = batch.submitted_by is not None and batch.submitted_by == actor.id
    batch.approved_by = actor.id
    if note:
        batch.note = note
    await support.advance(
        session,
        batch=batch,
        actor=actor,
        to_status="approved",
        detail={
            "facts": len(releasable),
            "self_approved": self_approved,
            "reviewed_by": str(batch.reviewed_by) if batch.reviewed_by else None,
        },
    )
    await audit_service.record(
        session,
        AuditAction.CATALOG_BATCH_APPROVED,
        actor=actor,
        entity_type="catalog_batch",
        entity_id=batch.id,
        metadata={
            "batch_code": batch.batch_code,
            "facts": len(releasable),
            "self_approved": self_approved,
        },
    )
    if commit:
        await session.commit()
    return {"facts": len(releasable), "self_approved": self_approved}
