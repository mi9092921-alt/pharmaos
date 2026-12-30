"""Commercial data — append-only price versions per pack, and per branch.

The rule this module exists to keep: a branch selling price is never overwritten
silently. A price change is a new row carrying the previous price, the source, the
effective date and who (or what) approved it; the previous row is closed, never
edited. The database enforces the append-only half
(catalog_price_version_immutable) and the mirror half
(catalog_price_mirror_guard): a price-managed pack's
medication_packaging.selling_price can only hold the price of its open version, so
a stray UPDATE fails instead of quietly repricing a branch.

The catalog-wide version (branch_id IS NULL) is the one the POS reads through the
mirror. A branch version overrides it for that branch only and never touches the
mirror.
"""

import datetime as dt
import uuid
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.audit import AuditAction
from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import CatalogPriceVersion, User
from pharmaos_api.services import audit_service, catalog_provenance_service
from pharmaos_api.timeutil import pharmacy_today

PRICE_SOURCES = frozenset({"manual", "import", "provider", "public_list", "pipeline", "rollback"})
_QUANT = Decimal("0.01")
_MAX_PRICE = Decimal("100000000")


def _money(value: Decimal | None, *, field: str, required: bool = False) -> Decimal | None:
    if value is None:
        if required:
            raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message=f"{field} is required.")
        return None
    amount = Decimal(value)
    if amount < 0:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message=f"{field} cannot be negative.")
    if amount > _MAX_PRICE:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message=f"{field} is out of range.")
    if amount != amount.quantize(_QUANT, rounding=ROUND_HALF_UP):
        raise ApiError(
            ErrorCode.VALIDATION_FAILED,
            422,
            message=f"{field} must have at most two decimal places.",
        )
    return amount.quantize(_QUANT, rounding=ROUND_HALF_UP)


async def record_price(
    session: AsyncSession,
    *,
    actor: User | None,
    packaging_id: uuid.UUID,
    selling_price: Decimal,
    price_source: str = "manual",
    effective_date: dt.date | None = None,
    purchase_price: Decimal | None = None,
    public_price: Decimal | None = None,
    supplier_id: uuid.UUID | None = None,
    branch_id: uuid.UUID | None = None,
    last_verified_at: dt.datetime | None = None,
    note: str | None = None,
    approved_kind: str = "user",
    batch_id: uuid.UUID | None = None,
    value_state: str | None = None,
    source_url: str | None = None,
    commit: bool = True,
) -> CatalogPriceVersion:
    """Record one commercial version for a pack (optionally for one branch)."""
    if price_source not in PRICE_SOURCES:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Unknown price source.")
    amount = _money(selling_price, field="selling_price", required=True)
    if amount is None:  # required=True already raised; this keeps the type honest
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="selling_price is required.")
    version = CatalogPriceVersion(
        packaging_id=packaging_id,
        branch_id=branch_id,
        version_no=0,  # the trigger assigns the next number for this pack and scope
        selling_price=amount,
        purchase_price=_money(purchase_price, field="purchase_price"),
        public_price=_money(public_price, field="public_price"),
        supplier_id=supplier_id,
        price_source=price_source,
        effective_date=effective_date or pharmacy_today(),
        last_verified_at=last_verified_at,
        note=note,
        approved_by=actor.id if actor is not None else None,
        approved_kind=approved_kind,
        batch_id=batch_id,
        created_by=actor.id if actor is not None else None,
        updated_by=actor.id if actor is not None else None,
    )
    session.add(version)
    await session.flush()

    state = value_state or ("verified" if source_url else "own")
    await catalog_provenance_service.record_field(
        session,
        entity_kind="price",
        entity_id=version.id,
        field="selling_price",
        value_state=state,
        source_kind=price_source if price_source in {"manual", "import", "provider"} else "manual",
        actor=actor,
        source_url=source_url,
        match_level=None,
        batch_id=batch_id,
    )
    await audit_service.record(
        session,
        AuditAction.CATALOG_PRICE_RECORDED,
        actor=actor,
        entity_type="medication_packaging",
        entity_id=packaging_id,
        metadata={
            "price_version_id": str(version.id),
            "version_no": version.version_no,
            "previous_selling_price": (
                str(version.previous_selling_price)
                if version.previous_selling_price is not None
                else None
            ),
            "selling_price": str(version.selling_price),
            "branch_id": str(branch_id) if branch_id is not None else None,
            "price_source": price_source,
            "effective_date": version.effective_date.isoformat(),
            "approved_kind": approved_kind,
            "batch_id": str(batch_id) if batch_id is not None else None,
        },
    )
    if commit:
        await session.commit()
        await session.refresh(version)
    return version


async def current_price(
    session: AsyncSession, *, packaging_id: uuid.UUID, branch_id: uuid.UUID | None = None
) -> CatalogPriceVersion | None:
    """The open version for the branch if it has one, else the catalog version."""
    if branch_id is not None:
        row = (
            await session.execute(
                select(CatalogPriceVersion).where(
                    CatalogPriceVersion.packaging_id == packaging_id,
                    CatalogPriceVersion.branch_id == branch_id,
                    CatalogPriceVersion.superseded_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if row is not None:
            return row
    return (
        await session.execute(
            select(CatalogPriceVersion).where(
                CatalogPriceVersion.packaging_id == packaging_id,
                CatalogPriceVersion.branch_id.is_(None),
                CatalogPriceVersion.superseded_at.is_(None),
            )
        )
    ).scalar_one_or_none()


async def price_history(
    session: AsyncSession, *, packaging_id: uuid.UUID, branch_id: uuid.UUID | None = None
) -> list[CatalogPriceVersion]:
    stmt = select(CatalogPriceVersion).where(CatalogPriceVersion.packaging_id == packaging_id)
    if branch_id is None:
        stmt = stmt.where(CatalogPriceVersion.branch_id.is_(None))
    else:
        stmt = stmt.where(CatalogPriceVersion.branch_id == branch_id)
    return list(
        (await session.execute(stmt.order_by(CatalogPriceVersion.version_no.desc()).limit(200)))
        .scalars()
        .all()
    )


async def pack_is_price_managed(session: AsyncSession, packaging_id: uuid.UUID) -> bool:
    """True once a pack has at least one commercial version (the guard's rule)."""
    return bool(
        (
            await session.execute(
                text(
                    "SELECT EXISTS (SELECT 1 FROM catalog_price_versions "
                    "WHERE packaging_id = :p)"
                ).bindparams(p=packaging_id)
            )
        ).scalar_one()
    )
