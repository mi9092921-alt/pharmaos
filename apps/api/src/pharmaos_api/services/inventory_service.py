"""Inventory (P1-M7): receiving by batch, adjustments, and the derived cache.

CLAUDE.md rules enforced here:
- Batches are the ONLY quantity truth; every change writes a stock_movement
  (never a bare UPDATE of quantity).
- branch_inventory.cached_quantity is DERIVED and updated in the SAME
  transaction as the movement; a rebuild command + drift check verify
  Invariant: cached_quantity == SUM(active batches' quantity).
- Receiving prefills from a 2D GS1 scan (GTIN/expiry/batch) — pack_serials
  persistence is Phase 2.
- Adjustments REQUIRE a reason and audit stock.adjusted; quarantining a batch
  audits batch.quarantined.
"""

import csv
import datetime as dt
import io
import re
import uuid
from collections.abc import Collection
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, cast

from sqlalchemy import bindparam, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.audit import AuditAction
from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import (
    Branch,
    Medication,
    MedicationBatch,
    MedicationPackaging,
    MedicationPriceHistory,
    StockMovement,
    User,
)
from pharmaos_api.services import (
    audit_service,
    catalog_search,
    catalog_service,
    pack_serial_service,
)
from pharmaos_api.services.csv_safe import csv_safe
from pharmaos_api.services.reporting_service import CSV_MAX_ROWS, MAX_REPORT_RANGE_DAYS
from pharmaos_api.timeutil import pharmacy_today

# Unit (smallest-unit) purchase price keeps 4 decimals (column NUMERIC(14,4)): a 25.00
# box of 14 strips costs 1.7857 per strip, not 1.79.
PURCHASE_PRICE_QUANT = Decimal("0.0001")
_QTY = Decimal("0.001")


def _require_stored_precision(value: Decimal, quant: Decimal, label: str) -> None:
    """Refuse a quantity/cost the column cannot hold exactly.

    Every ledger column here is fixed-point (quantities NUMERIC(12,3), unit costs
    NUMERIC(14,4)). A value with more decimals is silently rounded by the database
    while any Python arithmetic and any money computed from it use the raw value,
    so an operator who types 0.0004 gets a successful response for an operation
    that stored 0.000. Reject it at the boundary instead of rounding it away.
    """
    if value != value.quantize(quant, rounding=ROUND_HALF_UP):
        # Decimal.exponent is an int for every finite value; the type also allows
        # the special-form strings, which a quantize() argument never is.
        exp = quant.as_tuple().exponent
        places = -exp if isinstance(exp, int) else 0
        raise ApiError(
            ErrorCode.VALIDATION_FAILED,
            422,
            message=f"{label} supports at most {places} decimal places.",
        )


_BATCH_STATUSES = {"active", "quarantined", "expired", "recalled", "depleted"}
# Statuses whose stock is held OUT of sale but still on the shelf (capital locked
# up) — the batch report sums their value separately from sellable (active) stock.
_LOCKED_STATUSES = ("quarantined", "expired", "recalled")
_REPORT_STATUSES = ("active", "quarantined", "expired", "recalled", "depleted")
MAX_PAGE_SIZE = 100
# Shelf-code contract (M0/M2 — mirrors normalize_shelf_code() in migration
# 20260711003100 and packages/shared/src/shelf_location_vectors.json):
# normalize FIRST (accept a-3/A 3/b٧-digits), then validate ^[A-Z]{1,2}[1-9][0-9]?$.
# Two letters are allowed because real pharmacies shelve by aisle+rack (AA1, AB12);
# one letter + 1..99 stays valid, so every existing code is unchanged.
# ASCII-only translate (no locale UPPER); NBSP via escape, never a pasted byte.
_SHELF_PATTERN = re.compile(r"^[A-Z]{1,2}[1-9][0-9]?$")
_SHELF_TABLE = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz٠١٢٣٤٥٦٧٨٩",
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789",
)
_SHELF_STRIP = (" ", "\t", "\r", "\n", "\u00a0", "-", "_")

#: Sentinel for PATCH fields absent from the payload (no change) — distinct
#: from an explicit null/"" which means CLEAR per the ratified contract.
_UNSET: Any = object()


def normalize_shelf_location(raw: str | None) -> str | None:
    """Normalize-first shelf validation. None/blank -> None (clear, not an
    error); anything else is stripped, ASCII-mapped and pattern-checked.
    Raises ApiError(VALIDATION_FAILED, 422) on invalid codes."""
    if raw is None:
        return None
    s = raw.strip().translate(_SHELF_TABLE)
    for ch in _SHELF_STRIP:
        s = s.replace(ch, "")
    if not s:
        return None
    if not _SHELF_PATTERN.match(s):
        raise ApiError(
            ErrorCode.VALIDATION_FAILED, 422, message="Invalid shelf_location (e.g. B7 or AA1)."
        )
    return s


# Low-stock threshold: reorder point if set, else the minimum level (0 = untracked).
# THE single definition of "low stock" — the alerts engine (alerts_service) imports
# this exact fragment so the stock list, the reports and the alerts can never
# disagree about which items are low (F3).
LOW_STOCK_THRESHOLD_SQL = "COALESCE(NULLIF(bi.reorder_point, 0), NULLIF(bi.min_stock_level, 0), 0)"
_LOW_THRESHOLD = LOW_STOCK_THRESHOLD_SQL  # internal shorthand (list/report queries)
# Expiry-alert horizons (CLAUDE.md ALERT_RULES): a batch expiring within 30 days
# is CRITICAL, within 90 days is a WARNING. 60 is the middle reporting window the
# dashboard shows between the two (30 / 60 / 90).
EXPIRY_CRITICAL_DAYS = 30
EXPIRY_MID_DAYS = 60
EXPIRY_WARNING_DAYS = 90


async def apply_cache_delta(
    session: AsyncSession, branch_id: uuid.UUID, medication_id: uuid.UUID, delta: Decimal
) -> None:
    """Upsert the derived cache row inside the CALLER's transaction (no commit)."""
    await session.execute(text("""
            INSERT INTO branch_inventory (branch_id, medication_id, cached_quantity)
            VALUES (:b, :m, :d)
            ON CONFLICT (branch_id, medication_id)
            DO UPDATE SET cached_quantity = branch_inventory.cached_quantity + :d
            """).bindparams(b=branch_id, m=medication_id, d=delta))


async def receive_batch(
    session: AsyncSession,
    *,
    actor: User,
    branch_id: uuid.UUID,
    medication_id: uuid.UUID,
    batch_number: str,
    expiry_date: dt.date,
    quantity: Decimal,
    purchase_price: Decimal,
    supplier_id: uuid.UUID | None = None,
    reference_type: str = "manual",
    reference_id: uuid.UUID | None = None,
    gtin: str | None = None,
    serials: list[str] | None = None,
    shelf_location: str | None = None,
) -> MedicationBatch:
    """Core receiving primitive: batch row + purchase_in movement + cache delta
    in the CALLER's transaction (NO commit — the caller commits).

    reference_type/reference_id link the movement to its source (e.g. a
    purchase_order), so goods-receipt against a PO is auditable through the same
    stock_movements ledger. Reused by receive_stock (standalone) and by the
    purchase-order receive flow (many lines, one commit).

    Shelf contract (M2): an absent/blank shelf is a no-op and NEVER clears an
    existing slot; a provided code is normalized first, then written ONLY when
    the current slot is NULL (first receipt wins — later moves go through
    PATCH /inventory/settings), audited as settings-changed in the same tx."""
    if quantity <= 0:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Quantity must be positive.")
    _require_stored_precision(quantity, _QTY, "Quantity")
    if purchase_price < 0:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Negative price.")
    _require_stored_precision(purchase_price, PURCHASE_PRICE_QUANT, "Purchase price")
    if expiry_date <= pharmacy_today():
        raise ApiError(ErrorCode.BATCH_EXPIRED, 422, message="Cannot receive expired stock.")

    # M11 hardening: validate references EXPLICITLY — an unknown id must be a
    # clean 422/404 for the UI, never a 500 from the FK violation.
    branch = await session.get(Branch, branch_id)
    if branch is None or branch.is_deleted or not branch.is_active:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Unknown branch.")
    medication = (
        await session.execute(
            select(Medication).where(
                Medication.id == medication_id, Medication.is_deleted.is_(False)
            )
        )
    ).scalar_one_or_none()
    if medication is None:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 404, message="Medication not found.")
    if supplier_id is not None:
        supplier_exists = (
            await session.execute(
                text("SELECT 1 FROM suppliers WHERE id = :s AND NOT is_deleted").bindparams(
                    s=supplier_id
                )
            )
        ).scalar_one_or_none()
        if supplier_exists is None:
            raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Unknown supplier.")

    batch = MedicationBatch(
        branch_id=branch_id,
        medication_id=medication_id,
        batch_number=batch_number,
        expiry_date=expiry_date,
        quantity=quantity,
        purchase_price=purchase_price,
        supplier_id=supplier_id,
        created_by=actor.id,
    )
    session.add(batch)
    await session.flush()
    session.add(
        StockMovement(
            branch_id=branch_id,
            batch_id=batch.id,
            movement_type="purchase_in",
            quantity_delta=quantity,
            reference_type=reference_type,
            reference_id=reference_id,
            created_by=actor.id,
        )
    )
    await apply_cache_delta(session, branch_id, medication_id, quantity)
    # Shortages hook (النواقص): if the cached total now passes the shared
    # threshold, open shortage rows close as received (re-armed) and waiting
    # customers get an in-app notification. Lazy import — shortage_service
    # imports this module. Same transaction; the caller commits.
    from pharmaos_api.services import shortage_service

    await shortage_service.close_on_receive(
        session,
        branch_id=branch_id,
        medication_id=medication_id,
        new_total=(
            await session.execute(
                text(
                    "SELECT cached_quantity FROM branch_inventory "
                    "WHERE branch_id = :b AND medication_id = :m"
                ),
                {"b": branch_id, "m": medication_id},
            )
        ).scalar_one(),
    )
    if shelf_location is not None:
        code = normalize_shelf_location(shelf_location)
        if code is not None:
            res = await session.execute(
                text(
                    "UPDATE branch_inventory SET shelf_location = :s, "
                    "updated_by = :actor "
                    "WHERE branch_id = :b AND medication_id = :m "
                    "AND NOT is_deleted AND shelf_location IS NULL"
                ).bindparams(s=code, actor=actor.id, b=branch_id, m=medication_id)
            )
            updated = getattr(res, "rowcount", 0) or 0
            if updated:
                await audit_service.record(
                    session,
                    AuditAction.SETTINGS_CHANGED,
                    actor=actor,
                    branch_id=branch_id,
                    entity_type="medication",
                    entity_id=medication_id,
                    metadata={
                        "scope": "stock_settings",
                        "shelf_location_old": None,
                        "shelf_location": code,
                        "source": reference_type,
                    },
                )
    # P2-M3: capture scanned 2D pack serials for this batch (EDA track & trace).
    if serials:
        await pack_serial_service.capture_received(
            session, actor=actor, batch=batch, gtin=gtin or medication.gtin, serials=serials
        )
    return batch


