"""Purchase orders (P2-M2): request -> approve -> receive.

Lifecycle (status): draft -> pending_approval -> approved -> partially_received
-> received; cancel from draft/pending_approval/approved. Receiving a line
REUSES inventory_service.receive_batch (batch + purchase_in movement + derived
-cache delta) linked via reference_type='purchase_order' — goods-in flows
through the one inventory ledger, and a whole multi-line receipt is ONE atomic
transaction (receive_batch does not commit; this service commits once).

PO-line quantities are AT THE ORDERED PACKAGING LEVEL (the packaging_id level
the line was written in — box/strip/tablet), like invoice_items store the
sale-level display quantity; unit_cost is per that level. The BATCH LEDGER
stays in the smallest unit (CLAUDE.md): receiving converts via
catalog_service.smallest_unit_factor (qty x factor into the batch,
unit_cost / factor as the per-smallest purchase price). The PO lifecycle is
audited (purchase_order.created/submitted/approved/received/cancelled): a
status column alone cannot say who did what, and receiving writes stock value. Permissions (router):
create/submit/cancel = purchases.create, approve = purchases.approve,
receive = purchases.receive.
"""

import datetime as dt
import hashlib
import json
import uuid
from collections.abc import Collection
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import ColumnElement, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.audit import AuditAction
from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import (
    Branch,
    Medication,
    MedicationPackaging,
    PurchaseItem,
    PurchaseOrder,
    PurchaseReceiptKey,
    Supplier,
    User,
)
from pharmaos_api.services import audit_service, catalog_service, inventory_service
from pharmaos_api.timeutil import pharmacy_today

MAX_PAGE_SIZE = 100
_OPEN_FOR_RECEIVE = {"approved", "partially_received"}
# Review D4: a partially_received PO can be CANCELLED to close out the
# undelivered remainder — already-received stock stays booked (it is real
# inventory); cancelling just stops expecting the rest.
_CANCELLABLE = {"draft", "pending_approval", "approved", "partially_received"}


@dataclass(frozen=True)
class PurchaseLineIn:
    medication_id: uuid.UUID
    packaging_id: uuid.UUID
    qty_ordered: Decimal
    unit_cost: Decimal


@dataclass(frozen=True)
class ReceiptLineIn:
    purchase_item_id: uuid.UUID
    batch_number: str
    expiry_date: dt.date
    quantity: Decimal
    gtin: str | None = None
    serials: list[str] | None = None


def _po_dict(po: PurchaseOrder) -> dict[str, object]:
    return {
        "id": str(po.id),
        "branch_id": str(po.branch_id),
        "supplier_id": str(po.supplier_id),
        "po_number": po.po_number,
        "status": po.status,
        "order_date": po.order_date.isoformat(),
        "expected_date": po.expected_date.isoformat() if po.expected_date else None,
        "currency_code": po.currency_code,
        "subtotal": str(po.subtotal),
        "tax_amount": str(po.tax_amount),
        "total": str(po.total),
        "notes": po.notes,
        "approved_by": str(po.approved_by) if po.approved_by else None,
        "approved_at": po.approved_at.isoformat() if po.approved_at else None,
        "created_at": po.created_at.isoformat(),
    }


def _item_dict(
    item: PurchaseItem,
    pkg: MedicationPackaging | None = None,
    med: Medication | None = None,
) -> dict[str, object]:
    """One order line. `medication_name_ar` / `medication_name` are carried on
    the line so a receiving screen can name the product without a follow-up
    request per product (UI slice, Dec 2026)."""
    d: dict[str, object] = {
        "id": str(item.id),
        "medication_id": str(item.medication_id),
        "packaging_id": str(item.packaging_id),
        "qty_ordered": str(item.qty_ordered),
        "qty_received": str(item.qty_received),
        "unit_cost": str(item.unit_cost),
        "line_total": str(item.line_total),
        "packaging_name_ar": None,
        "packaging_level": None,
        "medication_name_ar": None,
        "medication_name": None,
    }
    if pkg is not None:
        d["packaging_name_ar"] = pkg.name_ar
        d["packaging_level"] = pkg.level
    if med is not None:
        d["medication_name_ar"] = med.trade_name_ar
        d["medication_name"] = med.trade_name
    return d


