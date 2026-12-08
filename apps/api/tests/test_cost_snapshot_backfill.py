"""Migration 20261207000100 — the historical backfill recovers the cost a sale really had.

Production databases that already ran the batch-price PATCH (1f2470b) hold invoice
lines sold BEFORE a price edit. For those, the batch's current price is the wrong cost;
the right one is the price in force at sale time, which the audit trail still has
(`settings.changed` / scope `batch_purchase_price` / `old_purchase_price`).

This test runs the migration's own UPDATE statements (read from the .sql file, not a
copy) against data produced by the real services, after poisoning every snapshot, and
checks each line gets the cost that was true when it was sold.
"""

import re
import uuid
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.models import Branch, InvoiceItem, MedicationBatch, ReturnItem, User
from pharmaos_api.services import inventory_service, return_service
from tests.test_reports_m4 import _first_item, _make_strip_med, _sell

_MIGRATION = (
    Path(__file__).resolve().parents[3]
    / "supabase"
    / "migrations"
    / "20261207000100_sale_line_unit_cost_snapshot.sql"
)


@pytest.fixture
async def actor(db_session: AsyncSession, seeded_user: dict) -> User:
    return (
        await db_session.execute(select(User).where(User.username == seeded_user["username"]))
    ).scalar_one()


@pytest.fixture
async def branch(db_session: AsyncSession) -> Branch:
    b = Branch(name=f"فرع {uuid.uuid4().hex[:6]}", country_code="EG", currency_code="EGP")
    db_session.add(b)
    await db_session.commit()
    return b


def _backfill_updates() -> list[str]:
    """The migration's two UPDATE statements, verbatim (comments stripped)."""
    code = "\n".join(
        line
        for line in _MIGRATION.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("--")
    )
    updates = [s.strip() for s in code.split(";") if re.match(r"\s*UPDATE\b", s, re.I)]
    assert len(updates) == 2, "migration layout changed — update this test"
    return updates


async def _reprice(db: AsyncSession, actor: User, branch: Branch, price: str) -> None:
    batch = (
        await db.execute(
            select(MedicationBatch).where(
                MedicationBatch.branch_id == branch.id, MedicationBatch.status == "active"
            )
        )
    ).scalar_one()
    await inventory_service.update_batch_purchase_price(
        db, actor=actor, batch=batch, purchase_price=Decimal(price), reason="supplier invoice fix"
    )


async def test_backfill_restores_the_cost_in_force_at_sale_time(
    db_session: AsyncSession, actor: User, branch: Branch
) -> None:
    barcode = await _make_strip_med(db_session, branch.id, purchase_price="2.00")

    inv_a = await _sell(db_session, actor, branch, barcode, strips=2)  # cost 2.00
    await _reprice(db_session, actor, branch, "3.00")
    inv_b = await _sell(db_session, actor, branch, barcode, strips=1)  # cost 3.00
    await _reprice(db_session, actor, branch, "4.00")
    inv_c = await _sell(db_session, actor, branch, barcode, strips=1)  # cost 4.00 (current)

    item_a = await _first_item(db_session, inv_a)
    item_b = await _first_item(db_session, inv_b)
    item_c = await _first_item(db_session, inv_c)
    id_a, id_b, id_c = item_a.id, item_b.id, item_c.id  # plain values survive expire_all()
    assert (item_a.unit_cost, item_b.unit_cost, item_c.unit_cost) == (
        Decimal("2.0000"),
        Decimal("3.0000"),
        Decimal("4.0000"),
    )  # what the live code writes — the backfill must be able to reproduce it

    # Return one strip of the OLDEST sale: it must be costed like that sale (2.00).
    await return_service.create_return(
        db_session,
        actor=actor,
        original_invoice_id=inv_a.id,
        lines=[return_service.ReturnLine(invoice_item_id=item_a.id, quantity=Decimal(1))],
        refund_method="cash",
    )

    # Poison every snapshot, then replay the migration's backfill statements.
    await db_session.execute(text("UPDATE invoice_items SET unit_cost = 999"))
    await db_session.execute(text("UPDATE return_items SET unit_cost = 999"))
    for statement in _backfill_updates():
        await db_session.execute(text(statement))
    await db_session.commit()
    db_session.expire_all()

    costs = {
        row.id: row.unit_cost
        for row in (
            await db_session.execute(
                select(InvoiceItem).where(InvoiceItem.id.in_([id_a, id_b, id_c]))
            )
        ).scalars()
    }
    assert costs[id_a] == Decimal("2.0000")  # earlier edit's old price
    assert costs[id_b] == Decimal("3.0000")  # the SECOND edit's old price (not 4.00)
    assert costs[id_c] == Decimal("4.0000")  # no later edit → current price

    ret_item = (await db_session.execute(select(ReturnItem))).scalars().all()[-1]
    assert ret_item.unit_cost == Decimal("2.0000")  # copied from the original sold line