async def _resolve_packaging(
    session: AsyncSession,
    medication_id: uuid.UUID,
    packaging_id: uuid.UUID,
) -> tuple[MedicationPackaging, Decimal]:
    """Validate that packaging_id belongs to medication_id and return (pkg, factor)."""
    pkg = (
        await session.execute(
            select(MedicationPackaging).where(
                MedicationPackaging.id == packaging_id,
                MedicationPackaging.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    if pkg is None or pkg.medication_id != medication_id:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED, 422, message="Packaging does not match medication."
        )
    factor = await catalog_service.smallest_unit_factor(session, medication_id, pkg.level)
    return pkg, factor


async def _update_packaging_selling_price(
    session: AsyncSession,
    *,
    actor: User,
    medication_id: uuid.UUID,
    pkg: MedicationPackaging,
    selling_price: Decimal,
) -> None:
    """Update ONE explicit packaging level's selling_price and record
    MedicationPriceHistory. The level is always chosen by the caller — there is no
    "default level" guessing, so the price can never land on a different unit than
    the one the operator was looking at."""
    if pkg.selling_price != selling_price:
        session.add(
            MedicationPriceHistory(
                medication_id=medication_id,
                packaging_id=pkg.id,
                old_price=pkg.selling_price,
                new_price=selling_price,
                price_source="manual",
                created_by=actor.id,
            )
        )
        pkg.selling_price = selling_price
        pkg.price_source = "manual"
        pkg.price_updated_at = func.now()
        pkg.updated_by = actor.id


async def receive_stock(
    session: AsyncSession,
    *,
    actor: User,
    branch_id: uuid.UUID,
    medication_id: uuid.UUID,
    batch_number: str,
    expiry_date: dt.date,
    quantity: Decimal,
    purchase_price: Decimal,
    selling_price: Decimal | None = None,
    supplier_id: uuid.UUID | None = None,
    reference_type: str = "manual",
    reference_id: uuid.UUID | None = None,
    gtin: str | None = None,
    serials: list[str] | None = None,
    shelf_location: str | None = None,
    packaging_id: uuid.UUID | None = None,
) -> MedicationBatch:
    """Receive one batch as a standalone atomic operation (commits).

    Without packaging_id, quantity/purchase_price are taken as the SMALLEST
    unit (back-compat + the GS1 per-pack path). With packaging_id, they are at
    that packaging level (e.g. boxes at 120/box) and are converted to the
    smallest unit for the batch ledger — same rule as PO receiving.

    When selling_price is provided (packaging_id is then required), that packaging
    level's selling_price is updated in the same transaction with a
    MedicationPriceHistory row."""
    if selling_price is not None and packaging_id is None:
        # The price belongs to ONE sale unit; guessing the "default" level would let a
        # direct API call reprice a box while the cost was entered per tablet.
        raise ApiError(
            ErrorCode.VALIDATION_FAILED,
            422,
            message="selling_price requires packaging_id (the unit the price applies to).",
        )
    pkg: MedicationPackaging | None = None
    if packaging_id is not None:
        pkg, factor = await _resolve_packaging(session, medication_id, packaging_id)
        # Validate what the operator typed BEFORE the pack conversion rounds it: a
        # 1.0004 box would otherwise become 1.000 smallest units with no complaint.
        _require_stored_precision(quantity, _QTY, "Quantity")
        _require_stored_precision(purchase_price, PURCHASE_PRICE_QUANT, "Purchase price")
        quantity = (quantity * factor).quantize(_QTY, rounding=ROUND_HALF_UP)
        purchase_price = (purchase_price / factor).quantize(
            PURCHASE_PRICE_QUANT, rounding=ROUND_HALF_UP
        )
    batch = await receive_batch(
        session,
        actor=actor,
        branch_id=branch_id,
        medication_id=medication_id,
        batch_number=batch_number,
        expiry_date=expiry_date,
        quantity=quantity,
        purchase_price=purchase_price,
        supplier_id=supplier_id,
        reference_type=reference_type,
        reference_id=reference_id,
        gtin=gtin,
        serials=serials,
        shelf_location=shelf_location,
    )
    # pkg is set whenever selling_price is (guarded at the top of this function).
    if selling_price is not None and pkg is not None:
        if selling_price < 0:
            raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Negative price.")
        await _update_packaging_selling_price(
            session,
            actor=actor,
            medication_id=medication_id,
            pkg=pkg,
            selling_price=selling_price,
        )
    await session.commit()
    await session.refresh(batch)
    return batch


async def update_batch_purchase_price(
    session: AsyncSession,
    *,
    actor: User,
    batch: MedicationBatch,
    purchase_price: Decimal,
    packaging_id: uuid.UUID | None = None,
    reason: str,
) -> MedicationBatch:
    """Correct a batch's unit purchase_price (audited as settings.changed).

    FORWARD-LOOKING ONLY: invoice lines already written keep the unit cost frozen
    in invoice_items.unit_cost, so this never changes reported profit for goods
    already sold — it affects stock valuation and sales made AFTER the correction.
    A non-blank reason is mandatory (it is a financial change, like an adjustment).
    """
    reason = reason.strip()
    if not reason:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="A reason is required.")
    if purchase_price < 0:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Negative price.")
    if packaging_id is not None:
        _, factor = await _resolve_packaging(session, batch.medication_id, packaging_id)
        _require_stored_precision(purchase_price, PURCHASE_PRICE_QUANT, "Purchase price")
        purchase_price = (purchase_price / factor).quantize(
            PURCHASE_PRICE_QUANT, rounding=ROUND_HALF_UP
        )
    _require_stored_precision(purchase_price, PURCHASE_PRICE_QUANT, "Purchase price")
    if purchase_price == batch.purchase_price:
        return batch
    old_price = batch.purchase_price
    batch.purchase_price = purchase_price
    batch.updated_by = actor.id
    await audit_service.record(
        session,
        AuditAction.SETTINGS_CHANGED,
        actor=actor,
        branch_id=batch.branch_id,
        entity_type="batch",
        entity_id=batch.id,
        metadata={
            "scope": "batch_purchase_price",
            "old_purchase_price": str(old_price),
            "new_purchase_price": str(purchase_price),
            "reason": reason,
        },
    )
    await session.commit()
    await session.refresh(batch)
    return batch


async def _apply_batch_adjustment(
    session: AsyncSession,
    *,
    actor: User,
    batch: MedicationBatch,
    quantity_delta: Decimal,
    reason: str,
    reference_type: str = "manual",
    reference_id: uuid.UUID | None = None,
) -> StockMovement:
    """Core adjustment WITHOUT committing: batch quantity + status transition,
    one 'adjustment' stock_movement, cache delta, audit — all in the CALLER's
    transaction. Returns the movement (flushed so its id is readable) so a
    composing feature (stocktake approval) can link the line to its ledger
    row. adjust_batch is the committing standalone wrapper.

    State rules (F1): active→depleted when quantity reaches 0; a depleted
    batch that regains positive quantity with a valid expiry returns to
    active. Cache rule: (new_qty if active else 0) − (old_qty if was active).
    """
    old_quantity = batch.quantity
    was_active = batch.status == "active"
    _require_stored_precision(quantity_delta, _QTY, "Quantity change")
    new_quantity = old_quantity + quantity_delta
    if batch.status == "active" and new_quantity == 0:
        batch.status = "depleted"
    elif batch.status == "depleted" and new_quantity > 0 and batch.expiry_date >= pharmacy_today():
        batch.status = "active"
    batch.quantity = new_quantity
    batch.updated_by = actor.id
    cache_delta = (new_quantity if batch.status == "active" else Decimal(0)) - (
        old_quantity if was_active else Decimal(0)
    )
    if cache_delta != 0:
        await apply_cache_delta(session, batch.branch_id, batch.medication_id, cache_delta)
    movement = StockMovement(
        branch_id=batch.branch_id,
        batch_id=batch.id,
        movement_type="adjustment",
        quantity_delta=quantity_delta,
        reference_type=reference_type,
        reference_id=reference_id,
        reason=reason.strip(),
        created_by=actor.id,
    )
    session.add(movement)
    await session.flush()  # movement.id is read by composing callers
    await audit_service.record(
        session,
        AuditAction.STOCK_ADJUSTED,
        actor=actor,
        branch_id=batch.branch_id,
        entity_type="batch",
        entity_id=batch.id,
        metadata={
            "delta": str(quantity_delta),
            "reason": reason.strip(),
            "reference_type": reference_type,
        },
    )
    return movement


async def adjust_batch(
    session: AsyncSession,
    *,
    actor: User,
    batch: MedicationBatch,
    quantity_delta: Decimal,
    reason: str,
) -> MedicationBatch:
    """Manual adjustment (count correction/damage): movement + cache + audit — one tx."""
    if not reason.strip():
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Reason is required.")
    if quantity_delta == 0:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Zero adjustment.")
    if batch.quantity + quantity_delta < 0:
        raise ApiError(ErrorCode.STOCK_INSUFFICIENT, 409)

    await _apply_batch_adjustment(
        session, actor=actor, batch=batch, quantity_delta=quantity_delta, reason=reason
    )
    await session.commit()
    await session.refresh(batch)
    return batch


async def set_batch_status(
    session: AsyncSession, *, actor: User, batch: MedicationBatch, status: str, reason: str
) -> MedicationBatch:
    """Change batch status. Quarantine removes the batch's quantity from the
    derived cache (a quarantined batch is not sellable stock) and audits."""
    if status not in _BATCH_STATUSES:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Unknown status.")
    if status == batch.status:
        return batch

    was_countable = batch.status == "active"
    now_countable = status == "active"
    if was_countable and not now_countable:
        await apply_cache_delta(session, batch.branch_id, batch.medication_id, -batch.quantity)
        session.add(
            StockMovement(
                branch_id=batch.branch_id,
                batch_id=batch.id,
                movement_type="quarantine",
                quantity_delta=Decimal(0),  # physical qty unchanged; sellable stock changed
                reference_type="manual",
                reason=reason.strip() or status,
                created_by=actor.id,
            )
        )
    elif now_countable and not was_countable:
        await apply_cache_delta(session, batch.branch_id, batch.medication_id, batch.quantity)

    batch.status = status
    batch.updated_by = actor.id
    if status == "quarantined":
        await audit_service.record(
            session,
            AuditAction.BATCH_QUARANTINED,
            actor=actor,
            branch_id=batch.branch_id,
            entity_type="batch",
            entity_id=batch.id,
            metadata={"reason": reason.strip() or "manual"},
        )
    await session.commit()
    await session.refresh(batch)
    return batch


async def update_stock_settings(
    session: AsyncSession,
    *,
    actor: User,
    branch_id: uuid.UUID,
    medication_id: uuid.UUID,
    reorder_point: Decimal | None = None,
    min_stock_level: Decimal | None = None,
    max_stock_level: Decimal | None = None,
    shelf_location: str | None | Any = _UNSET,
) -> dict[str, object]:
    """Set per-medication stock thresholds + shelf slot on the derived cache row.

    This touches NO quantity (batches stay the sole truth — CLAUDE.md rule 15),
    so no stock_movement is written; the change is audited as settings-changed
    WITH old/new values in the same transaction.
    Missing cache row is created with quantity 0 (medication known but never
    received). At least one field must be provided.

    Shelf contract (M2): the router passes _UNSET when the key is absent from
    the payload (no change); an explicit null/"" clears to NULL after
    normalization; anything else is normalized FIRST (a-3 -> A3) then
    pattern-checked (E-VAL-001 on failure). Numeric nulls keep legacy
    no-op semantics (documented; only shelf has clear semantics)."""
    for label, value in (
        ("reorder_point", reorder_point),
        ("min_stock_level", min_stock_level),
        ("max_stock_level", max_stock_level),
    ):
        if value is not None and value < 0:
            raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message=f"{label} must be >= 0.")
    shelf_provided = shelf_location is not _UNSET
    shelf = normalize_shelf_location(cast("str | None", shelf_location)) if shelf_provided else None
    if (
        reorder_point is None
        and min_stock_level is None
        and max_stock_level is None
        and not shelf_provided
    ):
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Nothing to update.")
    medication = (
        await session.execute(
            select(Medication).where(
                Medication.id == medication_id, Medication.is_deleted.is_(False)
            )
        )
    ).scalar_one_or_none()
    if medication is None:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 404, message="Medication not found.")
    branch = await session.get(Branch, branch_id)
    if branch is None or branch.is_deleted or not branch.is_active:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Unknown branch.")
    old_shelf = (
        await session.execute(
            text(
                "SELECT shelf_location FROM branch_inventory "
                "WHERE branch_id = :b AND medication_id = :m AND NOT is_deleted"
            ).bindparams(b=branch_id, m=medication_id)
        )
    ).scalar_one_or_none()
    row = (
        (
            await session.execute(
                text("""
                INSERT INTO branch_inventory
                    (branch_id, medication_id, cached_quantity, reorder_point,
                     min_stock_level, max_stock_level, shelf_location, created_by)
                VALUES (:b, :m, 0, :reorder, :min, :max, :shelf_ins, :actor)
                ON CONFLICT (branch_id, medication_id) DO UPDATE SET
                    reorder_point = COALESCE(:reorder, branch_inventory.reorder_point),
                    min_stock_level = COALESCE(:min, branch_inventory.min_stock_level),
                    max_stock_level = COALESCE(:max, branch_inventory.max_stock_level),
                    shelf_location = CASE WHEN :shelf_set
                                          THEN CAST(:shelf AS VARCHAR)
                                          ELSE branch_inventory.shelf_location END,
                    updated_by = :actor
                RETURNING id, cached_quantity, reorder_point,
                          min_stock_level, max_stock_level, shelf_location
                """).bindparams(
                    b=branch_id,
                    m=medication_id,
                    reorder=reorder_point,
                    min=min_stock_level,
                    max=max_stock_level,
                    shelf_ins=shelf if shelf_provided else None,
                    shelf=shelf,
                    shelf_set=shelf_provided,
                    actor=actor.id,
                )
            )
        )
        .mappings()
        .first()
    )
    if row is None:  # pragma: no cover — the upsert always returns its row
        raise RuntimeError("stock settings upsert returned no row")
    metadata: dict[str, object] = {
        "scope": "stock_settings",
        "reorder_point": str(reorder_point) if reorder_point is not None else None,
        "min_stock_level": str(min_stock_level) if min_stock_level is not None else None,
        "max_stock_level": str(max_stock_level) if max_stock_level is not None else None,
    }
    if shelf_provided:
        metadata["shelf_location_old"] = old_shelf
        metadata["shelf_location"] = shelf
    await audit_service.record(
        session,
        AuditAction.SETTINGS_CHANGED,
        actor=actor,
        branch_id=branch_id,
        entity_type="medication",
        entity_id=medication_id,
        metadata=metadata,
    )
    await session.commit()
    return {
        "branch_id": str(branch_id),
        "medication_id": str(medication_id),
        "cached_quantity": str(row["cached_quantity"]),
        "reorder_point": str(row["reorder_point"]) if row["reorder_point"] is not None else None,
        "min_stock_level": (
            str(row["min_stock_level"]) if row["min_stock_level"] is not None else None
        ),
        "max_stock_level": (
            str(row["max_stock_level"]) if row["max_stock_level"] is not None else None
        ),
        "shelf_location": row["shelf_location"],
    }


