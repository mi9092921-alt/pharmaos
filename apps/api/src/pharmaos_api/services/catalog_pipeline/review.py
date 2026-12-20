"""Stage 5 — review: a person decides, per fact, what the value is worth.

The decision is not a yes/no. It says what the value IS:

  accept_verified  a human-backed source stands behind it (a source URL is
                   required; the database refuses the state without one)
  accept_partial   usable, but from a third-party dataset: it will be stored and
                   shown as partial, never as verified
  reject           do not import it

The batch moves to 'reviewed' only when every fact that could be released has a
decision. A fact that validation already refused is not reviewable, and a
duplicate is not either: there is nothing to decide about them.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.audit import AuditAction
from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import CatalogBatch, CatalogBatchFact, User
from pharmaos_api.services import audit_service
from pharmaos_api.services.catalog_pipeline import support
from pharmaos_api.services.catalog_pipeline.types import (
    FACT_APPROVED,
    FACT_DUPLICATE,
    FACT_INVALID,
    FACT_READY,
    FACT_REJECTED,
    ReviewDecision,
)

DECISIONS = frozenset({"accept_verified", "accept_partial", "reject"})
_STATE_BY_DECISION = {
    "accept_verified": "verified",
    "accept_partial": "partial",
}


def _has_source_url(fact: CatalogBatchFact) -> bool:
    provenance: dict[str, Any] = fact.provenance or {}
    return bool(str(provenance.get("source_url") or "").strip())


async def stage_review(
    session: AsyncSession,
    *,
    actor: User,
    batch: CatalogBatch,
    decisions: list[ReviewDecision],
    note: str | None = None,
    commit: bool = True,
) -> dict[str, int]:
    support.require_status(batch, "validated")
    facts = {
        fact.id: fact
        for fact in (
            await session.execute(
                select(CatalogBatchFact).where(CatalogBatchFact.batch_id == batch.id)
            )
        )
        .scalars()
        .all()
    }
    if not facts:
        raise ApiError(ErrorCode.CATALOG_BATCH_STAGE, 409, message="The batch has no facts.")

    for decision in decisions:
        fact = facts.get(decision.fact_id)
        if fact is None:
            raise ApiError(
                ErrorCode.NOT_FOUND, 404, message=f"Fact {decision.fact_id} is not in this batch."
            )
        if fact.status not in {FACT_READY, FACT_INVALID}:
            raise ApiError(
                ErrorCode.CATALOG_FACT_NOT_REVIEWABLE,
                409,
                message=(
                    f"Fact {fact.id} is '{fact.status}' and cannot be reviewed; "
                    "only facts that passed validation can."
                ),
            )
        if decision.decision not in DECISIONS:
            raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Unknown review decision.")
        # An invalid fact is reviewable only to reject it: it never had a value the
        # pipeline was willing to store, so there is nothing to accept. Without this
        # a batch that contains one invalid fact could never leave review, because
        # approve() refuses to release undecided or invalid facts.
        if fact.status == FACT_INVALID and decision.decision != "reject":
            raise ApiError(
                ErrorCode.CATALOG_FACT_NOT_REVIEWABLE,
                409,
                message=(
                    f"Fact {fact.id} failed validation; it can only be rejected, " "not accepted."
                ),
                details={"fact_id": str(fact.id)},
            )
        if decision.decision == "accept_verified" and not _has_source_url(fact):
            raise ApiError(
                ErrorCode.VALIDATION_FAILED,
                422,
                message=(
                    "A value can only be accepted as verified with a source URL; "
                    "accept it as partial instead."
                ),
                details={"fact_id": str(fact.id)},
            )
        if (
            fact.value_state == "conflict"
            and decision.decision != "reject"
            and not (decision.reason or "").strip()
        ):
            raise ApiError(
                ErrorCode.VALIDATION_FAILED,
                422,
                message=(
                    "This value is in conflict with the product's current data; accepting it "
                    "needs a reason, because the reason is what the next person reads."
                ),
                details={"fact_id": str(fact.id)},
            )
        if decision.decision == "reject" and not (decision.reason or "").strip():
            raise ApiError(
                ErrorCode.VALIDATION_FAILED,
                422,
                message="Rejecting a fact needs a reason.",
                details={"fact_id": str(fact.id)},
            )

        fact.decision = decision.decision
        fact.decision_reason = decision.reason
        if decision.decision == "reject":
            fact.status = FACT_REJECTED
        else:
            fact.status = FACT_APPROVED
            fact.value_state = _STATE_BY_DECISION[decision.decision]
        fact.updated_by = actor.id

    await session.flush()

    undecided = [fact for fact in facts.values() if fact.status in {FACT_READY}]
    if undecided:
        raise ApiError(
            ErrorCode.CATALOG_BATCH_STAGE,
            409,
            message=(
                f"{len(undecided)} fact(s) still have no review decision; "
                "a batch is reviewed when every fact has one."
            ),
            details={"undecided": len(undecided)},
        )

    batch.reviewed_by = actor.id
    batch.submitted_by = actor.id
    if note:
        batch.note = note
    accepted = sum(1 for fact in facts.values() if fact.status == FACT_APPROVED)
    rejected = sum(1 for fact in facts.values() if fact.status == FACT_REJECTED)
    await support.advance(
        session,
        batch=batch,
        actor=actor,
        to_status="reviewed",
        detail={"accepted": accepted, "rejected": rejected},
    )
    await audit_service.record(
        session,
        AuditAction.CATALOG_BATCH_REVIEWED,
        actor=actor,
        entity_type="catalog_batch",
        entity_id=batch.id,
        metadata={
            "batch_code": batch.batch_code,
            "accepted": accepted,
            "rejected": rejected,
            "duplicates": sum(1 for f in facts.values() if f.status == FACT_DUPLICATE),
            "invalid": sum(1 for f in facts.values() if f.status == FACT_INVALID),
        },
    )
    if commit:
        await session.commit()
    return {"accepted": accepted, "rejected": rejected}


def pending_facts(facts: list[CatalogBatchFact]) -> list[CatalogBatchFact]:
    return [fact for fact in facts if fact.status in {FACT_READY, FACT_INVALID}]


def issue_codes(fact: CatalogBatchFact) -> list[str]:
    return [str(issue.get("code")) for issue in fact.issues if isinstance(issue, dict)]


__all__ = ["ReviewDecision", "issue_codes", "pending_facts", "stage_review"]
