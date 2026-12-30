"""Customer receivables — credit sales, collections, return relief (WAVE 2 / D-03).

`customer_ledger_entries` is the truth (signed, append-only, DB-trigger
protected): + credit_sale, - collection, - return_relief. A customer's balance
is SUM(amount) and is never stored, so it cannot drift.

Money still reconciles through the `payments` ledger:
  * a credit sale books a `credit` tender line (the part left on account);
  * a collection books the cash/card actually received (drawer + Z-report see it);
  * a return of a credit sale first cancels debt (a `credit` refund line) and
    only the rest is paid back as cash/card — a shop must never pay out money it
    never took.

Writers here are NO-COMMIT except `collect` (its own use case); sales and returns
own their transaction so debt, payments and invoice persist or roll back together.
This is a customer sub-ledger, not a general ledger (CLAUDE.md Non-Goals).
"""

import uuid
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.audit import AuditAction
from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import (
    Customer,
    CustomerBranch,
    CustomerLedgerEntry,
    Invoice,
    User,
)
from pharmaos_api.services import audit_service, cashier_service, payment_service

_CENT = Decimal("0.01")
_ZERO = Decimal("0.00")
COLLECTION_METHODS = ("cash", "card")
MAX_PAGE_SIZE = 100


def _q2(value: Decimal) -> Decimal:
    return value.quantize(_CENT, rounding=ROUND_HALF_UP)


async def lock_customer(session: AsyncSession, customer_id: uuid.UUID) -> Customer:
    """Row-lock the customer so concurrent credit sales / collections serialise
    (the credit-limit check reads the balance after this lock)."""
    customer = (
        await session.execute(
            select(Customer)
            .where(Customer.id == customer_id, Customer.is_deleted.is_(False))
            .with_for_update()
        )
    ).scalar_one_or_none()
    if customer is None:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Unknown customer.")
    return customer


async def balance(session: AsyncSession, customer_id: uuid.UUID) -> Decimal:
    """What the customer owes now (never negative in normal flows)."""
    total = (
        await session.execute(
            select(func.coalesce(func.sum(CustomerLedgerEntry.amount), 0)).where(
                CustomerLedgerEntry.customer_id == customer_id,
                CustomerLedgerEntry.is_deleted.is_(False),
            )
        )
    ).scalar_one()
    return _q2(Decimal(total))