# --------------------------- shelf bulk import (M5) ---------------------------

SHELF_IMPORT_MAX_BYTES = 2 * 1024 * 1024
SHELF_IMPORT_MAX_ROWS = 2000
SHELF_IMPORT_COLUMNS = ("barcode_or_name", "shelf")


async def _resolve_import_medication(
    session: AsyncSession, key: str
) -> tuple[uuid.UUID | None, str | None]:
    """Deterministic medication resolution for one import key.

    Barcode exact match first; otherwise an EXACT (case-insensitive, no
    wildcards) trade_name / trade_name_ar match. Returns (id, None) on a
    unique hit, else (None, 'unknown_medication' | 'ambiguous_name').
    Fuzzy/trigram matching is deliberately NOT used — a slot must never
    land on a guessed medication."""
    hit = (
        await session.execute(
            text(
                "SELECT bc.medication_id FROM medication_barcodes bc "
                "JOIN medications m ON m.id = bc.medication_id "
                "WHERE bc.barcode = :k AND NOT bc.is_deleted AND NOT m.is_deleted"
            ).bindparams(k=key)
        )
    ).scalar_one_or_none()
    if hit is not None:
        return hit, None
    names = (
        (
            await session.execute(
                text(
                    "SELECT id FROM medications WHERE NOT is_deleted "
                    "AND (trade_name ILIKE :k OR trade_name_ar ILIKE :k)"
                ).bindparams(k=key)
            )
        )
        .scalars()
        .all()
    )
    unique = list(dict.fromkeys(names))
    if len(unique) == 1:
        return unique[0], None
    if not unique:
        return None, "unknown_medication"
    return None, "ambiguous_name"


