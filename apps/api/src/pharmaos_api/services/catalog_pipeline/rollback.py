"""Stage 8 (the undo) — roll back a released batch.

A rollback is not a delete. It restores the state the batch found, and it is
itself an audited event:

  * a price the batch recorded is compensated by a NEW version that carries the
    previous price (the version table is append-only, so history keeps both);
  * a definition field the batch changed is set back to its old value, through the
    identity record, and the field's provenance says where the restored value came
    from;
  * a row the batch CREATED is soft-deleted (nothing is ever hard-deleted);
  * a barcode the batch created is soft-deleted.

The rollback refuses when a NEWER released batch has already touched the same
product: undoing the older one would silently revert the newer one's facts.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.audit import AuditAction
from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import (
    CatalogBatch,
    CatalogBatchFact,
    CatalogExternalCode,
    CatalogPackIdentity,
    Medication,
    MedicationBarcode,
    User,
)
from pharmaos_api.services import audit_service, catalog_identity_service, catalog_price_service
from pharmaos_api.services.catalog_pipeline import support
from pharmaos_api.services.catalog_pipeline.types import (
    ENTITY_IDENTITY,
    ENTITY_PACK,
    ENTITY_PRICE,
    FACT_APPLIED,
    FACT_ROLLED_BACK,
)

_IDENTITY_FIELDS = {
    "trade_name_en": "trade_name_en",
    "trade_name_ar": "trade_name_ar",
    "scientific_name": "scientific_name",
    "manufacturer": "manufacturer",
    "classification": "classification",
    "route": "route",
}


async def _conflicting_batches(
    session: AsyncSession, *, batch: CatalogBatch, medication_ids: set[uuid.UUID]
) -> list[str]:
    """Released batches newer than this one that touched the same products."""
    if not medication_ids:
        return []
    rows = (
        await session.execute(
            select(CatalogBatch.batch_code)
            .join(CatalogBatchFact, CatalogBatchFact.batch_id == CatalogBatch.id)
            .where(
                CatalogBatch.status.in_(("released", "rolled_back")),
                CatalogBatch.id != batch.id,
                CatalogBatch.released_at.is_not(None),
                CatalogBatch.released_at > (batch.released_at or batch.created_at),
                CatalogBatchFact.target_id.in_(medication_ids),
            )
            .distinct()
        )
    ).all()
    return [str(row[0]) for row in rows]


async def stage_rollback(
    session: AsyncSession,
    *,
    actor: User,
    batch: CatalogBatch,
    reason: str,
    commit: bool = True,
) -> dict[str, int]:
    support.require_status(batch, "released")
    if not reason.strip():
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="A rollback needs a reason.")

    facts = list(
        (
            await session.execute(
                select(CatalogBatchFact)
                .where(
                    CatalogBatchFact.batch_id == batch.id,
                    CatalogBatchFact.status == FACT_APPLIED,
                )
                .order_by(CatalogBatchFact.applied_at.desc(), CatalogBatchFact.id.desc())
            )
        )
        .scalars()
        .all()
    )
    if not facts:
        raise ApiError(
            ErrorCode.CATALOG_BATCH_STAGE,
            409,
            message="This batch has no applied facts to roll back.",
        )

    medication_ids: set[uuid.UUID] = set()
    for fact in facts:
        before = fact.before_state or {}
        raw = before.get("medication_id")
        if isinstance(raw, str):
            medication_ids.add(uuid.UUID(raw))
    conflicts = await _conflicting_batches(session, batch=batch, medication_ids=medication_ids)
    if conflicts:
        raise ApiError(
            ErrorCode.CATALOG_BATCH_ROLLBACK_CONFLICT,
            409,
            message=(
                "A newer released batch changed the same products: " + ", ".join(sorted(conflicts))
            ),
            details={"batches": sorted(conflicts)},
        )

    restored_prices = 0
    restored_fields = 0
    soft_deleted_products = 0
    soft_deleted_barcodes = 0
    by_row: dict[uuid.UUID, list[CatalogBatchFact]] = defaultdict(list)
    for fact in facts:
        by_row[fact.row_id].append(fact)

    for row_facts in by_row.values():
        await _rollback_row(session, actor=actor, batch=batch, row_facts=row_facts)
    restored_prices = sum(1 for fact in facts if (fact.before_state or {}).get("price_version_id"))
    restored_fields = sum(
        1
        for fact in facts
        if fact.entity_kind == ENTITY_IDENTITY and fact.field in _IDENTITY_FIELDS
    )
    soft_deleted_products = sum(
        1 for fact in facts if (fact.before_state or {}).get("created_medication")
    )
    soft_deleted_barcodes = sum(
        1 for fact in facts if (fact.before_state or {}).get("created_barcode")
    )

    for fact in facts:
        fact.status = FACT_ROLLED_BACK
        fact.updated_by = actor.id

    batch.rolled_back_by = actor.id
    batch.rollback_reason = reason
    await support.advance(
        session,
        batch=batch,
        actor=actor,
        to_status="rolled_back",
        detail={
            "reason": reason,
            "facts": len(facts),
            "prices_restored": restored_prices,
            "fields_restored": restored_fields,
            "products_soft_deleted": soft_deleted_products,
            "barcodes_soft_deleted": soft_deleted_barcodes,
        },
    )
    await audit_service.record(
        session,
        AuditAction.CATALOG_BATCH_ROLLED_BACK,
        actor=actor,
        entity_type="catalog_batch",
        entity_id=batch.id,
        metadata={
            "batch_code": batch.batch_code,
            "reason": reason,
            "facts": len(facts),
            "prices_restored": restored_prices,
            "fields_restored": restored_fields,
            "products_soft_deleted": soft_deleted_products,
            "barcodes_soft_deleted": soft_deleted_barcodes,
        },
    )
    if commit:
        await session.commit()
    return {
        "facts": len(facts),
        "prices_restored": restored_prices,
        "fields_restored": restored_fields,
        "products_soft_deleted": soft_deleted_products,
        "barcodes_soft_deleted": soft_deleted_barcodes,
    }


async def _rollback_row(
    session: AsyncSession,
    *,
    actor: User,
    batch: CatalogBatch,
    row_facts: list[CatalogBatchFact],
) -> None:
    by_field = {fact.field: fact for fact in row_facts}
    medication_id: uuid.UUID | None = None
    for fact in row_facts:
        raw = (fact.before_state or {}).get("medication_id")
        if isinstance(raw, str):
            medication_id = uuid.UUID(raw)
            break

    # 1) The money: a compensating version, never an edit.
    price_fact = by_field.get("selling_price")
    if price_fact is not None and price_fact.entity_kind == ENTITY_PRICE:
        previous = (price_fact.before_state or {}).get("previous_selling_price")
        if previous is not None:
            packaging_id = await _packaging_id_for_price_version(
                session, (price_fact.before_state or {}).get("price_version_id")
            )
            if packaging_id is not None:
                await catalog_price_service.record_price(
                    session,
                    actor=actor,
                    packaging_id=packaging_id,
                    selling_price=Decimal(str(previous)),
                    price_source="rollback",
                    approved_kind="pipeline",
                    batch_id=batch.id,
                    note=f"rollback of {batch.batch_code}",
                    value_state="partial",
                    commit=False,
                )

    # 2) The definition: set the old values back through the identity record.
    if medication_id is not None:
        medication = (
            await session.execute(select(Medication).where(Medication.id == medication_id))
        ).scalar_one_or_none()
        if medication is not None:
            restore: dict[str, Any] = {}
            created = any((fact.before_state or {}).get("created_medication") for fact in row_facts)
            for fact in row_facts:
                if fact.entity_kind != ENTITY_IDENTITY:
                    continue
                identity_field = _IDENTITY_FIELDS.get(fact.field)
                if identity_field is None:
                    continue
                previous_values = (fact.before_state or {}).get("previous_values") or {}
                restore[identity_field] = previous_values.get(identity_field)
            # Only a field this batch actually CHANGED has a previous value to put
            # back, and a product the batch created has nothing to restore: it is
            # soft-deleted below instead.
            restorable = {
                field: value
                for field, value in restore.items()
                if field != "trade_name_en" or value
            }
            if restorable and not created:
                await catalog_identity_service.upsert_identity(
                    session,
                    actor=actor,
                    medication=medication,
                    values=restorable,
                    source="manual",
                    commit=False,
                )
            if created:
                medication.is_deleted = True
                medication.updated_by = actor.id
                await session.flush()

    # 3) The barcode the batch created is soft-deleted.
    gtin_fact = by_field.get("gtin")
    if gtin_fact is not None and gtin_fact.entity_kind == ENTITY_PACK:
        barcode_id = (gtin_fact.before_state or {}).get("created_barcode")
        if isinstance(barcode_id, str):
            barcode = (
                await session.execute(
                    select(MedicationBarcode).where(MedicationBarcode.id == uuid.UUID(barcode_id))
                )
            ).scalar_one_or_none()
            if barcode is not None:
                barcode.is_deleted = True
                barcode.updated_by = actor.id
                await session.flush()
        pack_id = (gtin_fact.before_state or {}).get("pack_identity_id")
        if isinstance(pack_id, str):
            pack = (
                await session.execute(
                    select(CatalogPackIdentity).where(CatalogPackIdentity.id == uuid.UUID(pack_id))
                )
            ).scalar_one_or_none()
            if pack is not None:
                pack.gtin = None
                pack.primary_barcode_id = None
                pack.updated_by = actor.id
                await session.flush()

    # 4) A packaging identity the batch created is soft-deleted.
    for fact in row_facts:
        created_pack = (fact.before_state or {}).get("created_pack_identity")
        if isinstance(created_pack, str):
            pack = (
                await session.execute(
                    select(CatalogPackIdentity).where(
                        CatalogPackIdentity.id == uuid.UUID(created_pack)
                    )
                )
            ).scalar_one_or_none()
            if pack is not None:
                pack.is_deleted = True
                pack.updated_by = actor.id
                await session.flush()

    # 5) The source key stops pointing at a rolled-back product.
    if medication_id is not None:
        codes = (
            await session.execute(
                select(CatalogExternalCode).where(
                    CatalogExternalCode.batch_id == batch.id,
                    CatalogExternalCode.medication_id == medication_id,
                )
            )
        ).scalars()
        for code in codes:
            code.is_deleted = True
            code.updated_by = actor.id
        await session.flush()


async def _packaging_id_for_price_version(
    session: AsyncSession, price_version_id: Any
) -> uuid.UUID | None:
    if not isinstance(price_version_id, str):
        return None
    from pharmaos_api.models import CatalogPriceVersion

    row = (
        await session.execute(
            select(CatalogPriceVersion.packaging_id).where(
                CatalogPriceVersion.id == uuid.UUID(price_version_id)
            )
        )
    ).scalar_one_or_none()
    return row
