"""Concurrent returns of one invoice serialize on the invoice row lock."""

import asyncio
from decimal import Decimal

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.db import get_session_factory
from pharmaos_api.errors import ApiError
from pharmaos_api.models import Branch, Invoice, User
from pharmaos_api.services import return_service
from tests.test_returns_m7 import (  # noqa: F401  (fixtures + helpers)
    _cached,
    _first_item,
    _make_med,
    _receive,
    _sell,
    actor,
    branch,
)


async def _return_all(invoice_id, item_id, user_id):  # type: ignore[no-untyped-def]
    """One return of the FULL quantity in its own session (its own transaction)."""
    async with get_session_factory()() as session:
        user = (await session.execute(select(User).where(User.id == user_id))).scalar_one()
        credit = await return_service.create_return(
            session,
            actor=user,
            original_invoice_id=invoice_id,
            lines=[return_service.ReturnLine(invoice_item_id=item_id, quantity=Decimal(3))],
        )
        return credit.total


async def test_return_waits_for_the_invoice_row_lock(
    db_session: AsyncSession, actor: User, branch: Branch  # noqa: F811
) -> None:
    """While another transaction holds the invoice row, create_return must wait
    (it takes SELECT ... FOR UPDATE before reading returned quantities)."""
    med_id, bc = await _make_med(db_session, is_medicine=True, price="50.00")
    await _receive(db_session, actor, branch, med_id, qty="100")
    invoice = await _sell(db_session, actor, branch, bc, "3")
    item = await _first_item(db_session, invoice.id)
    invoice_id, item_id, user_id = invoice.id, item.id, actor.id

    async with get_session_factory()() as holder:
        await holder.execute(select(Invoice).where(Invoice.id == invoice_id).with_for_update())
        task = asyncio.create_task(_return_all(invoice_id, item_id, user_id))
        await asyncio.sleep(0.7)
        assert not task.done(), "return ran while the invoice row was locked"
        await holder.rollback()
    total = await asyncio.wait_for(task, timeout=10)
    assert total == Decimal("150.00")


async def test_concurrent_full_returns_refund_once(
    db_session: AsyncSession, actor: User, branch: Branch  # noqa: F811
) -> None:
    """Two simultaneous full returns of the same invoice: exactly one succeeds,
    the other is refused as an over-return, and stock comes back once."""
    med_id, bc = await _make_med(db_session, is_medicine=True, price="50.00")
    await _receive(db_session, actor, branch, med_id, qty="100")
    invoice = await _sell(db_session, actor, branch, bc, "3")
    item = await _first_item(db_session, invoice.id)
    invoice_id, item_id, user_id = invoice.id, item.id, actor.id
    assert await _cached(db_session, branch, med_id) == Decimal("97")

    results = await asyncio.gather(
        _return_all(invoice_id, item_id, user_id),
        _return_all(invoice_id, item_id, user_id),
        return_exceptions=True,
    )
    ok = [r for r in results if not isinstance(r, BaseException)]
    refused = [r for r in results if isinstance(r, ApiError)]
    assert len(ok) == 1 and len(refused) == 1, results
    assert ok[0] == Decimal("150.00")

    # Returned stock is quarantined by default, so the sellable cache stays at 97;
    # what matters is that stock was booked back ONCE.
    movements = (
        await db_session.execute(
            text(
                "SELECT COUNT(*) FROM stock_movements sm JOIN medication_batches b "
                "ON b.id = sm.batch_id WHERE sm.movement_type = 'return_in' "
                "AND b.medication_id = CAST(:m AS uuid)"
            ).bindparams(m=med_id)
        )
    ).scalar_one()
    assert movements == 1
    refunded = (
        await db_session.execute(
            text(
                "SELECT COALESCE(SUM(total), 0) FROM returns WHERE original_invoice_id = :i"
            ).bindparams(i=invoice_id)
        )
    ).scalar_one()
    assert Decimal(refunded) == Decimal("150.00")