async def import_shelf_locations(
    session: AsyncSession,
    *,
    actor: User,
    branch_id: uuid.UUID,
    rows: list[dict[str, str]],
    dry_run: bool = True,
) -> dict[str, object]:
    """Bulk shelf assignment from parsed spreadsheet rows.

    Contract (M5): dry_run validates everything and writes nothing; execute
    FULLY re-validates (a preview may be stale) then applies best-effort
    per-row through update_stock_settings — one raced row never rolls back
    the rest. Audit granularity is per-row settings.changed (each slot
    assignment is its own settings change) plus the summary counts returned
    here. Quantity is never touched (drift stays clean by construction).
    Rows for catalog medications with no cache row yet create a 0-quantity
    slot row — consistent with PATCH, never a phantom batch."""
    branch = await session.get(Branch, branch_id)
    if branch is None or branch.is_deleted or not branch.is_active:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Unknown branch.")

    parsed: list[dict[str, object]] = []
    for i, raw in enumerate(rows):
        excel_row = i + 2  # 1-based + header row
        key = (raw.get("barcode_or_name") or "").strip()
        shelf_raw = (raw.get("shelf") or "").strip()
        if not key:
            parsed.append({"row": excel_row, "ok": False, "reason": "empty_key"})
            continue
        try:
            code = normalize_shelf_location(shelf_raw or None)
        except ApiError:
            parsed.append(
                {
                    "row": excel_row,
                    "key": key,
                    "shelf": shelf_raw,
                    "ok": False,
                    "reason": "invalid_shelf",
                }
            )
            continue
        if code is None:
            parsed.append(
                {
                    "row": excel_row,
                    "key": key,
                    "shelf": shelf_raw,
                    "ok": False,
                    "reason": "empty_shelf",
                }
            )
            continue
        med_id, err = await _resolve_import_medication(session, key)
        if err is not None or med_id is None:
            parsed.append(
                {
                    "row": excel_row,
                    "key": key,
                    "shelf": code,
                    "ok": False,
                    "reason": err or "unknown_medication",
                }
            )
            continue
        parsed.append(
            {"row": excel_row, "key": key, "shelf": code, "ok": True, "medication_id": med_id}
        )

    # Same medication twice in one file (even with the same slot): reject
    # every occurrence — no silent last-wins.
    seen: dict[uuid.UUID, int] = {}
    for p in parsed:
        if p["ok"]:
            mid = cast("uuid.UUID", p["medication_id"])
            seen[mid] = seen.get(mid, 0) + 1
    dupes = {mid for mid, n in seen.items() if n > 1}
    if dupes:
        for p in parsed:
            if p["ok"] and p["medication_id"] in dupes:
                p["ok"] = False
                p["reason"] = "duplicate_in_file"

    rejected = [
        {
            "row": p["row"],
            "key": p.get("key"),
            "shelf": p.get("shelf"),
            "code": "E-VAL-001",
            "reason": p["reason"],
        }
        for p in parsed
        if not p["ok"]
    ]
    valid = [p for p in parsed if p["ok"]]
    if dry_run:
        names: dict[uuid.UUID, tuple[str, str | None]] = {}
        if valid:
            name_rows = (
                await session.execute(
                    select(Medication.id, Medication.trade_name, Medication.trade_name_ar).where(
                        Medication.id.in_([p["medication_id"] for p in valid])
                    )
                )
            ).all()
            names = {r[0]: (r[1], r[2]) for r in name_rows}
        return {
            "branch_id": str(branch_id),
            "dry_run": True,
            "total": len(rows),
            "valid_count": len(valid),
            "valid": [
                {
                    "row": p["row"],
                    "medication_id": str(p["medication_id"]),
                    "trade_name": names.get(cast("uuid.UUID", p["medication_id"]), ("?", None))[0],
                    "trade_name_ar": names.get(cast("uuid.UUID", p["medication_id"]), ("?", None))[
                        1
                    ],
                    "shelf": p["shelf"],
                }
                for p in valid
            ],
            "rejected": rejected,
        }

    applied: list[dict[str, object]] = []
    apply_errors: list[dict[str, object]] = list(rejected)
    for p in valid:
        try:
            await update_stock_settings(
                session,
                actor=actor,
                branch_id=branch_id,
                medication_id=cast("uuid.UUID", p["medication_id"]),
                shelf_location=cast("str", p["shelf"]),
            )
        except ApiError as e:
            apply_errors.append(
                {
                    "row": p["row"],
                    "key": p.get("key"),
                    "shelf": p.get("shelf"),
                    "code": e.code,
                    "reason": "apply_failed",
                }
            )
            continue
        med = await session.get(Medication, cast("uuid.UUID", p["medication_id"]))
        applied.append(
            {
                "row": p["row"],
                "medication_id": str(p["medication_id"]),
                "trade_name": med.trade_name if med else "?",
                "trade_name_ar": med.trade_name_ar if med else None,
                "shelf": p["shelf"],
            }
        )
    apply_errors.sort(key=lambda e: str(e["row"]))
    return {
        "branch_id": str(branch_id),
        "dry_run": False,
        "total": len(rows),
        "applied": len(applied),
        "rows": applied,
        "rejected": apply_errors,
    }


async def drift_check(session: AsyncSession, branch_id: uuid.UUID) -> list[dict[str, str]]:
    """Compare cache vs. truth. Returns drifted rows (empty = invariant holds)."""
    rows = (await session.execute(text("""
                SELECT COALESCE(c.medication_id, t.medication_id) AS medication_id,
                       COALESCE(c.cached_quantity, 0) AS cached,
                       COALESCE(t.truth, 0) AS truth
                FROM (SELECT medication_id, cached_quantity FROM branch_inventory
                      WHERE branch_id = :b AND NOT is_deleted) c
                FULL OUTER JOIN (
                    SELECT medication_id, SUM(quantity) AS truth FROM medication_batches
                    WHERE branch_id = :b AND NOT is_deleted AND status = 'active'
                    GROUP BY medication_id) t
                  ON t.medication_id = c.medication_id
                WHERE COALESCE(c.cached_quantity, 0) <> COALESCE(t.truth, 0)
                """).bindparams(b=branch_id))).all()
    return [{"medication_id": str(r[0]), "cached": str(r[1]), "truth": str(r[2])} for r in rows]


async def rebuild_cache(session: AsyncSession, branch_id: uuid.UUID) -> int:
    """Rebuild the derived cache from batch truth (periodic + at boot). Returns row count."""
    await session.execute(text("""
            INSERT INTO branch_inventory (branch_id, medication_id, cached_quantity)
            SELECT :b, medication_id, SUM(quantity) FROM medication_batches
            WHERE branch_id = :b AND NOT is_deleted AND status = 'active'
            GROUP BY medication_id
            ON CONFLICT (branch_id, medication_id)
            DO UPDATE SET cached_quantity = EXCLUDED.cached_quantity
            """).bindparams(b=branch_id))
    # Zero out cache rows whose truth disappeared (e.g. all batches quarantined).
    await session.execute(text("""
            UPDATE branch_inventory bi SET cached_quantity = 0
            WHERE bi.branch_id = :b AND bi.cached_quantity <> 0 AND NOT EXISTS (
                SELECT 1 FROM medication_batches mb
                WHERE mb.branch_id = :b AND mb.medication_id = bi.medication_id
                  AND NOT mb.is_deleted AND mb.status = 'active'
                GROUP BY mb.medication_id HAVING SUM(mb.quantity) <> 0)
            """).bindparams(b=branch_id))
    await session.commit()
    count = (
        await session.execute(
            text("SELECT COUNT(*) FROM branch_inventory WHERE branch_id = :b").bindparams(
                b=branch_id
            )
        )
    ).scalar_one()
    return int(count)


async def get_batch(
    session: AsyncSession,
    batch_id: uuid.UUID,
    *,
    for_update: bool = False,
    branch_id: uuid.UUID | None = None,
) -> MedicationBatch:
    """Fetch a live batch, optionally under a row lock and/or branch-scoped.

    Mutating callers MUST pass for_update=True: the adjust/status paths are
    read-modify-write on an ABSOLUTE quantity, so an unlocked read races any
    concurrent sale (lost update). With the lock, the ordering matches the
    sale path exactly — batch row first, then branch_inventory (the
    apply_cache_delta upsert) — so adjust-vs-sale cannot deadlock."""
    stmt = select(MedicationBatch).where(
        MedicationBatch.id == batch_id, MedicationBatch.is_deleted.is_(False)
    )
    if branch_id is not None:
        stmt = stmt.where(MedicationBatch.branch_id == branch_id)
    if for_update:
        stmt = stmt.with_for_update()
    batch = (await session.execute(stmt)).scalar_one_or_none()
    if batch is None:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 404, message="Batch not found.")
    return batch


# --------------------------- read models (UI screens) ---------------------------


async def get_sellable_stock_map(
    session: AsyncSession,
    *,
    branch_id: uuid.UUID,
    medication_ids: Collection[uuid.UUID],
) -> dict[str, Decimal]:
    """Sellable stock (in smallest unit) per medication for one branch.

    Matches ``sales_service.create_sale`` exactly: active, non-deleted,
    non-expired (``expiry_date >= pharmacy_today()``) batches with positive
    quantity.
    """
    unique_ids = list(dict.fromkeys(medication_ids))
    if not unique_ids:
        return {}
    today = pharmacy_today()
    stmt = (
        select(
            MedicationBatch.medication_id,
            func.coalesce(func.sum(MedicationBatch.quantity), 0),
        )
        .where(
            MedicationBatch.branch_id == branch_id,
            MedicationBatch.medication_id.in_(unique_ids),
            MedicationBatch.is_deleted.is_(False),
            MedicationBatch.status == "active",
            MedicationBatch.expiry_date >= today,
            MedicationBatch.quantity > 0,
        )
        .group_by(MedicationBatch.medication_id)
    )
    rows = (await session.execute(stmt)).all()
    out: dict[str, Decimal] = {str(mid): Decimal(0) for mid in unique_ids}
    for med_id, qty in rows:
        out[str(med_id)] = Decimal(qty)
    return out


