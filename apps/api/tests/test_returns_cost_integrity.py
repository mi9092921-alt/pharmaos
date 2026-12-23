"""Return cost integrity: partial / repeated returns keep the sale-time unit cost.

A return must (a) never give back more than was sold — even when one request names
the same sale line twice — and (b) reverse COGS at exactly the cost the sale was
costed at (invoice_items.unit_cost), however the return is split across requests,
across FEFO batch slices, or across batch-price corrections made in between.
"""

import datetime as dt
import uuid
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import Branch, InvoiceItem, MedicationBatch, User
from pharmaos_api.services import return_service
from pharmaos_api.timeutil import pharmacy_today
from tests.test_reports_m4 import (  # noqa: F401  (fixtures + helpers)
    _batch_of,
    _correct_price,
    _make_strip_med,
    _pl_summary,
    _sell,
    actor,
    branch,
)
from tests.test_returns_m7 import (  # noqa: F401
    _first_item as _first_item_m7,
)
from tests.test_returns_m7 import (
    _login,
    _make_med,
    _receive,
    _seed,
)
from tests.test_returns_m7 import (
    _sell as _sell_m7,
)


async def _items(db_session: AsyncSession, invoice_id: uuid.UUID) -> list[InvoiceItem]:
    return list(
        (
            await db_session.execute(
                select(InvoiceItem)
                .where(InvoiceItem.invoice_id == invoice_id)
                .order_by(InvoiceItem.created_at, InvoiceItem.id)
            )
        )
        .scalars()
        .all()
    )


async def _return(
    db_session: AsyncSession, user: User, invoice_id: uuid.UUID, *pairs: tuple[uuid.UUID, int]
):  # type: ignore[no-untyped-def]
    return await return_service.create_return(
        db_session,
        actor=user,
        original_invoice_id=invoice_id,
        lines=[
            return_service.ReturnLine(invoice_item_id=item_id, quantity=Decimal(qty))
            for item_id, qty in pairs
        ],
    )


async def _return_item_rows(
    db_session: AsyncSession, invoice_id: uuid.UUID
) -> list[tuple[Decimal, Decimal, Decimal]]:
    """(qty_smallest, unit_cost, return-batch purchase_price) of every return line."""
    rows = (
        await db_session.execute(
            text(
                "SELECT ri.qty_smallest, ri.unit_cost, b.purchase_price "
                "FROM return_items ri "
                "JOIN returns r ON r.id = ri.return_id "
                "JOIN medication_batches b ON b.id = ri.batch_id "
                "WHERE r.original_invoice_id = :i ORDER BY ri.created_at, ri.id"
            ).bindparams(i=invoice_id)
        )
    ).all()
    return [(Decimal(a), Decimal(b), Decimal(c)) for a, b, c in rows]


async def _refunded_and_returned_units(
    db_session: AsyncSession, invoice_id: uuid.UUID
) -> tuple[Decimal, Decimal]:
    row = (
        await db_session.execute(
            text(
                "SELECT"
                " COALESCE((SELECT SUM(total) FROM returns"
                "           WHERE original_invoice_id = :i), 0),"
                " COALESCE((SELECT SUM(ri.quantity) FROM return_items ri"
                "           JOIN returns r ON r.id = ri.return_id"
                "           WHERE r.original_invoice_id = :i), 0)"
            ).bindparams(i=invoice_id)
        )
    ).one()
    return Decimal(row[0]), Decimal(row[1])


async def test_same_line_twice_in_one_request_cannot_exceed_sold_quantity(
    db_session: AsyncSession, actor: User, branch: Branch  # noqa: F811
) -> None:
    """3 strips sold; one request names the same sale line twice (2 + 2). Each line is
    individually <= 3, but together they ask for 4: the whole request must be refused
    and nothing — stock, refund, credit note — may be booked."""
    barcode = await _make_strip_med(db_session, branch.id)
    invoice = await _sell(db_session, actor, branch, barcode, strips=3)
    (item,) = await _items(db_session, invoice.id)
    invoice_id, item_id = invoice.id, item.id

    with pytest.raises(ApiError) as exc:
        await _return(db_session, actor, invoice_id, (item_id, 2), (item_id, 2))
    assert exc.value.code == ErrorCode.VALIDATION_FAILED

    refunded, units = await _refunded_and_returned_units(db_session, invoice_id)
    assert refunded == Decimal("0") and units == Decimal("0")


