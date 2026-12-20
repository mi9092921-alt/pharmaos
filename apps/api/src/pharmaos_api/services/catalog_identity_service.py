"""Product identity and packaging identity — the definition side of the catalog.

Why this module exists: a drug's definition and its money used to live on the
same rows (`medications`, `medication_packaging`), so a price update and a name
correction were the same kind of write. They are now two record families with
disjoint columns, and this module owns the definition family:

  catalog_product_identities (+ catalog_active_ingredients)  the drug definition
  catalog_pack_identities                                    the packaging identity

Every write here goes identity record FIRST and then the `medications` mirror,
because the database guard (trg_medications_identity_mirror) refuses a mirror
write that disagrees with the record. A caller cannot accidentally invert that
order: the mirror is written by :func:`_mirror_to_medication` only.

Nothing in this module touches a price, and nothing here feeds the DDI engine.
"""

import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.audit import AuditAction
from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.medication_names import medication_name_key
from pharmaos_api.models import (
    CatalogActiveIngredient,
    CatalogPackIdentity,
    CatalogProductIdentity,
    Medication,
    MedicationBarcode,
    MedicationPackaging,
    User,
)
from pharmaos_api.services import audit_service

#: identity column -> medications mirror column. The guard trigger compares the
#: same pairs, so adding a field here without the migration (or the reverse)
#: fails a test rather than drifting.
IDENTITY_MIRROR: dict[str, str] = {
    "trade_name_en": "trade_name",
    "trade_name_ar": "trade_name_ar",
    "scientific_name": "scientific_name",
    "manufacturer": "manufacturer",
    "classification": "drug_class",
    "dosage_form": "dosage_form",
    "route": "route",
    "strength_text": "strength",
}

IDENTITY_TEXT_FIELDS: tuple[str, ...] = (
    "trade_name_en",
    "trade_name_ar",
    "scientific_name",
    "manufacturer",
    "country_code",
    "classification",
    "dosage_form",
    "route",
    "strength_text",
    "eda_registration_no",
)


@dataclass(frozen=True)
class IngredientIn:
    name: str
    strength_value: Decimal | None
    strength_unit: str | None
    is_primary: bool = False


@dataclass(frozen=True)
class PackIdentityIn:
    pack_size: Decimal
    pack_unit: str
    base_unit: str
    base_unit_qty: Decimal
    gtin: str | None = None
    primary_barcode_id: uuid.UUID | None = None