async def get_shelf(
    session: AsyncSession, *, branch_id: uuid.UUID, medication_id: uuid.UUID
) -> str | None:
    """Branch-scoped shelf slot for one medication (None when never slotted).
    Read-only helper for POS enrichment — the catalog stays the source of
    truth for the medication itself; only the slot comes from this branch."""
    return (
        await session.execute(
            text(
                "SELECT shelf_location FROM branch_inventory "
                "WHERE branch_id = :b AND medication_id = :m AND NOT is_deleted"
            ).bindparams(b=branch_id, m=medication_id)
        )
    ).scalar_one_or_none()


async def list_inventory(
    session: AsyncSession,
    *,
    branch_id: uuid.UUID,
    search: str | None = None,
    low_stock_only: bool = False,
    shelf: str | None = None,
    zone: str | None = None,
    sort: str = "stock",
    skip: int = 0,
    limit: int = 50,
) -> tuple[list[dict[str, object]], int]:
    """Stock-on-hand per medication for a branch (reads the derived cache).

    Search mirrors the catalog's Arabic FTS/trigram normalization and also
    matches the scientific name; with the default sort, low-stock ranks first
    so the reorder queue is always on top. `shelf` is an EXACT slot code
    (normalized first: b7 -> B7);
    `zone` is a single-letter prefix (B matches B7 but never B71 confusion —
    codes are at most letter+2 digits). `sort="location"` replaces the
    low-stock-first order with the numeric shelf walk
    (A2 before A10, NULLS LAST) for stocktaking.
    """
    capped = min(max(limit, 1), MAX_PAGE_SIZE)
    where = ["bi.branch_id = :b", "NOT bi.is_deleted", "NOT m.is_deleted"]
    params: dict[str, object] = {"b": branch_id}
    if search and search.strip():
        where.append(
            "(m.search_vector @@ plainto_tsquery('arabic_simple', normalize_arabic(:q)) "
            "OR normalize_arabic(coalesce(m.trade_name_ar, '')) % normalize_arabic(:q) "
            "OR m.trade_name ILIKE '%' || :q || '%' "
            "OR m.trade_name_ar ILIKE '%' || :q || '%' "
            "OR m.scientific_name ILIKE '%' || :q || '%')"
        )
        params["q"] = search.strip()
    if shelf is not None:
        code = normalize_shelf_location(shelf)
        if code is None:
            raise ApiError(
                ErrorCode.VALIDATION_FAILED, 422, message="Invalid shelf_location (e.g. B7 or AA1)."
            )
        where.append("bi.shelf_location = :shelf")
        params["shelf"] = code
    if zone is not None:
        z = zone.strip().upper()
        if len(z) != 1 or not ("A" <= z <= "Z"):
            raise ApiError(
                ErrorCode.VALIDATION_FAILED, 422, message="Invalid zone (single letter A-Z)."
            )
        # Stored codes are normalized uppercase — LIKE (not ILIKE) on the
        # varchar_pattern_ops prefix index.
        where.append("bi.shelf_location LIKE :zone_pf")
        params["zone_pf"] = z + "%"
    if low_stock_only:
        where.append(f"({_LOW_THRESHOLD} > 0 AND bi.cached_quantity <= {_LOW_THRESHOLD})")
    where_sql = " AND ".join(where)
    if sort == "location":
        order_sql = (
            "bi.shelf_location IS NULL, "
            "SUBSTRING(bi.shelf_location, 1, 1), "
            "CAST(SUBSTRING(bi.shelf_location, 2) AS INT), m.trade_name"
        )
    elif sort == "stock":
        order_sql = "low_stock DESC, m.trade_name"
    else:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Invalid sort.")

    total = (
        await session.execute(
            text(
                f"SELECT COUNT(*) FROM branch_inventory bi "  # noqa: S608 (fragments are constant)
                f"JOIN medications m ON m.id = bi.medication_id WHERE {where_sql}"
            ).bindparams(**params)
        )
    ).scalar_one()
    rows = (
        await session.execute(
            text(
                f"""
                SELECT bi.medication_id, m.trade_name, m.trade_name_ar, bi.cached_quantity,
                       bi.min_stock_level, bi.max_stock_level, bi.reorder_point,
                       bi.shelf_location,
                       ({_LOW_THRESHOLD} > 0
                        AND bi.cached_quantity <= {_LOW_THRESHOLD}) AS low_stock,
                       (
                           SELECT mp.selling_price
                           FROM medication_packaging mp
                           WHERE mp.medication_id = m.id
                             AND NOT mp.is_deleted
                           ORDER BY mp.is_default_sale DESC, mp.is_sellable DESC, mp.level ASC
                           LIMIT 1
                       ) AS selling_price
                FROM branch_inventory bi JOIN medications m ON m.id = bi.medication_id
                WHERE {where_sql}
                ORDER BY {order_sql}
                OFFSET :skip LIMIT :lim
                """  # noqa: S608 (all interpolated fragments are constant; values are bound)
            ).bindparams(**params, skip=max(skip, 0), lim=capped)
        )
    ).all()
    return (
        [
            {
                "medication_id": str(r[0]),
                "trade_name": r[1],
                "trade_name_ar": r[2],
                "cached_quantity": str(r[3]),
                "min_stock_level": str(r[4]) if r[4] is not None else None,
                "max_stock_level": str(r[5]) if r[5] is not None else None,
                "reorder_point": str(r[6]) if r[6] is not None else None,
                "shelf_location": r[7],
                "low_stock": bool(r[8]),
                "selling_price": str(r[9]) if r[9] is not None else None,
            }
            for r in rows
        ],
        int(total),
    )


#: Branch overlay for the POS name search: stock, shelf and what is actually
#: sellable in this branch for the ids the ranking engine already chose. Kept as
#: a module constant (not an f-string built at the call site) so the hardening
#: guard has one literal to read.
_POS_OVERLAY_SQL = """
SELECT m.id, m.trade_name, m.trade_name_ar,
       COALESCE(bi.cached_quantity, 0) AS cached_quantity,
       bi.shelf_location,
       COALESCE((
           SELECT SUM(mb.quantity)
           FROM medication_batches mb
           WHERE mb.branch_id = :b
             AND mb.medication_id = m.id
             AND NOT mb.is_deleted
             AND mb.status = 'active'
             AND mb.expiry_date >= :today
             AND mb.quantity > 0
       ), 0) AS available_quantity
FROM medications m
LEFT JOIN branch_inventory bi
  ON bi.branch_id = :b
 AND bi.medication_id = m.id
 AND NOT bi.is_deleted
WHERE m.id IN :ids
  AND NOT m.is_deleted
  AND m.is_active
  AND EXISTS (
      SELECT 1 FROM medication_packaging p
      WHERE p.medication_id = m.id
        AND NOT p.is_deleted
        AND p.is_sellable
  )
"""


async def search_pos_catalog(
    session: AsyncSession,
    *,
    branch_id: uuid.UUID,
    search: str,
    limit: int = 50,
) -> list[dict[str, object]]:
    """Search the POS catalog while overlaying branch stock metadata.

    POS name search must start from the global catalog, not
    ``branch_inventory``: a catalog item can be sellable but have no cache row
    yet (or currently be out of stock).  The left join keeps those items
    searchable and reports zero stock instead of hiding them.
    """
    term = search.strip()
    if not term:
        return []
    capped = min(max(limit, 1), MAX_PAGE_SIZE)
    today = pharmacy_today()
    # The ranking lives in catalog_search (the same layers the catalog list
    # uses); this function only overlays what belongs to the branch. Doing it in
    # this order is what keeps a name match from being buried by stock order.
    hits = await catalog_search.search_medication_ids(
        session, query=term, limit=capped, active_only=True
    )
    if not hits:
        return []
    ordered_ids = [hit.medication_id for hit in hits]
    rows = (
        await session.execute(
            text(_POS_OVERLAY_SQL).bindparams(bindparam("ids", expanding=True)),
            {"b": branch_id, "ids": ordered_ids, "today": today},
        )
    ).all()
    by_id = {row[0]: row for row in rows}
    return [
        {
            "medication_id": str(row[0]),
            "trade_name": row[1],
            "trade_name_ar": row[2],
            "cached_quantity": str(row[3]),
            "shelf_location": row[4],
            "available_quantity": str(row[5]),
        }
        for row in (by_id[med_id] for med_id in ordered_ids if med_id in by_id)
    ]


async def list_batches(
    session: AsyncSession,
    *,
    branch_id: uuid.UUID,
    medication_id: uuid.UUID | None = None,
    status: str | None = None,
    skip: int = 0,
    limit: int = 50,
) -> tuple[list[dict[str, object]], int]:
    """Batches for a branch, FEFO order (nearest expiry first). Carries the
    medication name so a branch-wide near-expiry view needs no extra lookups."""
    capped = min(max(limit, 1), MAX_PAGE_SIZE)
    conditions = [
        MedicationBatch.branch_id == branch_id,
        MedicationBatch.is_deleted.is_(False),
    ]
    if medication_id is not None:
        conditions.append(MedicationBatch.medication_id == medication_id)
    if status is not None:
        conditions.append(MedicationBatch.status == status)

    total = (
        await session.execute(select(func.count(MedicationBatch.id)).where(*conditions))
    ).scalar_one()
    rows = (
        await session.execute(
            select(
                MedicationBatch,
                Medication.trade_name,
                Medication.trade_name_ar,
            )
            .join(Medication, Medication.id == MedicationBatch.medication_id)
            .where(*conditions)
            .order_by(MedicationBatch.expiry_date, MedicationBatch.received_at)
            .offset(max(skip, 0))
            .limit(capped)
        )
    ).all()
    return [
        {
            "id": str(b.id),
            "branch_id": str(b.branch_id),
            "medication_id": str(b.medication_id),
            "trade_name": trade_name,
            "trade_name_ar": trade_name_ar,
            "batch_number": b.batch_number,
            "expiry_date": b.expiry_date.isoformat(),
            "quantity": str(b.quantity),
            "purchase_price": str(b.purchase_price),
            "supplier_id": str(b.supplier_id) if b.supplier_id else None,
            "status": b.status,
            "received_at": b.received_at.isoformat(),
        }
        for b, trade_name, trade_name_ar in rows
    ], total


