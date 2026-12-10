"""Park / hold a sale (WAVE 2 / B18) — "تعليق البيع".

An interrupted counter is normal: the customer goes back for the rest of the
list, a card does not read, someone asks for a price on something else. The cart
has to wait somewhere that is not the cashier's memory.

Parking books NOTHING. No stock is reserved, no money moves, no invoice exists —
so a parked cart can never make the drawer or the Z report disagree with reality,
and an item sold from the shelf while a cart was parked simply fails at resume
time with the ordinary stock error. The cart is stored exactly as the POS built
it, so resuming is "give me that cart back", not a re-entry.

Lifecycle: parked -> resumed (taken back to the counter, optionally linked to the
invoice it became) or parked -> cancelled (abandoned). Rows are never deleted,
and every transition is audited (parked_sale.parked / .resumed / .cancelled).
"""

import datetime as dt
import uuid
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.audit import AuditAction
from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import Invoice, ParkedSale, User
from pharmaos_api.services import audit_service, cashier_service

MAX_LINES = 200
MAX_LABEL = 120


def _validated_cart(cart: object) -> tuple[dict[str, object], int]:
    """The cart as the POS built it, or E-PRK-002 (nothing is stored half-checked)."""
    if not isinstance(cart, dict):
        raise ApiError(ErrorCode.PARKED_SALE_EMPTY, 422)
    lines = cart.get("lines")
    if not isinstance(lines, list) or not lines:
        raise ApiError(ErrorCode.PARKED_SALE_EMPTY, 422)
    if len(lines) > MAX_LINES:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED, 422, message="Too many lines to park in one cart."
        )
    for line in lines:
        if not isinstance(line, dict):
            raise ApiError(ErrorCode.PARKED_SALE_EMPTY, 422)
        quantity = line.get("quantity")
        try:
            parsed = Decimal(str(quantity))
        except (InvalidOperation, TypeError, ValueError):
            raise ApiError(
                ErrorCode.PARKED_SALE_EMPTY,
                422,
                message="Every parked line needs a quantity.",
            ) from None
        if parsed <= 0:
            raise ApiError(
                ErrorCode.PARKED_SALE_EMPTY,
                422,
                message="Every parked line needs a positive quantity.",
            )
    return cart, len(lines)


def parked_json(row: ParkedSale) -> dict[str, object]:
    return {
        "id": str(row.id),
        "branch_id": str(row.branch_id),
        "status": row.status,
        "label": row.label,
        "customer_id": str(row.customer_id) if row.customer_id else None,
        "cart": row.cart,
        "line_count": row.line_count,
        "expected_total": str(row.expected_total) if row.expected_total is not None else None,
        "currency_code": row.currency_code,
        "parked_at": row.parked_at.isoformat(),
        "resumed_at": row.resumed_at.isoformat() if row.resumed_at else None,
        "cancelled_at": row.cancelled_at.isoformat() if row.cancelled_at else None,
        "resumed_invoice_id": str(row.resumed_invoice_id) if row.resumed_invoice_id else None,
        "created_by": str(row.created_by) if row.created_by else None,
    }


async def _get(
    session: AsyncSession, *, parked_id: uuid.UUID, branch_id: uuid.UUID | None
) -> ParkedSale:
    conditions = [ParkedSale.id == parked_id, ParkedSale.is_deleted.is_(False)]
    if branch_id is not None:
        conditions.append(ParkedSale.branch_id == branch_id)
    row = (await session.execute(select(ParkedSale).where(*conditions))).scalar_one_or_none()
    if row is None:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 404, message="Parked sale not found.")
    return row


async def park(
    session: AsyncSession,
    *,
    actor: User,
    branch_id: uuid.UUID,
    cart: dict[str, object],
    label: str | None = None,
    customer_id: uuid.UUID | None = None,
    expected_total: Decimal | None = None,
    currency_code: str | None = None,
) -> ParkedSale:
    """Hold a cart. Books nothing — see the module docstring."""
    stored_cart, line_count = _validated_cart(cart)
    clean_label = (label or "").strip() or None
    if clean_label is not None and len(clean_label) > MAX_LABEL:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Label is too long.")
    if expected_total is not None:
        expected_total = Decimal(expected_total).quantize(Decimal("0.01"))
        if expected_total < 0:
            raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Negative total.")
    if currency_code is not None and len(currency_code) != 3:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Invalid currency code.")

    open_session = await cashier_service.get_open_session(
        session, branch_id=branch_id, cashier_id=actor.id
    )
    row = ParkedSale(
        branch_id=branch_id,
        cash_session_id=open_session.id if open_session is not None else None,
        customer_id=customer_id,
        label=clean_label,
        cart=stored_cart,
        line_count=line_count,
        expected_total=expected_total,
        currency_code=currency_code,
        status="parked",
        parked_at=dt.datetime.now(dt.UTC),
        created_by=actor.id,
    )
    session.add(row)
    await session.flush()
    await audit_service.record(
        session,
        AuditAction.PARKED_SALE_CREATED,
        actor=actor,
        branch_id=branch_id,
        entity_type="parked_sale",
        entity_id=row.id,
        metadata={
            "line_count": line_count,
            "label": clean_label,
            "expected_total": str(expected_total) if expected_total is not None else None,
            "customer_id": str(customer_id) if customer_id else None,
        },
    )
    await session.commit()
    await session.refresh(row)
    return row