async def test_same_line_twice_within_cap_is_still_accepted_and_costed_correctly(
    db_session: AsyncSession, actor: User, branch: Branch  # noqa: F811
) -> None:
    """The guard is about the SUM, not about duplicates: 1 + 2 of a 3-strip line is a
    legitimate return and must reverse exactly 30 tablets at the sale-time cost."""
    barcode = await _make_strip_med(db_session, branch.id, purchase_price="2.00")
    invoice = await _sell(db_session, actor, branch, barcode, strips=3)
    (item,) = await _items(db_session, invoice.id)
    invoice_id, item_id = invoice.id, item.id

    await _return(db_session, actor, invoice_id, (item_id, 1), (item_id, 2))

    rows = await _return_item_rows(db_session, invoice_id)
    assert sum(q for q, _, _ in rows) == Decimal("30.000")
    assert all(cost == Decimal("2.0000") for _, cost, _ in rows)
    summary = await _pl_summary(db_session, branch)
    assert summary["cogs_returned"] == "60.00" and summary["net_cogs"] == "0.00"
    # ...and nothing more can come back.
    with pytest.raises(ApiError):
        await _return(db_session, actor, invoice_id, (item_id, 1))


async def test_repeated_partial_returns_keep_sale_cost_across_price_edits(
    db_session: AsyncSession, actor: User, branch: Branch  # noqa: F811
) -> None:
    """Sell 3 strips (30 tablets @ 1.7857 = 53.571), then return 1 strip at a time,
    correcting the batch price between returns. Every return line, every returned
    batch and the P&L must stay at the sale-time 1.7857 per tablet."""
    barcode = await _make_strip_med(db_session, branch.id, purchase_price="1.7857")
    invoice = await _sell(db_session, actor, branch, barcode, strips=3)
    (item,) = await _items(db_session, invoice.id)
    invoice_id, item_id = invoice.id, item.id

    await _return(db_session, actor, invoice_id, (item_id, 1))
    await _correct_price(db_session, actor, await _batch_of(db_session, branch), "9.0000")
    await _return(db_session, actor, invoice_id, (item_id, 1))
    await _correct_price(db_session, actor, await _batch_of(db_session, branch), "20.0000")
    await _return(db_session, actor, invoice_id, (item_id, 1))

    rows = await _return_item_rows(db_session, invoice_id)
    assert [q for q, _, _ in rows] == [Decimal("10.000")] * 3
    assert all(cost == Decimal("1.7857") for _, cost, _ in rows)
    assert all(batch_price == Decimal("1.7857") for _, _, batch_price in rows)

    summary = await _pl_summary(db_session, branch)
    assert summary["cogs_sold"] == "53.57"
    assert summary["cogs_returned"] == "53.57"
    assert summary["net_cogs"] == "0.00"
    assert summary["gross_profit"] == "0.00"  # a fully returned sale leaves no profit

    refunded, units = await _refunded_and_returned_units(db_session, invoice_id)
    assert units == Decimal("3.000") and refunded == Decimal("90.00")  # 3 x 30.00
    with pytest.raises(ApiError):
        await _return(db_session, actor, invoice_id, (item_id, 1))


async def test_uneven_split_of_a_line_returns_exactly_the_sold_smallest_units(
    db_session: AsyncSession, actor: User, branch: Branch  # noqa: F811
) -> None:
    """7 strips (70 tablets) returned as 3 + 1 + 2 + 1: the per-return smallest-unit
    quantities must add up to exactly 70 (no rounding drift) and the cost stays put."""
    barcode = await _make_strip_med(db_session, branch.id, purchase_price="0.3333")
    invoice = await _sell(db_session, actor, branch, barcode, strips=7)
    (item,) = await _items(db_session, invoice.id)
    invoice_id, item_id = invoice.id, item.id

    for chunk in (3, 1, 2, 1):
        await _return(db_session, actor, invoice_id, (item_id, chunk))

    rows = await _return_item_rows(db_session, invoice_id)
    assert sum(q for q, _, _ in rows) == item.qty_smallest == Decimal("70.000")
    assert all(cost == Decimal("0.3333") for _, cost, _ in rows)
    with pytest.raises(ApiError):
        await _return(db_session, actor, invoice_id, (item_id, 1))