# --------------------------- expiry alerts + batch reports (M4) ---------------------------


def _bucket_for(days_left: int) -> str:
    """Map days-to-expiry to an alert bucket (30 / 60 / 90 windows)."""
    if days_left < 0:
        return "expired"
    if days_left <= EXPIRY_CRITICAL_DAYS:
        return "within_30"
    if days_left <= EXPIRY_MID_DAYS:
        return "within_60"
    return "within_90"


async def expiry_alerts(session: AsyncSession, *, branch_id: uuid.UUID) -> dict[str, object]:
    """Near-expiry alerts for a branch's ACTIVE (sellable) batches, bucketed by
    days-to-expiry per CLAUDE.md ALERT_RULES:

      expired    (danger)   — already past expiry but still active (awaiting the
                              sweep); the sale path already refuses these.
      within_30  (critical) — expires in 0..30 days.
      within_60  (warning)  — expires in 31..60 days.
      within_90  (warning)  — expires in 61..90 days (the reporting horizon).

    Read-only over medication_batches (idx_batches_expiry). Only ACTIVE batches
    count — quarantined/expired stock is not a near-expiry SELLABLE-stock concern
    and appears in batch_status_report instead. Value = remaining quantity x unit
    purchase price. Every Decimal is stringified (JSON envelope has no Decimal)."""
    today = pharmacy_today()
    cutoff = today + dt.timedelta(days=EXPIRY_WARNING_DAYS)
    rows = (await session.execute(text("""
                SELECT b.id, b.medication_id, m.trade_name, m.trade_name_ar,
                       b.batch_number, b.expiry_date, b.quantity, b.purchase_price
                FROM medication_batches b
                JOIN medications m ON m.id = b.medication_id
                WHERE b.branch_id = :b AND NOT b.is_deleted
                  AND b.status = 'active' AND b.quantity > 0
                  AND b.expiry_date <= :cutoff
                ORDER BY b.expiry_date, m.trade_name
                """).bindparams(b=branch_id, cutoff=cutoff))).all()

    severity = {
        "expired": "danger",
        "within_30": "critical",
        "within_60": "warning",
        "within_90": "warning",
    }
    grouped: dict[str, list[dict[str, object]]] = {name: [] for name in severity}
    for r in rows:
        days_left = (r.expiry_date - today).days
        quantity = Decimal(r.quantity)
        value = (quantity * Decimal(r.purchase_price)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        grouped[_bucket_for(days_left)].append(
            {
                "batch_id": str(r.id),
                "medication_id": str(r.medication_id),
                "trade_name": r.trade_name,
                "trade_name_ar": r.trade_name_ar,
                "batch_number": r.batch_number,
                "expiry_date": r.expiry_date.isoformat(),
                "days_left": days_left,
                "quantity": str(quantity),
                "purchase_price": str(r.purchase_price),
                "value": str(value),
            }
        )

    buckets: dict[str, object] = {}
    total_count = 0
    total_qty = Decimal(0)
    total_val = Decimal(0)
    for name, sev in severity.items():
        batches = grouped[name]
        bucket_qty = sum((Decimal(str(x["quantity"])) for x in batches), Decimal(0))
        bucket_val = sum((Decimal(str(x["value"])) for x in batches), Decimal(0))
        buckets[name] = {
            "severity": sev,
            "count": len(batches),
            "total_quantity": str(bucket_qty),
            "total_value": str(bucket_val),
            "batches": batches,
        }
        total_count += len(batches)
        total_qty += bucket_qty
        total_val += bucket_val

    return {
        "as_of": today.isoformat(),
        "windows": {
            "critical_days": EXPIRY_CRITICAL_DAYS,
            "mid_days": EXPIRY_MID_DAYS,
            "warning_days": EXPIRY_WARNING_DAYS,
        },
        "buckets": buckets,
        "totals": {
            "count": total_count,
            "total_quantity": str(total_qty),
            "total_value": str(total_val),
        },
    }


async def batch_status_report(session: AsyncSession, *, branch_id: uuid.UUID) -> dict[str, object]:
    """Batch inventory by status for a branch: per-status count / quantity /
    value, plus the sellable (active) vs. locked-up (quarantined+expired+recalled)
    capital split. Backed by idx_batches_branch_status for the selective slices."""
    rows = (await session.execute(text("""
                SELECT status, COUNT(*) AS n,
                       COALESCE(SUM(quantity), 0) AS q,
                       COALESCE(SUM(quantity * purchase_price), 0) AS v
                FROM medication_batches
                WHERE branch_id = :b AND NOT is_deleted
                GROUP BY status
                """).bindparams(b=branch_id))).all()
    agg: dict[str, tuple[int, Decimal, Decimal]] = {
        r.status: (int(r.n), Decimal(r.q), Decimal(r.v)) for r in rows
    }

    by_status: dict[str, object] = {}
    total_count = 0
    total_value = Decimal(0)
    locked_value = Decimal(0)
    for status in _REPORT_STATUSES:
        count, quantity, value = agg.get(status, (0, Decimal(0), Decimal(0)))
        value = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        by_status[status] = {
            "count": count,
            "total_quantity": str(quantity),
            "total_value": str(value),
        }
        total_count += count
        total_value += value
        if status in _LOCKED_STATUSES:
            locked_value += value
    sellable_value = agg.get("active", (0, Decimal(0), Decimal(0)))[2].quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )

    return {
        "branch_id": str(branch_id),
        "by_status": by_status,
        "sellable_value": str(sellable_value),
        "locked_value": str(locked_value),
        "totals": {"batch_count": total_count, "total_value": str(total_value)},
    }


# --------------------------- inventory reports (P3-M2) ---------------------------

# Movement vocabulary (chk_movement_type) — every by-type bucket is always
# present in the report (zero-filled), so the UI never has to guess which
# types exist.
_MOVEMENT_TYPES = (
    "purchase_in",
    "sale_out",
    "return_in",
    "return_out",
    "adjustment",
    "quarantine",
    "expiry_writeoff",
    "transfer_in",
    "transfer_out",
)


def _validate_range(date_from: dt.date, date_to: dt.date) -> None:
    if date_from > date_to:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED, 422, message="date_from must be on or before date_to."
        )
    if (date_to - date_from).days >= MAX_REPORT_RANGE_DAYS:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED,
            422,
            message=f"Date range is too long (maximum {MAX_REPORT_RANGE_DAYS} days).",
        )


async def stock_level_report(
    session: AsyncSession,
    *,
    branch_id: uuid.UUID,
    low_stock_only: bool = False,
    sort: str = "stock",
    skip: int = 0,
    limit: int = 50,
) -> dict[str, object]:
    """Reports-tier view of a branch's stock levels against reorder policy.

    Reuses list_inventory's cache-backed, index-served query (same
    idx_inventory_branch path the operational /inventory screen uses) rather
    than re-deriving it, and adds the branch-WIDE out-of-stock/low-stock
    summary ALERT_RULES cares about (low_stock: cached_quantity <=
    reorder_point; out_of_stock: cached_quantity == 0). Distinct from
    GET /inventory (inventory.view, every role) by permission tier
    (reports.inventory) and by surfacing that summary a manager reviews,
    rather than only an operational picking list.
    """
    capped = min(max(limit, 1), MAX_PAGE_SIZE)
    rows, total = await list_inventory(
        session,
        branch_id=branch_id,
        low_stock_only=low_stock_only,
        sort=sort,
        skip=skip,
        limit=capped,
    )
    items: list[dict[str, object]] = []
    for row in rows:
        qty = Decimal(str(row["cached_quantity"]))
        if qty == 0:
            status = "out_of_stock"
        elif row["low_stock"]:
            status = "low_stock"
        else:
            status = "ok"
        items.append({**row, "status": status})

    counts = (await session.execute(text(f"""
                SELECT
                    COUNT(*) FILTER (WHERE bi.cached_quantity = 0) AS out_of_stock,
                    COUNT(*) FILTER (WHERE bi.cached_quantity > 0
                        AND {_LOW_THRESHOLD} > 0
                        AND bi.cached_quantity <= {_LOW_THRESHOLD}) AS low_stock,
                    COUNT(*) AS total_skus
                FROM branch_inventory bi
                JOIN medications m ON m.id = bi.medication_id
                WHERE bi.branch_id = :b AND NOT bi.is_deleted AND NOT m.is_deleted
                """).bindparams(b=branch_id))).one()  # noqa: S608 (fragments are constant)

    return {
        "branch_id": str(branch_id),
        "items": items,
        "pagination": {"skip": skip, "limit": capped, "total": total},
        "summary": {
            "total_skus": int(counts.total_skus),
            "low_stock_count": int(counts.low_stock),
            "out_of_stock_count": int(counts.out_of_stock),
        },
    }


def _csv_safe(value: str | None) -> str:
    """CSV formula-injection neutralization — the shared mitigation lives in
    services.csv_safe (trade_name/trade_name_ar are free text, so a leading
    =/+/-/@ would execute as a formula in Excel/Sheets on open)."""
    return csv_safe(value)


