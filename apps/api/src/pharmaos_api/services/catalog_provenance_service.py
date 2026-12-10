"""Per-field provenance for catalog records.

One CURRENT row per (record, field). A new value closes the previous row instead
of overwriting it, so "where did this come from, and how much is it worth" is a
question the database answers rather than a comment in a review.

The states are the workbook's own vocabulary, plus one:

  verified     a human-backed source stands behind it (requires a source URL)
  own          the pharmacy's own decision (its selling price, its own entry)
  partial      a third-party dataset value, not confirmed
  conflict     two sources disagree; needs a human decision
  placeholder  the source carried a placeholder and the value is ABSENT

A partial value cannot be promoted to verified by writing a row here: the CHECK
constraint requires a source URL for verified, and the only writer is the release
stage, which copies the state from the reviewed fact.
"""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.models import CatalogFieldProvenance, User

ENTITY_KINDS = frozenset({"product_identity", "active_ingredient", "pack_identity", "price"})
VALUE_STATES = frozenset({"verified", "own", "partial", "conflict", "placeholder"})


async def record_field(
    session: AsyncSession,
    *,
    entity_kind: str,
    entity_id: uuid.UUID,
    field: str,
    value_state: str,
    source_kind: str,
    actor: User | None = None,
    source_ref: str | None = None,
    source_url: str | None = None,
    match_level: str | None = None,
    batch_id: uuid.UUID | None = None,
    fact_id: uuid.UUID | None = None,
) -> CatalogFieldProvenance:
    """Record where the current value of one field came from."""
    if entity_kind not in ENTITY_KINDS:
        raise ValueError(f"unknown provenance entity kind: {entity_kind!r}")
    if value_state not in VALUE_STATES:
        raise ValueError(f"unknown provenance value state: {value_state!r}")
    row = CatalogFieldProvenance(
        entity_kind=entity_kind,
        entity_id=entity_id,
        field=field,
        value_state=value_state,
        source_kind=source_kind,
        source_ref=source_ref,
        source_url=source_url,
        match_level=match_level,
        batch_id=batch_id,
        fact_id=fact_id,
        approved_by=actor.id if actor is not None else None,
        created_by=actor.id if actor is not None else None,
        updated_by=actor.id if actor is not None else None,
    )
    session.add(row)
    await session.flush()
    return row


async def current_state(
    session: AsyncSession, *, entity_kind: str, entity_id: uuid.UUID, field: str
) -> str | None:
    return (
        await session.execute(
            select(CatalogFieldProvenance.value_state).where(
                CatalogFieldProvenance.entity_kind == entity_kind,
                CatalogFieldProvenance.entity_id == entity_id,
                CatalogFieldProvenance.field == field,
                CatalogFieldProvenance.superseded_at.is_(None),
                CatalogFieldProvenance.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