async def list_parked(
    session: AsyncSession, *, branch_id: uuid.UUID, status: str = "parked", limit: int = 100
) -> list[dict[str, object]]:
    """The branch's parked carts, newest first (default: only the open ones)."""
    conditions = [ParkedSale.branch_id == branch_id, ParkedSale.is_deleted.is_(False)]
    if status != "all":
        conditions.append(ParkedSale.status == status)
    rows = (
        (
            await session.execute(
                select(ParkedSale)
                .where(*conditions)
                .order_by(ParkedSale.parked_at.desc())
                .limit(max(1, min(limit, 200)))
            )
        )
        .scalars()
        .all()
    )
    return [parked_json(row) for row in rows]


async def get_parked(
    session: AsyncSession, *, parked_id: uuid.UUID, branch_id: uuid.UUID
) -> dict[str, object]:
    return parked_json(await _get(session, parked_id=parked_id, branch_id=branch_id))


async def resume(
    session: AsyncSession,
    *,
    actor: User,
    parked_id: uuid.UUID,
    branch_id: uuid.UUID,
    invoice_id: uuid.UUID | None = None,
) -> dict[str, object]:
    """Take a parked cart back to the counter (optionally linking the invoice it became).

    Resuming does not create the sale: the POS re-submits the cart through
    /pos/sale with its own idempotency key, then closes the loop with the invoice
    id. A resumed cart that never becomes a sale stays visible in the history
    (status resumed) instead of silently disappearing.
    """
    row = await _get(session, parked_id=parked_id, branch_id=branch_id)
    if row.status != "parked":
        raise ApiError(ErrorCode.PARKED_SALE_NOT_OPEN, 409)
    if invoice_id is not None:
        invoice = (
            await session.execute(
                select(Invoice).where(
                    Invoice.id == invoice_id,
                    Invoice.branch_id == branch_id,
                    Invoice.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if invoice is None:
            raise ApiError(ErrorCode.VALIDATION_FAILED, 404, message="Invoice not found.")
        if invoice.status != "completed":
            raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Invoice is not completed.")
        row.resumed_invoice_id = invoice.id
    row.status = "resumed"
    row.resumed_at = dt.datetime.now(dt.UTC)
    row.updated_by = actor.id
    await audit_service.record(
        session,
        AuditAction.PARKED_SALE_RESUMED,
        actor=actor,
        branch_id=branch_id,
        entity_type="parked_sale",
        entity_id=row.id,
        metadata={
            "line_count": row.line_count,
            "invoice_id": str(row.resumed_invoice_id) if row.resumed_invoice_id else None,
        },
    )
    await session.commit()
    await session.refresh(row)
    return parked_json(row)


async def cancel(
    session: AsyncSession,
    *,
    actor: User,
    parked_id: uuid.UUID,
    branch_id: uuid.UUID,
    reason: str | None = None,
) -> dict[str, object]:
    """Abandon a parked cart (it is history afterwards, never deleted)."""
    row = await _get(session, parked_id=parked_id, branch_id=branch_id)
    if row.status != "parked":
        raise ApiError(ErrorCode.PARKED_SALE_NOT_OPEN, 409)
    clean_reason = (reason or "").strip() or None
    row.status = "cancelled"
    row.cancelled_at = dt.datetime.now(dt.UTC)
    row.updated_by = actor.id
    await audit_service.record(
        session,
        AuditAction.PARKED_SALE_CANCELLED,
        actor=actor,
        branch_id=branch_id,
        entity_type="parked_sale",
        entity_id=row.id,
        metadata={"line_count": row.line_count, "reason": clean_reason},
    )
    await session.commit()
    await session.refresh(row)
    return parked_json(row)