async def to_dict(
    session: AsyncSession, po: PurchaseOrder, items: list[PurchaseItem]
) -> dict[str, object]:
    body = _po_dict(po)
    packaging: dict[uuid.UUID, MedicationPackaging] = {}
    medications: dict[uuid.UUID, Medication] = {}
    if items:
        rows = await session.execute(
            select(MedicationPackaging).where(
                MedicationPackaging.id.in_([i.packaging_id for i in items])
            )
        )
        packaging = {p.id: p for p in rows.scalars().all()}
        med_rows = await session.execute(
            select(Medication).where(Medication.id.in_({i.medication_id for i in items}))
        )
        medications = {m.id: m for m in med_rows.scalars().all()}
    body["items"] = [
        _item_dict(i, packaging.get(i.packaging_id), medications.get(i.medication_id))
        for i in items
    ]
    return body


async def get_items(session: AsyncSession, po_id: uuid.UUID) -> list[PurchaseItem]:
    return list(
        (
            await session.execute(
                select(PurchaseItem)
                .where(PurchaseItem.purchase_order_id == po_id, PurchaseItem.is_deleted.is_(False))
                .order_by(PurchaseItem.created_at)
            )
        )
        .scalars()
        .all()
    )


async def get_purchase_order(session: AsyncSession, po_id: uuid.UUID) -> PurchaseOrder:
    po = (
        await session.execute(
            select(PurchaseOrder).where(
                PurchaseOrder.id == po_id, PurchaseOrder.is_deleted.is_(False)
            )
        )
    ).scalar_one_or_none()
    if po is None:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 404, message="Purchase order not found.")
    return po


async def _next_po_number(session: AsyncSession, branch_id: uuid.UUID) -> str:
    """PO-YYYYMMDD-NNNN per branch per (local) day; UNIQUE(branch_id, po_number)
    is the correctness backstop (mirrors the invoice-numbering convention)."""
    today = pharmacy_today().strftime("%Y%m%d")
    prefix = f"PO-{today}-"
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
        {"lock_key": f"ponum:{branch_id}:{today}"},
    )
    count = (
        await session.execute(
            select(func.count(PurchaseOrder.id)).where(
                PurchaseOrder.branch_id == branch_id, PurchaseOrder.po_number.like(prefix + "%")
            )
        )
    ).scalar_one()
    return f"{prefix}{count + 1:04d}"


