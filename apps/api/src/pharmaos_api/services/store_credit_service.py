"""Customer store credit — issue on return, spend as a sale tender (WAVE 2 / D-04).

`customer_store_credit_entries` is the truth (signed, append-only, DB-trigger
protected); the balance is SUM(amount) and is never stored. Money-ledger
reconciliation stays in `payments`: a refund booked as `store_credit` (negative
row) is the issue, a sale's `store_credit` tender line (positive row) is the
spend — neither moves the drawer or the card terminal.

Writers are NO-COMMIT: sales and returns own their transaction so credit,
payments and the document persist or roll back together.
"""

import uuid
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.audit import AuditAction
from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import CustomerStoreCreditEntry, Invoice, User
from pharmaos_api.services import audit_service, receivables_service

_CENT = Decimal("0.01")
_ZERO = Decimal("0.00")


def _q2(value: Decimal) -> Decimal:
    return value.quantize(_CENT, rounding=ROUND_HALF_UP)


async def balance(session: AsyncSession, customer_id: uuid.UUID) -> Decimal:
    total = (
        await session.execute(
            select(func.coalesce(func.sum(CustomerStoreCreditEntry.amount), 0)).where(
                CustomerStoreCreditEntry.customer_id == customer_id,
                CustomerStoreCreditEntry.is_deleted.is_(False),
            )
        )
    ).scalar_one()
    return _q2(Decimal(total))


async def issue_for_return(
    session: AsyncSession,
    *,
    actor: User,
    invoice: Invoice,
    return_id: uuid.UUID,
    branch_id: uuid.UUID,
    amount: Decimal,
) -> None:
    """Credit the customer for a return refunded as store credit (NO commit).
    A credit without an owner would be money that vanishes, so the original sale
    must have a customer."""
    if invoice.customer_id is None:
        raise ApiError(ErrorCode.STORE_CREDIT_CUSTOMER_REQUIRED, 422)
    await receivables_service.lock_customer(session, invoice.customer_id)
    session.add(
        CustomerStoreCreditEntry(
            branch_id=branch_id,
            customer_id=invoice.customer_id,
            entry_type="issue",
            amount=_q2(amount),
            return_id=return_id,
            created_by=actor.id,
        )
    )
    await session.flush()
    await audit_service.record(
        session,
        AuditAction.STORE_CREDIT_ISSUED,
        actor=actor,
        branch_id=branch_id,
        entity_type="return",
        entity_id=return_id,
        metadata={"customer_id": str(invoice.customer_id), "amount": str(_q2(amount))},
    )


async def spend_on_sale(
    session: AsyncSession,
    *,
    actor: User,
    customer_id: uuid.UUID | None,
    branch_id: uuid.UUID,
    invoice: Invoice,
    amount: Decimal,
) -> None:
    """Spend store credit as a sale tender (NO commit); needs a customer and
    enough balance (checked under the customer row lock)."""
    if customer_id is None:
        raise ApiError(ErrorCode.STORE_CREDIT_CUSTOMER_REQUIRED, 422)
    await receivables_service.lock_customer(session, customer_id)
    available = await balance(session, customer_id)
    if amount > available:
        raise ApiError(
            ErrorCode.STORE_CREDIT_INSUFFICIENT, 422, details={"available": str(available)}
        )
    session.add(
        CustomerStoreCreditEntry(
            branch_id=branch_id,
            customer_id=customer_id,
            entry_type="spend",
            amount=-_q2(amount),
            invoice_id=invoice.id,
            created_by=actor.id,
        )
    )
    await session.flush()
    await audit_service.record(
        session,
        AuditAction.STORE_CREDIT_SPENT,
        actor=actor,
        branch_id=branch_id,
        entity_type="invoice",
        entity_id=invoice.id,
        metadata={
            "customer_id": str(customer_id),
            "amount": str(_q2(amount)),
            "balance_after": str(available - _q2(amount)),
        },
    )


async def statement(
    session: AsyncSession, *, customer_id: uuid.UUID, limit: int = 50
) -> dict[str, Any]:
    capped = min(max(limit, 1), receivables_service.MAX_PAGE_SIZE)
    rows = (
        (
            await session.execute(
                select(CustomerStoreCreditEntry)
                .where(
                    CustomerStoreCreditEntry.customer_id == customer_id,
                    CustomerStoreCreditEntry.is_deleted.is_(False),
                )
                .order_by(
                    CustomerStoreCreditEntry.created_at.desc(), CustomerStoreCreditEntry.id.desc()
                )
                .limit(capped)
            )
        )
        .scalars()
        .all()
    )
    return {
        "customer_id": str(customer_id),
        "balance": str(await balance(session, customer_id)),
        "entries": [
            {
                "id": str(e.id),
                "entry_type": e.entry_type,
                "amount": str(e.amount),
                "invoice_id": str(e.invoice_id) if e.invoice_id else None,
                "return_id": str(e.return_id) if e.return_id else None,
                "created_at": e.created_at.isoformat(),
            }
            for e in rows
        ],
    }