async def stock_level_report_csv(
    session: AsyncSession, *, branch_id: uuid.UUID, low_stock_only: bool = False
) -> str:
    """The stock-level list (matching SKUs up to CSV_MAX_ROWS — export
    is an occasional admin action per CLAUDE.md's `reports.export` rate limit,
    not a hot path) as a spreadsheet-ready CSV. Mirrors list_inventory's
    WHERE-fragment convention rather than paging through it in a loop."""
    where = ["bi.branch_id = :b", "NOT bi.is_deleted", "NOT m.is_deleted"]
    if low_stock_only:
        where.append(f"({_LOW_THRESHOLD} > 0 AND bi.cached_quantity <= {_LOW_THRESHOLD})")
    where_sql = " AND ".join(where)
    rows = (await session.execute(text(f"""
                SELECT m.trade_name, m.trade_name_ar, bi.cached_quantity, bi.reorder_point,
                       bi.shelf_location,
                       ({_LOW_THRESHOLD} > 0
                        AND bi.cached_quantity <= {_LOW_THRESHOLD}) AS low_stock
                FROM branch_inventory bi JOIN medications m ON m.id = bi.medication_id
                WHERE {where_sql}
                ORDER BY m.trade_name
                LIMIT {CSV_MAX_ROWS}
                """).bindparams(b=branch_id))).all()  # noqa: S608 (fragments are constant)

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "trade_name_ar",
            "trade_name",
            "cached_quantity",
            "reorder_point",
            "shelf_location",
            "status",
        ]
    )
    for r in rows:
        qty = Decimal(r.cached_quantity)
        status = "out_of_stock" if qty == 0 else ("low_stock" if r.low_stock else "ok")
        writer.writerow(
            [
                _csv_safe(r.trade_name_ar) if r.trade_name_ar else "",
                _csv_safe(r.trade_name),
                str(qty),
                str(r.reorder_point) if r.reorder_point is not None else "",
                r.shelf_location or "",
                status,
            ]
        )
    return "\ufeff" + buf.getvalue()


async def inventory_valuation_report(
    session: AsyncSession,
    *,
    branch_id: uuid.UUID,
    skip: int = 0,
    limit: int = 50,
) -> dict[str, object]:
    """Per-medication valuation of a branch's ACTIVE (sellable) stock —
    quantity x purchase_price, ranked by value descending. Served by the
    existing idx_batches_branch_med (branch_id, medication_id) WHERE
    NOT is_deleted AND status='active' partial index — the exact predicate
    batch_status_report's sellable_value already sums branch-wide; this report
    breaks that same figure out per SKU. Branch totals are read FROM
    batch_status_report (not recomputed) so the two reports can never
    disagree."""
    capped = min(max(limit, 1), MAX_PAGE_SIZE)
    totals = await batch_status_report(session, branch_id=branch_id)

    total_skus = (await session.execute(text("""
                SELECT COUNT(*) FROM (
                    SELECT medication_id FROM medication_batches
                    WHERE branch_id = :b AND NOT is_deleted
                      AND status = 'active' AND quantity > 0
                    GROUP BY medication_id
                ) x
                """).bindparams(b=branch_id))).scalar_one()

    rows = (await session.execute(text("""
                SELECT b.medication_id, m.trade_name, m.trade_name_ar,
                       SUM(b.quantity) AS qty,
                       SUM(b.quantity * b.purchase_price) AS value
                FROM medication_batches b
                JOIN medications m ON m.id = b.medication_id
                WHERE b.branch_id = :b AND NOT b.is_deleted
                  AND b.status = 'active' AND b.quantity > 0
                GROUP BY b.medication_id, m.trade_name, m.trade_name_ar
                ORDER BY value DESC, qty DESC
                OFFSET :skip LIMIT :lim
                """).bindparams(b=branch_id, skip=max(skip, 0), lim=capped))).all()

    items = [
        {
            "medication_id": str(r.medication_id),
            "trade_name": r.trade_name,
            "trade_name_ar": r.trade_name_ar,
            "quantity": str(Decimal(r.qty).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)),
            "value": str(Decimal(r.value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
        }
        for r in rows
    ]

    return {
        "branch_id": str(branch_id),
        "items": items,
        "pagination": {"skip": skip, "limit": capped, "total": int(total_skus)},
        "totals": {
            "sellable_value": totals["sellable_value"],
            "locked_value": totals["locked_value"],
        },
    }


async def movement_report(
    session: AsyncSession,
    *,
    branch_id: uuid.UUID,
    date_from: dt.date,
    date_to: dt.date,
    mover_limit: int = 10,
) -> dict[str, object]:
    """Stock-movement analysis for a branch over an inclusive local-day range:
    totals by movement_type, plus fast/slow movers ranked by 'sale_out' volume
    (pharmaos-phase-3-execution-plan-analytics.md P3-M2: "تحليل الحركة ...
    وبطيء/سريع الحركة"). Backed by idx_movements_branch_type_created
    (branch_id, movement_type, created_at) — same half-open local-day window
    convention as reporting_service.sales_report (P3-M1).

    Fast/slow volume is NET sold units (sale_out minus return_in). Slow movers are
    medications CURRENTLY IN STOCK at this branch
    (branch_inventory row with cached_quantity > 0), ranked by their LOWEST
    sale_out volume in the range (zero first) — a stagnant-shelf-space signal,
    distinct from items simply never stocked here at all.
    """
    _validate_range(date_from, date_to)
    p: dict[str, object] = {
        "b": branch_id,
        "f": date_from,
        "t_excl": date_to + dt.timedelta(days=1),
    }

    # 1) Totals by movement type — the branch's full ledger vocabulary is
    # always present (zero-filled) so a caller never has to special-case a
    # type that had no activity this range.
    type_rows = (await session.execute(text("""
                SELECT movement_type, COUNT(*) AS n, COALESCE(SUM(quantity_delta), 0) AS net_qty
                FROM stock_movements
                WHERE branch_id = :b AND NOT is_deleted
                  AND created_at >= :f AND created_at < :t_excl
                GROUP BY movement_type
                """).bindparams(**p))).all()
    by_type: dict[str, object] = {t: {"count": 0, "net_quantity": "0.000"} for t in _MOVEMENT_TYPES}
    for r in type_rows:
        by_type[r.movement_type] = {
            "count": int(r.n),
            "net_quantity": str(
                Decimal(r.net_qty).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
            ),
        }
    total_movements = sum(int(r.n) for r in type_rows)

    # 2) Fast movers: top medications by sale_out volume in the range.
    fast_rows = (await session.execute(text("""
                SELECT b.medication_id, m.trade_name, m.trade_name_ar,
                       SUM(-sm.quantity_delta) AS qty_sold
                FROM stock_movements sm
                JOIN medication_batches b ON b.id = sm.batch_id
                JOIN medications m ON m.id = b.medication_id
                WHERE sm.branch_id = :b AND NOT sm.is_deleted AND NOT b.is_deleted
                  AND sm.movement_type IN ('sale_out', 'return_in')
                  AND sm.created_at >= :f AND sm.created_at < :t_excl
                GROUP BY b.medication_id, m.trade_name, m.trade_name_ar
                HAVING SUM(-sm.quantity_delta) > 0
                ORDER BY qty_sold DESC
                LIMIT :lim
                """).bindparams(**p, lim=mover_limit))).all()
    fast_movers = [
        {
            "medication_id": str(r.medication_id),
            "trade_name": r.trade_name,
            "trade_name_ar": r.trade_name_ar,
            "qty_sold": str(Decimal(r.qty_sold).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)),
        }
        for r in fast_rows
    ]

    # 3) Slow movers: currently-stocked SKUs LEFT JOINed to their sale_out
    # volume in the range (0 if none sold at all).
    slow_rows = (await session.execute(text("""
                SELECT bi.medication_id, m.trade_name, m.trade_name_ar, bi.cached_quantity,
                       GREATEST(COALESCE(sold.qty_sold, 0), 0) AS qty_sold
                FROM branch_inventory bi
                JOIN medications m ON m.id = bi.medication_id
                LEFT JOIN (
                    SELECT b.medication_id, SUM(-sm.quantity_delta) AS qty_sold
                    FROM stock_movements sm
                    JOIN medication_batches b ON b.id = sm.batch_id
                    WHERE sm.branch_id = :b AND NOT sm.is_deleted AND NOT b.is_deleted
                      AND sm.movement_type IN ('sale_out', 'return_in')
                      AND sm.created_at >= :f AND sm.created_at < :t_excl
                    GROUP BY b.medication_id
                ) sold ON sold.medication_id = bi.medication_id
                WHERE bi.branch_id = :b AND NOT bi.is_deleted AND NOT m.is_deleted
                  AND bi.cached_quantity > 0
                ORDER BY qty_sold ASC, bi.cached_quantity DESC
                LIMIT :lim
                """).bindparams(**p, lim=mover_limit))).all()
    slow_movers = [
        {
            "medication_id": str(r.medication_id),
            "trade_name": r.trade_name,
            "trade_name_ar": r.trade_name_ar,
            "cached_quantity": str(r.cached_quantity),
            "qty_sold": str(Decimal(r.qty_sold).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)),
        }
        for r in slow_rows
    ]

    return {
        "date_from": date_from.isoformat(),
        "date_to": date_to.isoformat(),
        "total_movements": total_movements,
        "by_type": by_type,
        "fast_movers": fast_movers,
        "slow_movers": slow_movers,
    }