def _clean(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


async def get_identity(
    session: AsyncSession, medication_id: uuid.UUID
) -> CatalogProductIdentity | None:
    return (
        await session.execute(
            select(CatalogProductIdentity).where(
                CatalogProductIdentity.medication_id == medication_id,
                CatalogProductIdentity.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()


async def get_identity_by_name_key(
    session: AsyncSession, trade_name: str
) -> CatalogProductIdentity | None:
    """Resolve a definition by the folded English trade name.

    Uses the SQL key so a lookup and the unique index cannot disagree about which
    two spellings are the same name.
    """
    from sqlalchemy import text

    row = (
        await session.execute(
            text(
                "SELECT medication_id FROM catalog_product_identities "
                "WHERE medication_name_key_sql(trade_name_en) = "
                "medication_name_key_sql(:name) AND NOT is_deleted LIMIT 1"
            ).bindparams(name=trade_name)
        )
    ).scalar_one_or_none()
    if row is None:
        return None
    return await get_identity(session, uuid.UUID(str(row)))


async def get_ingredients(
    session: AsyncSession, identity_id: uuid.UUID
) -> list[CatalogActiveIngredient]:
    return list(
        (
            await session.execute(
                select(CatalogActiveIngredient)
                .where(
                    CatalogActiveIngredient.identity_id == identity_id,
                    CatalogActiveIngredient.is_deleted.is_(False),
                )
                .order_by(CatalogActiveIngredient.position)
            )
        )
        .scalars()
        .all()
    )


async def get_pack_identities(
    session: AsyncSession, medication_id: uuid.UUID
) -> list[CatalogPackIdentity]:
    return list(
        (
            await session.execute(
                select(CatalogPackIdentity)
                .where(
                    CatalogPackIdentity.medication_id == medication_id,
                    CatalogPackIdentity.is_deleted.is_(False),
                )
                .order_by(CatalogPackIdentity.created_at)
            )
        )
        .scalars()
        .all()
    )


def _mirror_to_medication(medication: Medication, identity: CatalogProductIdentity) -> list[str]:
    """Copy the definition onto the mirror columns (the guard expects exactly this)."""
    changed: list[str] = []
    for identity_field, mirror_field in IDENTITY_MIRROR.items():
        new_value = getattr(identity, identity_field)
        if getattr(medication, mirror_field) != new_value:
            setattr(medication, mirror_field, new_value)
            changed.append(mirror_field)
    if changed:
        # The duplicate-name key follows the mirrored name; the DB trigger
        # recomputes it too, this keeps the ORM object consistent in-session.
        medication.name_key = medication_name_key(medication.trade_name)
    return changed


async def upsert_identity(
    session: AsyncSession,
    *,
    actor: User | None,
    medication: Medication,
    values: dict[str, Any],
    source: str = "manual",
    commit: bool = True,
) -> CatalogProductIdentity:
    """Create or update the definition record, then move the mirror.

    `values` may carry any of IDENTITY_TEXT_FIELDS; a key that is absent keeps the
    stored value, an explicit None clears it. An empty English trade name is
    refused: it is the one field the definition cannot be without.
    """
    identity = await get_identity(session, medication.id)
    if identity is None:
        identity = CatalogProductIdentity(
            medication_id=medication.id,
            trade_name_en=_clean(values.get("trade_name_en")) or medication.trade_name,
            identity_source=(
                source if source in {"manual", "import", "provider", "seed"} else "manual"
            ),
            created_by=actor.id if actor is not None else None,
            updated_by=actor.id if actor is not None else None,
        )
        for field in IDENTITY_TEXT_FIELDS:
            if field == "trade_name_en":
                continue
            if field in values:
                setattr(identity, field, _clean(values[field]))
        session.add(identity)
        await session.flush()
    else:
        for field in IDENTITY_TEXT_FIELDS:
            if field in values:
                cleaned = _clean(values[field])
                if field == "trade_name_en" and cleaned is None:
                    raise ApiError(
                        ErrorCode.VALIDATION_FAILED,
                        422,
                        message="trade_name_en is required for a product identity.",
                    )
                setattr(identity, field, cleaned)
        if actor is not None:
            identity.updated_by = actor.id
        await session.flush()

    changed = _mirror_to_medication(medication, identity)
    if changed:
        if actor is not None:
            medication.updated_by = actor.id
        await session.flush()
        await audit_service.record(
            session,
            AuditAction.CATALOG_IDENTITY_UPDATED,
            actor=actor,
            entity_type="medication",
            entity_id=medication.id,
            metadata={
                "identity_id": str(identity.id),
                "identity_version": identity.identity_version,
                "fields": changed,
                "source": source,
            },
        )
    if commit:
        await session.commit()
        await session.refresh(identity)
    return identity


async def set_ingredients(
    session: AsyncSession,
    *,
    actor: User | None,
    identity: CatalogProductIdentity,
    ingredients: list[IngredientIn],
    commit: bool = True,
) -> list[CatalogActiveIngredient]:
    """Replace the ingredient list, position by position.

    A removed ingredient is soft-deleted (never hard-deleted), so the history of
    "what did this definition say" survives the change.
    """
    existing = {row.position: row for row in await get_ingredients(session, identity.id)}
    seen: set[int] = set()
    for index, item in enumerate(ingredients, start=1):
        name = _clean(item.name)
        if name is None:
            raise ApiError(
                ErrorCode.VALIDATION_FAILED, 422, message="An active ingredient needs a name."
            )
        if (item.strength_value is None) != (item.strength_unit is None):
            raise ApiError(
                ErrorCode.VALIDATION_FAILED,
                422,
                message="A strength needs both a value and a unit.",
            )
        row = existing.get(index)
        if row is None:
            row = CatalogActiveIngredient(
                identity_id=identity.id,
                position=index,
                ingredient_name=name,
                strength_value=item.strength_value,
                strength_unit=_clean(item.strength_unit),
                is_primary=item.is_primary,
                created_by=actor.id if actor is not None else None,
            )
            session.add(row)
        else:
            row.ingredient_name = name
            row.strength_value = item.strength_value
            row.strength_unit = _clean(item.strength_unit)
            row.is_primary = item.is_primary
            if actor is not None:
                row.updated_by = actor.id
        seen.add(index)

    for position, row in existing.items():
        if position not in seen:
            row.is_deleted = True
            if actor is not None:
                row.updated_by = actor.id

    await session.flush()
    if commit:
        await session.commit()
    return await get_ingredients(session, identity.id)


async def set_pack_identity(
    session: AsyncSession,
    *,
    actor: User | None,
    medication: Medication,
    packaging: MedicationPackaging,
    pack: PackIdentityIn,
    source: str = "manual",
    commit: bool = True,
) -> CatalogPackIdentity:
    """Create or update the packaging identity of one packaging level."""
    if pack.pack_size <= 0 or pack.base_unit_qty <= 0:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED,
            422,
            message="Pack size and the conversion to the base unit must be positive.",
        )
    gtin = _clean(pack.gtin)
    if gtin is not None and not await gtin_is_valid(session, gtin):
        raise ApiError(
            ErrorCode.GTIN_INVALID,
            422,
            message="The GTIN fails its GS1 check digit; store it as absent instead.",
        )
    row = (
        await session.execute(
            select(CatalogPackIdentity).where(
                CatalogPackIdentity.packaging_id == packaging.id,
                CatalogPackIdentity.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    if row is None:
        row = CatalogPackIdentity(
            medication_id=medication.id,
            packaging_id=packaging.id,
            pack_size=pack.pack_size,
            pack_unit=pack.pack_unit,
            base_unit=pack.base_unit,
            base_unit_qty=pack.base_unit_qty,
            gtin=gtin,
            primary_barcode_id=pack.primary_barcode_id,
            pack_source=source,
            created_by=actor.id if actor is not None else None,
        )
        session.add(row)
    else:
        row.pack_size = pack.pack_size
        row.pack_unit = pack.pack_unit
        row.base_unit = pack.base_unit
        row.base_unit_qty = pack.base_unit_qty
        row.gtin = gtin
        row.primary_barcode_id = pack.primary_barcode_id
        if actor is not None:
            row.updated_by = actor.id
    await session.flush()
    if commit:
        await session.commit()
        await session.refresh(row)
    return row


async def gtin_is_valid(session: AsyncSession, gtin: str) -> bool:
    """Ask the database (the same function the CHECK constraint uses)."""
    from sqlalchemy import text

    return bool(
        (
            await session.execute(text("SELECT catalog_gtin_valid(:g)").bindparams(g=gtin))
        ).scalar_one()
    )


async def primary_barcode_for(
    session: AsyncSession, medication_id: uuid.UUID, barcode: str
) -> MedicationBarcode | None:
    return (
        await session.execute(
            select(MedicationBarcode).where(
                MedicationBarcode.medication_id == medication_id,
                MedicationBarcode.barcode == barcode,
                MedicationBarcode.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