async def test_fefo_sale_across_two_batches_returns_each_slice_at_its_own_cost(
    db_session: AsyncSession, actor: User, branch: Branch  # noqa: F811
) -> None:
    """Batch A (earlier expiry, 20 tablets @ 1.00) is drained before batch B (@ 3.00):
    selling 4 strips (40 tablets) makes TWO sale lines costed 1.00 and 3.00. Returning
    only the B slice must reverse 20 x 3.00 = 60.00, not an average and not A's cost."""
    barcode = await _make_strip_med(db_session, branch.id, purchase_price="1.00", tablets=20)
    batch_a = await _batch_of(db_session, branch)
    med_id = batch_a.medication_id
    db_session.add(
        MedicationBatch(
            branch_id=branch.id,
            medication_id=med_id,
            batch_number=f"B-{uuid.uuid4().hex[:6]}",
            expiry_date=pharmacy_today() + dt.timedelta(days=500),  # later than A (365d)
            quantity=Decimal(100),
            purchase_price=Decimal("3.00"),
        )
    )
    await db_session.commit()

    invoice = await _sell(db_session, actor, branch, barcode, strips=4)
    items = await _items(db_session, invoice.id)
    assert len(items) == 2
    by_cost = {i.unit_cost: i for i in items}
    assert set(by_cost) == {Decimal("1.0000"), Decimal("3.0000")}
    invoice_id = invoice.id
    slice_a, slice_b = by_cost[Decimal("1.0000")], by_cost[Decimal("3.0000")]
    assert slice_a.qty_smallest == slice_b.qty_smallest == Decimal("20.000")
    a_id, b_id = slice_a.id, slice_b.id
    a_qty, b_qty = int(slice_a.quantity), int(slice_b.quantity)

    before = await _pl_summary(db_session, branch)
    assert before["cogs_sold"] == "80.00"  # 20 x 1.00 + 20 x 3.00

    await _return(db_session, actor, invoice_id, (b_id, b_qty))
    mid = await _pl_summary(db_session, branch)
    assert mid["cogs_returned"] == "60.00"  # the B slice, at B's cost

    await _return(db_session, actor, invoice_id, (a_id, a_qty))
    done = await _pl_summary(db_session, branch)
    assert done["cogs_returned"] == "80.00" and done["net_cogs"] == "0.00"
    assert done["gross_profit"] == "0.00"


async def test_sub_milli_quantity_returns_cannot_bypass_the_sold_quantity_cap(
    db_session: AsyncSession, actor: User, branch: Branch  # noqa: F811
) -> None:
    """return_items.quantity is NUMERIC(10,3): a quantity like 0.0004 is stored as 0.000
    but the credit is computed from the raw value. Repeating such returns would refund
    money while the 'already returned' counter never moves — so quantities with more
    than 3 decimals must be refused outright, booking nothing."""
    barcode = await _make_strip_med(db_session, branch.id, selling_price="5000.00")
    invoice = await _sell(db_session, actor, branch, barcode, strips=3)
    (item,) = await _items(db_session, invoice.id)
    invoice_id, item_id = invoice.id, item.id

    for _ in range(3):
        with pytest.raises(ApiError) as exc:
            await return_service.create_return(
                db_session,
                actor=actor,
                original_invoice_id=invoice_id,
                lines=[
                    return_service.ReturnLine(
                        invoice_item_id=item_id, quantity=Decimal("0.0004999")
                    )
                ],
            )
        assert exc.value.code == ErrorCode.VALIDATION_FAILED

    refunded, units = await _refunded_and_returned_units(db_session, invoice_id)
    assert refunded == Decimal("0") and units == Decimal("0")


async def test_return_api_rejects_duplicate_overshoot_and_sub_milli_quantity(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    actor: User,  # noqa: F811
    branch: Branch,  # noqa: F811
) -> None:
    """Same guarantees through the real HTTP API: a duplicated line that overshoots the
    sold quantity and a >3-decimal quantity are both 422 with nothing booked, while the
    same duplicated lines WITHIN the cap are merged into one credit line."""
    med_id, bc = await _make_med(db_session, is_medicine=True, price="50.00")
    await _receive(db_session, actor, branch, med_id, qty="100")
    invoice = await _sell_m7(db_session, actor, branch, bc, "3")
    item = await _first_item_m7(db_session, invoice.id)
    invoice_id, item_id = invoice.id, item.id
    csrf = await _login(client, await _seed(db_session, "pharmacist"))
    headers = {"X-CSRF-Token": csrf}

    def body(*quantities: str) -> dict[str, object]:
        return {
            "original_invoice_id": str(invoice_id),
            "lines": [{"invoice_item_id": str(item_id), "quantity": q} for q in quantities],
            "refund_method": "cash",
        }

    overshoot = await client.post("/api/v1/returns", headers=headers, json=body("2", "2"))
    assert overshoot.status_code == 422, overshoot.text
    assert overshoot.json()["error"]["code"] == "E-VAL-001"
    tiny = await client.post("/api/v1/returns", headers=headers, json=body("0.0004"))
    assert tiny.status_code == 422, tiny.text
    refunded, units = await _refunded_and_returned_units(db_session, invoice_id)
    assert refunded == Decimal("0") and units == Decimal("0")

    ok = await client.post("/api/v1/returns", headers=headers, json=body("1", "2"))
    assert ok.status_code == 200, ok.text
    data = ok.json()["data"]
    assert data["total"] == "150.00"
    assert len(data["items"]) == 1 and data["items"][0]["quantity"] == "3.000"