async def create_purchase_order(
    session: AsyncSession,
    *,
    actor: User,
    branch_id: uuid.UUID,
    supplier_id: uuid.UUID,
    lines: list[PurchaseLineIn],
    expected_date: dt.date | None = None,
    notes: str | None = None,
) -> tuple[PurchaseOrder, list[PurchaseItem]]:
    """Create a DRAFT purchase order with its lines; amounts computed server-side."""
    if not lines:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="At least one line is required.")

    branch = await session.get(Branch, branch_id)
    if branch is None or branch.is_deleted or not branch.is_active:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Unknown branch.")
    supplier = (
        await session.execute(
            select(Supplier).where(Supplier.id == supplier_id, Supplier.is_deleted.is_(False))
        )
    ).scalar_one_or_none()
    if supplier is None:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Unknown supplier.")

    for line in lines:
        if line.qty_ordered <= 0 or line.unit_cost < 0:
            raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Invalid line qty/cost.")
        pkg = (
            await session.execute(
                select(MedicationPackaging).where(
                    MedicationPackaging.id == line.packaging_id,
                    MedicationPackaging.medication_id == line.medication_id,
                    MedicationPackaging.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if pkg is None:
            raise ApiError(
                ErrorCode.VALIDATION_FAILED, 422, message="Unknown medication/packaging."
            )
        # Fail fast: the level chain below the ordered level must be complete,
        # otherwise receiving could not convert this line into smallest-unit
        # batches (batches are the smallest-unit ledger — CLAUDE.md).
        await catalog_service.smallest_unit_factor(session, line.medication_id, pkg.level)

    # unit_cost keeps 4 dp; money TOTALS round once, per line, to the cent.
    subtotal = sum(
        (
            (line.qty_ordered * line.unit_cost).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            for line in lines
        ),
        Decimal("0.00"),
    )
    po = PurchaseOrder(
        branch_id=branch_id,
        supplier_id=supplier_id,
        po_number=await _next_po_number(session, branch_id),
        status="draft",
        expected_date=expected_date,
        currency_code=branch.currency_code,
        subtotal=subtotal,
        tax_amount=Decimal("0"),
        total=subtotal,
        notes=notes,
        created_by=actor.id,
        updated_by=actor.id,
    )
    session.add(po)
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise ApiError(ErrorCode.SYNC_CONFLICT, 409, message="PO number collision.") from exc

    for line in lines:
        session.add(
            PurchaseItem(
                branch_id=branch_id,
                purchase_order_id=po.id,
                medication_id=line.medication_id,
                packaging_id=line.packaging_id,
                qty_ordered=line.qty_ordered,
                qty_received=Decimal("0"),
                unit_cost=line.unit_cost,
                line_total=(line.qty_ordered * line.unit_cost).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                ),
                created_by=actor.id,
            )
        )
    await audit_service.record(
        session,
        AuditAction.PURCHASE_ORDER_CREATED,
        actor=actor,
        branch_id=po.branch_id,
        entity_type="purchase_order",
        entity_id=po.id,
        metadata={"po_number": po.po_number, "status": po.status},
    )
    await session.commit()
    await session.refresh(po)
    return po, await get_items(session, po.id)


async def list_purchase_orders(
    session: AsyncSession,
    *,
    branch_id: uuid.UUID | None = None,
    status: str | None = None,
    supplier_id: uuid.UUID | None = None,
    skip: int = 0,
    limit: int = 50,
    allowed_branch_ids: Collection[uuid.UUID] | None = None,
) -> tuple[list[dict[str, object]], int]:
    capped = min(max(limit, 1), MAX_PAGE_SIZE)
    conditions: list[ColumnElement[bool]] = [PurchaseOrder.is_deleted.is_(False)]
    if branch_id is not None:
        conditions.append(PurchaseOrder.branch_id == branch_id)
    elif allowed_branch_ids is not None:  # F-001: non-global caller, roll-up
        conditions.append(PurchaseOrder.branch_id.in_(list(allowed_branch_ids)))
    if status is not None:
        conditions.append(PurchaseOrder.status == status)
    if supplier_id is not None:
        conditions.append(PurchaseOrder.supplier_id == supplier_id)
    total = (
        await session.execute(select(func.count(PurchaseOrder.id)).where(*conditions))
    ).scalar_one()
    rows = (
        (
            await session.execute(
                select(PurchaseOrder)
                .where(*conditions)
                .order_by(PurchaseOrder.created_at.desc())
                .offset(max(skip, 0))
                .limit(capped)
            )
        )
        .scalars()
        .all()
    )
    return [_po_dict(po) for po in rows], int(total)


def _require_status(po: PurchaseOrder, allowed: set[str]) -> None:
    if po.status not in allowed:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED,
            422,
            message=f"Invalid state '{po.status}' for this action.",
        )


async def submit(session: AsyncSession, *, actor: User, po: PurchaseOrder) -> PurchaseOrder:
    _require_status(po, {"draft"})
    po.status = "pending_approval"
    po.updated_by = actor.id
    await audit_service.record(
        session,
        AuditAction.PURCHASE_ORDER_SUBMITTED,
        actor=actor,
        branch_id=po.branch_id,
        entity_type="purchase_order",
        entity_id=po.id,
        metadata={"po_number": po.po_number, "status": po.status},
    )
    await session.commit()
    await session.refresh(po)
    return po


async def approve(session: AsyncSession, *, actor: User, po: PurchaseOrder) -> PurchaseOrder:
    _require_status(po, {"pending_approval"})
    po.status = "approved"
    po.approved_by = actor.id
    po.approved_at = dt.datetime.now(dt.UTC)
    po.updated_by = actor.id
    await audit_service.record(
        session,
        AuditAction.PURCHASE_ORDER_APPROVED,
        actor=actor,
        branch_id=po.branch_id,
        entity_type="purchase_order",
        entity_id=po.id,
        metadata={"po_number": po.po_number, "status": po.status},
    )
    await session.commit()
    await session.refresh(po)
    return po


async def cancel(session: AsyncSession, *, actor: User, po: PurchaseOrder) -> PurchaseOrder:
    _require_status(po, _CANCELLABLE)
    po.status = "cancelled"
    po.updated_by = actor.id
    await audit_service.record(
        session,
        AuditAction.PURCHASE_ORDER_CANCELLED,
        actor=actor,
        branch_id=po.branch_id,
        entity_type="purchase_order",
        entity_id=po.id,
        metadata={"po_number": po.po_number, "status": po.status},
    )
    await session.commit()
    await session.refresh(po)
    return po


def _receipt_fingerprint(po_id: uuid.UUID, receipts: list[ReceiptLineIn]) -> str:
    """Canonical SHA-256 fingerprint of a goods-in payload for idempotency checks."""
    canonical_lines = sorted(
        [
            {
                "purchase_item_id": str(line.purchase_item_id),
                "batch_number": line.batch_number.strip(),
                "expiry_date": line.expiry_date.isoformat(),
                "quantity": str(line.quantity.normalize()),
                "gtin": line.gtin.strip() if line.gtin else None,
                "serials": sorted(line.serials or []),
            }
            for line in receipts
        ],
        key=lambda row: (
            row["purchase_item_id"],
            row["batch_number"],
            row["expiry_date"],
            row["quantity"],
        ),
    )
    payload = {"purchase_order_id": str(po_id), "receipts": canonical_lines}
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


async def receive(
    session: AsyncSession,
    *,
    actor: User,
    po: PurchaseOrder,
    receipts: list[ReceiptLineIn],
    idempotency_key: str | None = None,
) -> tuple[PurchaseOrder, list[PurchaseItem]]:
    """Receive one or more lines against an approved PO — ONE atomic transaction.

    Each line creates a batch through the inventory receiving primitive
    (reference_type='purchase_order'); the PO status is recomputed from the
    per-line received quantities (received when every line is fully received).

    Receipt quantities and the PO's unit_cost are at the line's ordered
    packaging level (e.g. boxes); the batch is written in the SMALLEST unit:
    quantity = qty x factor, purchase_price = unit_cost / factor (mirrors the
    sale flow's conversion through catalog_service.smallest_unit_factor).

    Guards (F-BIZ-002):
    - `idempotency_key` is mandatory; repeating the same key with the same
      payload returns the PO as it stands without booking a second batch.
      Reusing a key with a DIFFERENT payload raises 409 SYNC_CONFLICT.
    - The PO row and its items are locked with `SELECT ... FOR UPDATE` inside
      the transaction before checking status or cumulative quantities, so
      concurrent requests (even with different keys) serialize and cannot
      exceed `qty_ordered`.
    """
    clean_key = (idempotency_key or "").strip()
    if len(clean_key) < 8:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED,
            422,
            message="idempotency_key is required (at least 8 characters).",
        )
    if not receipts:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="No receipt lines.")

    fingerprint = _receipt_fingerprint(po.id, receipts)

    # Serialize all mutations against this PO before reading status, keys, or qty_received.
    locked_po = (
        await session.execute(
            select(PurchaseOrder)
            .where(PurchaseOrder.id == po.id, PurchaseOrder.is_deleted.is_(False))
            .with_for_update()
        )
    ).scalar_one_or_none()
    if locked_po is None:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 404, message="Purchase order not found.")
    po = locked_po

    existing_key = (
        await session.execute(
            select(PurchaseReceiptKey).where(
                PurchaseReceiptKey.purchase_order_id == po.id,
                PurchaseReceiptKey.key == clean_key,
            )
        )
    ).scalar_one_or_none()
    if existing_key is not None:
        if existing_key.payload_hash != fingerprint:
            raise ApiError(
                ErrorCode.SYNC_CONFLICT,
                409,
                message="Idempotency key was already used for a different receipt.",
            )
        # Same receipt already applied: answer with the PO as it stands.
        return po, await get_items(session, po.id)

    _require_status(po, _OPEN_FOR_RECEIVE)

    locked_items = (
        (
            await session.execute(
                select(PurchaseItem)
                .where(
                    PurchaseItem.purchase_order_id == po.id,
                    PurchaseItem.is_deleted.is_(False),
                )
                .order_by(PurchaseItem.id)
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    items = {item.id: item for item in locked_items}

    # A request may name the same line twice; the cap is on the CUMULATIVE
    # received quantity, so aggregate the request first and check it once.
    requested: dict[uuid.UUID, Decimal] = {}
    for line in receipts:
        item = items.get(line.purchase_item_id)
        if item is None:
            raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Line is not on this PO.")
        if line.quantity <= 0:
            raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Quantity must be positive.")
        requested[item.id] = requested.get(item.id, Decimal("0")) + line.quantity

    for item_id, qty in requested.items():
        item = items[item_id]
        if item.qty_received + qty > item.qty_ordered:
            raise ApiError(
                ErrorCode.VALIDATION_FAILED,
                422,
                message=(
                    "Receiving more than was ordered: "
                    f"{item.qty_received} already received of {item.qty_ordered}, "
                    f"this receipt adds {qty}."
                ),
                details=[
                    {
                        "purchase_item_id": str(item_id),
                        "qty_ordered": str(item.qty_ordered),
                        "qty_received": str(item.qty_received),
                        "requested": str(qty),
                    }
                ],
            )

    # Claim the key BEFORE writing anything, inside a savepoint so a race on
    # the unique index falls through cleanly without aborting the outer tx.
    try:
        async with session.begin_nested():
            session.add(
                PurchaseReceiptKey(
                    purchase_order_id=po.id,
                    key=clean_key,
                    payload_hash=fingerprint,
                    created_by=actor.id,
                )
            )
            await session.flush()
    except IntegrityError as exc:
        existing_after = (
            await session.execute(
                select(PurchaseReceiptKey).where(
                    PurchaseReceiptKey.purchase_order_id == po.id,
                    PurchaseReceiptKey.key == clean_key,
                )
            )
        ).scalar_one_or_none()
        if existing_after is not None and existing_after.payload_hash != fingerprint:
            raise ApiError(
                ErrorCode.SYNC_CONFLICT,
                409,
                message="Idempotency key was already used for a different receipt.",
            ) from exc
        return po, await get_items(session, po.id)

    for line in receipts:
        item = items[line.purchase_item_id]
        pkg = (
            await session.execute(
                select(MedicationPackaging).where(
                    MedicationPackaging.id == item.packaging_id,
                    MedicationPackaging.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if pkg is None:
            # Soft-deleted between PO creation and receiving — no conversion
            # basis. A clean 422 (not a 500); the atomic transaction rolls back.
            raise ApiError(
                ErrorCode.VALIDATION_FAILED,
                422,
                message="Packaging level of this line is no longer available.",
            )
        factor = await catalog_service.smallest_unit_factor(session, item.medication_id, pkg.level)
        await inventory_service.receive_batch(
            session,
            actor=actor,
            branch_id=po.branch_id,
            medication_id=item.medication_id,
            batch_number=line.batch_number,
            expiry_date=line.expiry_date,
            quantity=(line.quantity * factor).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP),
            purchase_price=(item.unit_cost / factor).quantize(
                inventory_service.PURCHASE_PRICE_QUANT
            , rounding=ROUND_HALF_UP),
            supplier_id=po.supplier_id,
            reference_type="purchase_order",
            reference_id=po.id,
            gtin=line.gtin,
            serials=line.serials,
        )
        item.qty_received = item.qty_received + line.quantity

    fully = all(item.qty_received >= item.qty_ordered for item in items.values())
    po.status = "received" if fully else "partially_received"
    po.updated_by = actor.id
    await audit_service.record(
        session,
        AuditAction.PURCHASE_ORDER_RECEIVED,
        actor=actor,
        branch_id=po.branch_id,
        entity_type="purchase_order",
        entity_id=po.id,
        metadata={
            "po_number": po.po_number,
            "lines": len(receipts),
            "status": po.status,
        },
    )
    await session.commit()
    await session.refresh(po)
    return po, await get_items(session, po.id)
