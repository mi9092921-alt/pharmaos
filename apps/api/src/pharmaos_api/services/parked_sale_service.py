"""Park / hold a sale (WAVE 2 / B18) — "تعليق البيع".

An interrupted counter is normal: the customer goes back for the rest of the
list, a card does not read, someone asks for a price on something else. The cart
has to wait somewhere that is not the cashier's memory.

Parking books NOTHING. No stock is reserved, no money moves, no invoice exists —
so a parked cart can never make the drawer or the Z report disagree with reality,
and an item sold from the shelf while a cart was parked simply fails at resume
time with the ordinary stock error. The cart is stored exactly as the POS built
it, so resuming is "give me that cart back", not a re-entry.

Lifecycle: parked -> resumed (CLAIMED by a till, optionally linked to the invoice
it became), resumed -> parked (requeued: a claim nobody finished) or
parked -> cancelled (abandoned). Rows are never deleted, and every transition is
audited (parked_sale.parked / .resumed / .requeued / .cancelled).

The claim happens at RESUME, not at sale completion: the POS restores the cart
client-side and only called resume when the sale finished, so two tills could
pull the same cart and ring it twice. A double-sold held cart is a money defect;
an abandoned resume is only an annoyance — hence the claim at resume, the
same-actor idempotent re-resume (a reloaded tab must not lose the cart) and the
requeue that releases a claim nobody finished.
"""

import datetime as dt
import uuid
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any
from typing import cast as t_cast

from sqlalchemy import CursorResult, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.audit import AuditAction
from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import Invoice, ParkedSale, Role, User
from pharmaos_api.services import audit_service, cashier_service


def _affected(result: Any) -> int:
    """Rows the UPDATE touched.

    session.execute() is typed as Result[Any], but a DML statement always
    returns a CursorResult — that is where rowcount lives. Same idiom as
    shortage_service, kept local so the four claim paths read plainly."""
    return int(t_cast(CursorResult[Any], result).rowcount or 0)


MAX_LINES = 200
MAX_LABEL = 120

#: Roles that may release a cart another till claimed (the manager tier).
_MANAGER_ROLES = frozenset({"super_admin", "branch_manager"})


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
        "resumed_by": str(row.resumed_by) if row.resumed_by else None,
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
        expected_total = Decimal(expected_total).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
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


async def _is_manager(session: AsyncSession, actor: User) -> bool:
    code = (
        await session.execute(select(Role.code).where(Role.id == actor.role_id))
    ).scalar_one_or_none()
    return code in _MANAGER_ROLES


async def _invoice_for_link(
    session: AsyncSession, *, invoice_id: uuid.UUID, branch_id: uuid.UUID
) -> Invoice:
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
    return invoice