async def _authorize_customer_branch(
    session: AsyncSession, actor: User, customer_id: uuid.UUID, branch_id: uuid.UUID
) -> None:
    """Service-level scope (the CLI/desktop never pass the HTTP guard)."""
    if actor.role is not None and actor.role.code == "super_admin":
        return
    member = (
        await session.execute(
            select(CustomerBranch.id).where(
                CustomerBranch.customer_id == customer_id,
                CustomerBranch.branch_id == branch_id,
                CustomerBranch.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    if member is None:
        raise ApiError(ErrorCode.PERMISSION_DENIED, 403)


async def book_credit_sale(
    session: AsyncSession,
    *,
    actor: User,
    customer_id: uuid.UUID | None,
    branch_id: uuid.UUID,
    invoice: Invoice,
    amount: Decimal,
) -> CustomerLedgerEntry:
    """Validate the credit rules and append the debt (NO commit).

    Rules: a customer is required; the customer must have a credit limit set
    (NULL = credit not allowed); balance + amount must not exceed the limit."""
    if customer_id is None:
        raise ApiError(ErrorCode.CREDIT_CUSTOMER_REQUIRED, 422)
    customer = await lock_customer(session, customer_id)
    if customer.credit_limit is None or not customer.is_active:
        raise ApiError(ErrorCode.CREDIT_NOT_ALLOWED, 422)
    owed = await balance(session, customer_id)
    if owed + amount > customer.credit_limit:
        raise ApiError(
            ErrorCode.CREDIT_LIMIT_EXCEEDED,
            422,
            details={
                "balance": str(owed),
                "limit": str(customer.credit_limit),
                "available": str(max(_ZERO, customer.credit_limit - owed)),
            },
        )
    entry = CustomerLedgerEntry(
        branch_id=branch_id,
        customer_id=customer_id,
        entry_type="credit_sale",
        amount=_q2(amount),
        invoice_id=invoice.id,
        cash_session_id=invoice.cash_session_id,
        created_by=actor.id,
    )
    session.add(entry)
    await session.flush()
    await audit_service.record(
        session,
        AuditAction.CREDIT_SALE_BOOKED,
        actor=actor,
        branch_id=branch_id,
        entity_type="invoice",
        entity_id=invoice.id,
        metadata={
            "customer_id": str(customer_id),
            "amount": str(_q2(amount)),
            "balance_after": str(owed + _q2(amount)),
        },
    )
    return entry


async def credit_charged_on_invoice(session: AsyncSession, invoice_id: uuid.UUID) -> Decimal:
    """Debt still attributable to an invoice: credit tendered minus relief already
    given by earlier returns (collections are customer-level, not per invoice)."""
    total = (
        await session.execute(
            select(func.coalesce(func.sum(CustomerLedgerEntry.amount), 0)).where(
                CustomerLedgerEntry.invoice_id == invoice_id,
                CustomerLedgerEntry.entry_type.in_(("credit_sale", "return_relief")),
                CustomerLedgerEntry.is_deleted.is_(False),
            )
        )
    ).scalar_one()
    return max(_ZERO, _q2(Decimal(total)))


async def relief_for_return(
    session: AsyncSession,
    *,
    actor: User,
    invoice: Invoice,
    return_id: uuid.UUID,
    branch_id: uuid.UUID,
    refund_total: Decimal,
    cash_session_id: uuid.UUID | None,
) -> Decimal:
    """Cancel debt for a return of a credit sale (NO commit); returns the relief.

    relief = min(refund, debt left on this invoice, the customer's current
    balance). The relief is booked as a negative ledger entry and a negative
    `credit` payment line; the caller pays only `refund - relief` as cash/card.
    Returns 0 for invoices without credit or customers who already settled."""
    if invoice.customer_id is None:
        return _ZERO
    on_invoice = await credit_charged_on_invoice(session, invoice.id)
    if on_invoice <= 0:
        return _ZERO
    await lock_customer(session, invoice.customer_id)
    owed = await balance(session, invoice.customer_id)
    relief = _q2(min(refund_total, on_invoice, max(_ZERO, owed)))
    if relief <= 0:
        return _ZERO
    entry = CustomerLedgerEntry(
        branch_id=branch_id,
        customer_id=invoice.customer_id,
        entry_type="return_relief",
        amount=-relief,
        invoice_id=invoice.id,
        return_id=return_id,
        cash_session_id=cash_session_id,
        created_by=actor.id,
    )
    session.add(entry)
    await session.flush()
    await payment_service.record(
        session,
        actor=actor,
        branch_id=branch_id,
        amount=-relief,
        method="credit",
        return_id=return_id,
        cash_session_id=cash_session_id,
    )
    return relief


async def collect(
    session: AsyncSession,
    *,
    actor: User,
    customer_id: uuid.UUID,
    branch_id: uuid.UUID,
    amount: Decimal,
    method: str,
    note: str | None = None,
) -> dict[str, Any]:
    """Receive money against a customer's debt (commits). Over-collection is
    refused — there is no customer credit balance in this slice (store credit
    is a later part), so a payment above the balance would be money with no
    owner."""
    if method not in COLLECTION_METHODS:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Invalid collection method.")
    amount = _q2(amount)
    if amount <= 0:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Amount must be positive.")
    await _authorize_customer_branch(session, actor, customer_id, branch_id)
    await lock_customer(session, customer_id)
    owed = await balance(session, customer_id)
    if amount > owed:
        raise ApiError(ErrorCode.COLLECTION_EXCEEDS_BALANCE, 422, details={"balance": str(owed)})
    open_session = await cashier_service.get_open_session(
        session, branch_id=branch_id, cashier_id=actor.id
    )
    entry = CustomerLedgerEntry(
        branch_id=branch_id,
        customer_id=customer_id,
        entry_type="collection",
        amount=-amount,
        cash_session_id=open_session.id if open_session is not None else None,
        method=method,
        note=(note.strip()[:200] if note and note.strip() else None),
        created_by=actor.id,
    )
    session.add(entry)
    await session.flush()
    payment = await payment_service.record(
        session,
        actor=actor,
        branch_id=branch_id,
        amount=amount,
        method=method,
        cash_session_id=entry.cash_session_id,
    )
    payment.ledger_entry_id = entry.id
    await audit_service.record(
        session,
        AuditAction.RECEIVABLE_COLLECTED,
        actor=actor,
        branch_id=branch_id,
        entity_type="customer",
        entity_id=customer_id,
        metadata={"amount": str(amount), "method": method, "balance_after": str(owed - amount)},
    )
    await session.commit()
    return {
        "entry_id": str(entry.id),
        "customer_id": str(customer_id),
        "amount": str(amount),
        "method": method,
        "balance": str(owed - amount),
        "cash_session_id": str(entry.cash_session_id) if entry.cash_session_id else None,
    }


async def set_credit_limit(
    session: AsyncSession,
    *,
    actor: User,
    customer_id: uuid.UUID,
    limit: Decimal | None,
) -> dict[str, Any]:
    """Set/clear the credit limit (commits). Lowering it below the current
    balance is allowed (it only blocks NEW credit); clearing it (None) stops new
    credit but never erases existing debt."""
    if limit is not None:
        limit = _q2(limit)
        if limit < 0:
            raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Limit cannot be negative.")
    customer = await lock_customer(session, customer_id)
    previous = customer.credit_limit
    customer.credit_limit = limit
    customer.updated_by = actor.id
    await audit_service.record(
        session,
        AuditAction.CUSTOMER_CREDIT_LIMIT_CHANGED,
        actor=actor,
        branch_id=None,
        entity_type="customer",
        entity_id=customer_id,
        metadata={
            "previous": str(previous) if previous is not None else None,
            "new": str(limit) if limit is not None else None,
        },
    )
    await session.commit()
    return {
        "customer_id": str(customer_id),
        "credit_limit": str(limit) if limit is not None else None,
        "balance": str(await balance(session, customer_id)),
    }


async def statement(
    session: AsyncSession, *, customer_id: uuid.UUID, skip: int = 0, limit: int = 50
) -> dict[str, Any]:
    """Customer account: balance, limit and the ledger entries (newest first)."""
    customer = (
        await session.execute(
            select(Customer).where(Customer.id == customer_id, Customer.is_deleted.is_(False))
        )
    ).scalar_one_or_none()
    if customer is None:
        raise ApiError(ErrorCode.NOT_FOUND, 404)
    capped = min(max(limit, 1), MAX_PAGE_SIZE)
    where = (
        CustomerLedgerEntry.customer_id == customer_id,
        CustomerLedgerEntry.is_deleted.is_(False),
    )
    total = (
        await session.execute(select(func.count()).select_from(CustomerLedgerEntry).where(*where))
    ).scalar_one()
    rows = (
        (
            await session.execute(
                select(CustomerLedgerEntry)
                .where(*where)
                .order_by(CustomerLedgerEntry.created_at.desc(), CustomerLedgerEntry.id.desc())
                .offset(max(skip, 0))
                .limit(capped)
            )
        )
        .scalars()
        .all()
    )
    return {
        "customer_id": str(customer.id),
        "name": customer.name,
        "credit_limit": str(customer.credit_limit) if customer.credit_limit is not None else None,
        "balance": str(await balance(session, customer_id)),
        "total": int(total),
        "entries": [
            {
                "id": str(e.id),
                "entry_type": e.entry_type,
                "amount": str(e.amount),
                "invoice_id": str(e.invoice_id) if e.invoice_id else None,
                "return_id": str(e.return_id) if e.return_id else None,
                "method": e.method,
                "note": e.note,
                "created_at": e.created_at.isoformat(),
            }
            for e in rows
        ],
    }


async def debtors(
    session: AsyncSession, *, branch_id: uuid.UUID, skip: int = 0, limit: int = 50
) -> dict[str, Any]:
    """Customers of the branch who owe money, largest debt first."""
    capped = min(max(limit, 1), MAX_PAGE_SIZE)
    bal = func.coalesce(func.sum(CustomerLedgerEntry.amount), 0).label("balance")
    base = (
        select(Customer.id, Customer.name, Customer.phone, Customer.credit_limit, bal)
        .join(CustomerLedgerEntry, CustomerLedgerEntry.customer_id == Customer.id)
        .join(
            CustomerBranch,
            (CustomerBranch.customer_id == Customer.id)
            & (CustomerBranch.branch_id == branch_id)
            & (CustomerBranch.is_deleted.is_(False)),
        )
        .where(Customer.is_deleted.is_(False), CustomerLedgerEntry.is_deleted.is_(False))
        .group_by(Customer.id, Customer.name, Customer.phone, Customer.credit_limit)
        .having(func.sum(CustomerLedgerEntry.amount) > 0)
    )
    count = (await session.execute(select(func.count()).select_from(base.subquery()))).scalar_one()
    grand = (
        await session.execute(select(func.coalesce(func.sum(base.subquery().c.balance), 0)))
    ).scalar_one()
    rows = (
        await session.execute(
            base.order_by(bal.desc(), Customer.name).offset(max(skip, 0)).limit(capped)
        )
    ).all()
    return {
        "total": int(count),
        "total_outstanding": str(_q2(Decimal(grand))),
        "debtors": [
            {
                "customer_id": str(r[0]),
                "name": r[1],
                "phone": r[2],
                "credit_limit": str(r[3]) if r[3] is not None else None,
                "balance": str(_q2(Decimal(r[4]))),
            }
            for r in rows
        ],
    }


__all__ = [
    "COLLECTION_METHODS",
    "balance",
    "book_credit_sale",
    "collect",
    "credit_charged_on_invoice",
    "debtors",
    "lock_customer",
    "relief_for_return",
    "set_credit_limit",
    "statement",
]