async def expiry_waste_report(
    session: AsyncSession,
    *,
    branch_id: uuid.UUID,
    date_from: dt.date,
    date_to: dt.date,
) -> dict[str, object]:
    """Expiry & waste analytics (P3-M3): buckets + waste value + a forward
    trend + locked/expired capital — reusing expiry_alerts and
    batch_status_report per the execution plan rather than re-deriving them
    (both re-verified against their actual return shapes from source before
    wiring this up, not from memory).

    Two different time semantics share this one report, documented explicitly
    so the date range's scope is never ambiguous:
      - `buckets` (from expiry_alerts) and `trend` are ALWAYS "as of today" —
        near-expiry risk on ACTIVE stock does not take a date range; today's
        90-day horizon is today's horizon regardless of what range the caller
        passed for the waste side.
      - `waste_swept` respects [date_from, date_to] — it answers "how much
        was written off as expired DURING this period."

    Waste-value correctness note (verified from expiry_sweep's own source
    before writing this, not assumed by analogy with sale_out): expiry_sweep
    writes each expiry_writeoff movement with quantity_delta = 0 — the batch's
    PHYSICAL quantity is untouched by expiry (only its SELLABLE-cache
    contribution is removed, same convention as quarantine). So waste value
    can NOT be read from SUM(quantity_delta) the way sale_out volume is in
    movement_report — that would always be zero. It is instead the swept
    batches' own stored `quantity x purchase_price`, joined from the movement
    (which still carries an accurate created_at per batch) to the batch (which
    still carries the real quantity). The aggregation groups by batch_id BEFORE
    summing, so a batch with more than one expiry_writeoff movement in the
    range (a manual re-activation of an expired batch lets the next sweep
    write a second one) still contributes its quantity/value ONCE — the batch's
    physical units did not double. Deliberately NOT filtered by the batch's
    CURRENT status — the movement log is the historical record of what
    happened during the period; a batch's status filter would let a later
    reclassification retroactively rewrite history.
    """
    _validate_range(date_from, date_to)

    buckets = await expiry_alerts(session, branch_id=branch_id)
    status_report = await batch_status_report(session, branch_id=branch_id)
    by_status = cast("dict[str, dict[str, object]]", status_report["by_status"])

    waste_row = (
        await session.execute(text("""
                SELECT COUNT(*) AS n,
                       COALESCE(SUM(qty), 0) AS qty,
                       COALESCE(SUM(qty * price), 0) AS value
                FROM (
                    SELECT sm.batch_id, MAX(b.quantity) AS qty, MAX(b.purchase_price) AS price
                    FROM stock_movements sm
                    JOIN medication_batches b ON b.id = sm.batch_id
                    WHERE sm.branch_id = :b AND NOT sm.is_deleted AND NOT b.is_deleted
                      AND sm.movement_type = 'expiry_writeoff'
                      AND sm.created_at >= :f AND sm.created_at < :t_excl
                    GROUP BY sm.batch_id
                ) sub
                """).bindparams(b=branch_id, f=date_from, t_excl=date_to + dt.timedelta(days=1)))
    ).one()

    # Forward trend: ACTIVE stock's value by week-of-expiry over the same
    # EXPIRY_WARNING_DAYS horizon expiry_alerts already uses (13 weekly
    # buckets covering days 0-90; the last bucket is a partial 7-day week).
    # Wrapped in an inner ORDER BY expiry_date subquery deliberately: without
    # it, the WHERE clause (branch_id + status='active') matches THREE
    # different overlapping partial indexes equally well
    # (idx_batches_branch_med, idx_batches_branch_status, idx_batches_expiry)
    # and different Postgres instances/table-statistics states picked
    # different ones non-deterministically (caught by running the full suite
    # against a genuinely fresh database — a query-plan guard using the
    # un-wrapped query passed locally but was flaky). The inner ORDER BY
    # deterministically prefers idx_batches_expiry on every instance tested,
    # and it's also the semantically correct choice: expiry_date lands in the
    # Index Cond itself rather than a post-scan Filter, which is the tightest
    # possible scan for a date-range query.
    weeks = -(-EXPIRY_WARNING_DAYS // 7)  # ceil division
    trend_rows = (
        await session.execute(text("""
                SELECT week_idx, COUNT(*) AS n, SUM(qty) AS qty, SUM(qty * price) AS value
                FROM (
                    SELECT LEAST(FLOOR((expiry_date - CURRENT_DATE) / 7.0), :max_week)::int
                               AS week_idx,
                           quantity AS qty, purchase_price AS price
                    FROM medication_batches
                    WHERE branch_id = :b AND NOT is_deleted AND status = 'active'
                      AND quantity > 0
                      AND expiry_date >= CURRENT_DATE
                      AND expiry_date <= CURRENT_DATE + :horizon
                    ORDER BY expiry_date
                ) sub
                GROUP BY week_idx
                """).bindparams(b=branch_id, max_week=weeks - 1, horizon=EXPIRY_WARNING_DAYS))
    ).all()
    trend: list[dict[str, object]] = [
        {"week": i, "count": 0, "quantity": "0.000", "value": "0.00"} for i in range(weeks)
    ]
    for r in trend_rows:
        trend[int(r.week_idx)] = {
            "week": int(r.week_idx),
            "count": int(r.n),
            "quantity": str(Decimal(r.qty).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)),
            "value": str(Decimal(r.value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
        }

    return {
        "date_from": date_from.isoformat(),
        "date_to": date_to.isoformat(),
        "as_of": buckets["as_of"],
        "buckets": buckets["buckets"],
        "expired_value": by_status["expired"]["total_value"],
        "locked_value": status_report["locked_value"],
        "waste_swept": {
            "count": int(waste_row.n),
            "quantity": str(
                Decimal(waste_row.qty).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
            ),
            "value": str(
                Decimal(waste_row.value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            ),
        },
        "trend": trend,
    }


async def list_branches_min(session: AsyncSession) -> list[dict[str, str]]:
    """Minimal active-branch list for operational branch selection (inventory is
    branch-scoped). Distinct from the settings-guarded branch config endpoint."""
    rows = (
        await session.execute(
            select(Branch.id, Branch.name, Branch.currency_code)
            .where(Branch.is_deleted.is_(False), Branch.is_active.is_(True))
            .order_by(Branch.name)
        )
    ).all()
    return [{"id": str(r[0]), "name": r[1], "currency_code": r[2]} for r in rows]


# ------------------------------ suppliers (minimal) ------------------------------


async def list_suppliers(session: AsyncSession) -> list[dict[str, str]]:
    rows = (
        await session.execute(
            text("SELECT id, name FROM suppliers WHERE NOT is_deleted ORDER BY name")
        )
    ).all()
    return [{"id": str(r[0]), "name": r[1]} for r in rows]


async def create_supplier(session: AsyncSession, *, actor: User, name: str) -> dict[str, str]:
    """Minimal (Q2) supplier: name only. Full supplier management is Phase 2."""
    clean = name.strip()
    if not clean:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Supplier name is required.")
    row = (
        await session.execute(
            text(
                "INSERT INTO suppliers (name, created_by, updated_by) "
                "VALUES (:n, :a, :a) RETURNING id, name"
            ).bindparams(n=clean, a=actor.id)
        )
    ).one()
    await session.commit()
    return {"id": str(row[0]), "name": row[1]}


# --------------------------- expiry sweep (M11) ---------------------------


async def expiry_sweep(
    session: AsyncSession, *, allowed_branch_ids: Collection[uuid.UUID] | None = None
) -> dict[str, int]:
    """Mark past-expiry ACTIVE batches as 'expired' and remove their quantity
    from the derived cache — expired stock must never look sellable on any
    screen. Runs at boot and via the CLI (cron-able on the device).

    Ledger: one expiry_writeoff movement per swept batch (delta 0 — the
    physical quantity is unchanged; the SELLABLE stock changed, same convention
    as quarantine). The sale path already refuses expired batches by date; the
    sweep aligns statuses and the cache with that reality.
    """
    today = pharmacy_today()
    batches = list(
        (
            await session.execute(
                select(MedicationBatch)
                .where(
                    MedicationBatch.is_deleted.is_(False),
                    MedicationBatch.status == "active",
                    MedicationBatch.expiry_date < today,
                    # F-001: a non-global caller sweeps only its member branches.
                    *(
                        [MedicationBatch.branch_id.in_(list(allowed_branch_ids))]
                        if allowed_branch_ids is not None
                        else []
                    ),
                )
                .with_for_update()
            )
        ).scalars()
    )
    for batch in batches:
        if batch.quantity > 0:
            await apply_cache_delta(session, batch.branch_id, batch.medication_id, -batch.quantity)
        session.add(
            StockMovement(
                branch_id=batch.branch_id,
                batch_id=batch.id,
                movement_type="expiry_writeoff",
                quantity_delta=Decimal(0),  # physical qty unchanged; sellable stock changed
                reference_type="system",
                reason="expiry_sweep",
            )
        )
        batch.status = "expired"
    if batches:
        await session.commit()
    return {"swept": len(batches)}


# ------------------------------ boot-time integrity ------------------------------


async def boot_check_and_heal(session: AsyncSession) -> dict[str, dict[str, object]]:
    """At app boot: sweep past-expiry batches, then verify
    cached_quantity == SUM(active batches) for every branch and self-heal any
    drift by rebuilding from batch truth (the cache is derived, so a rebuild is
    always safe). Returns a per-branch summary for the boot log."""
    swept = await expiry_sweep(session)
    branch_ids = (
        (await session.execute(select(Branch.id).where(Branch.is_deleted.is_(False))))
        .scalars()
        .all()
    )
    summary: dict[str, dict[str, object]] = {}
    for branch_id in branch_ids:
        drift = await drift_check(session, branch_id)
        if drift:
            await rebuild_cache(session, branch_id)
        summary[str(branch_id)] = {"drifted": len(drift), "healed": bool(drift)}
    summary["_expiry_sweep"] = {"swept": swept["swept"]}
    return summary