async def _link_invoice(
    session: AsyncSession,
    *,
    actor: User,
    row: ParkedSale,
    invoice_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> bool:
    """Attach the invoice the cart became, on the row THIS actor claimed (no commit)."""
    linked = await session.execute(
        update(ParkedSale)
        .where(
            ParkedSale.id == row.id,
            ParkedSale.status == "resumed",
            ParkedSale.resumed_by == actor.id,
            ParkedSale.resumed_invoice_id.is_(None),
        )
        .values(resumed_invoice_id=invoice_id, updated_by=actor.id)
        .execution_options(synchronize_session=False)
    )
    if _affected(linked) != 1:
        return False
    await audit_service.record(
        session,
        AuditAction.PARKED_SALE_RESUMED,
        actor=actor,
        branch_id=branch_id,
        entity_type="parked_sale",
        entity_id=row.id,
        metadata={
            "line_count": row.line_count,
            "invoice_id": str(invoice_id),
            "linked": True,
        },
    )
    return True


async def resume(
    session: AsyncSession,
    *,
    actor: User,
    parked_id: uuid.UUID,
    branch_id: uuid.UUID,
    invoice_id: uuid.UUID | None = None,
) -> dict[str, object]:
    """CLAIM a parked cart for this counter (optionally linking the invoice it became).

    The claim is the whole point: the POS restores the cart client-side, so two
    tills could otherwise both pull the same cart and ring it. `UPDATE ... WHERE
    status = 'parked'` makes the database the arbiter — exactly one caller wins
    and every other till is refused with E-PRK-001.

    Re-resuming is idempotent for the SAME actor while the cart has not become an
    invoice yet: a reloaded tab, a lost response or a double tap must hand the
    cart back instead of stranding it. That is also the completion path the POS
    uses — it re-sends the resume with `invoice_id` once the sale is rung, and
    the invoice is linked on the row the actor claimed. A cart that is resumed
    by someone else, or already carries an invoice, is 409 for everybody.
    """
    row = await _get(session, parked_id=parked_id, branch_id=branch_id)

    claimed = await session.execute(
        update(ParkedSale)
        .where(
            ParkedSale.id == row.id,
            ParkedSale.status == "parked",
            ParkedSale.is_deleted.is_(False),
        )
        .values(
            status="resumed",
            resumed_at=dt.datetime.now(dt.UTC),
            resumed_by=actor.id,
            updated_by=actor.id,
        )
        .execution_options(synchronize_session=False)
    )
    if _affected(claimed) == 1:
        if invoice_id is not None:
            # Validate before the link: an unknown or unfinished invoice rolls the
            # whole claim back (the cart stays parked, nothing is half-linked).
            await _invoice_for_link(session, invoice_id=invoice_id, branch_id=branch_id)
            await _link_invoice(
                session, actor=actor, row=row, invoice_id=invoice_id, branch_id=branch_id
            )
        await audit_service.record(
            session,
            AuditAction.PARKED_SALE_RESUMED,
            actor=actor,
            branch_id=branch_id,
            entity_type="parked_sale",
            entity_id=row.id,
            metadata={
                "line_count": row.line_count,
                "invoice_id": str(invoice_id) if invoice_id else None,
            },
        )
        await session.commit()
        await session.refresh(row)
        return parked_json(row)

    # Rowcount 0: the cart is no longer parked. Only the actor who claimed it,
    # on a cart that has not become an invoice yet, may take it back.
    await session.refresh(row)
    if row.status == "resumed" and row.resumed_by == actor.id and row.resumed_invoice_id is None:
        if invoice_id is not None:
            await _invoice_for_link(session, invoice_id=invoice_id, branch_id=branch_id)
            if not await _link_invoice(
                session, actor=actor, row=row, invoice_id=invoice_id, branch_id=branch_id
            ):
                raise ApiError(ErrorCode.PARKED_SALE_NOT_OPEN, 409)
        await session.commit()
        await session.refresh(row)
        return parked_json(row)
    raise ApiError(ErrorCode.PARKED_SALE_NOT_OPEN, 409)


async def requeue(
    session: AsyncSession,
    *,
    actor: User,
    parked_id: uuid.UUID,
    branch_id: uuid.UUID,
    reason: str | None = None,
) -> dict[str, object]:
    """Put a claimed cart back in the queue (resumed -> parked).

    A resume claims the cart; if that till never finishes (the cashier walked
    away, the terminal died, the customer left to fetch the rest of the list),
    the cart must not be stranded. The till that claimed it, or a manager, can
    release it: the status goes back to 'parked' and resumed_at/resumed_by are
    cleared — the lifecycle CHECK constraint requires them empty while parked.
    A cart that already became an invoice is history: refused, not reopened.
    """
    row = await _get(session, parked_id=parked_id, branch_id=branch_id)
    if row.status != "resumed":
        raise ApiError(ErrorCode.PARKED_SALE_NOT_OPEN, 409)
    if row.resumed_invoice_id is not None:
        raise ApiError(ErrorCode.PARKED_SALE_NOT_OPEN, 409)
    if row.resumed_by != actor.id and not await _is_manager(session, actor):
        raise ApiError(
            ErrorCode.PERMISSION_DENIED,
            403,
            message="Only the till that resumed this cart, or a manager, can requeue it.",
        )
    clean_reason = (reason or "").strip() or None
    released = await session.execute(
        update(ParkedSale)
        .where(
            ParkedSale.id == row.id,
            ParkedSale.status == "resumed",
            ParkedSale.resumed_invoice_id.is_(None),
        )
        .values(
            status="parked",
            resumed_at=None,
            resumed_by=None,
            updated_by=actor.id,
        )
        .execution_options(synchronize_session=False)
    )
    if _affected(released) == 0:
        raise ApiError(ErrorCode.PARKED_SALE_NOT_OPEN, 409)
    await audit_service.record(
        session,
        AuditAction.PARKED_SALE_REQUEUED,
        actor=actor,
        branch_id=branch_id,
        entity_type="parked_sale",
        entity_id=row.id,
        metadata={"line_count": row.line_count, "reason": clean_reason},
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
    """Abandon a parked cart (it is history afterwards, never deleted).

    Same conditional UPDATE as resume: a cart can be cancelled exactly once, so
    two terminals cancelling at the same moment cannot both answer 200.
    """
    row = await _get(session, parked_id=parked_id, branch_id=branch_id)
    if row.status != "parked":
        raise ApiError(ErrorCode.PARKED_SALE_NOT_OPEN, 409)
    clean_reason = (reason or "").strip() or None
    cancelled = await session.execute(
        update(ParkedSale)
        .where(ParkedSale.id == row.id, ParkedSale.status == "parked")
        .values(
            status="cancelled",
            cancelled_at=dt.datetime.now(dt.UTC),
            updated_by=actor.id,
        )
        .execution_options(synchronize_session=False)
    )
    if _affected(cancelled) == 0:
        raise ApiError(ErrorCode.PARKED_SALE_NOT_OPEN, 409)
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
