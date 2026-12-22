"""Loyalty redemption value (10 pts = 1 EGP) and its effect on reports / returns.

A redeemed loyalty discount is recorded on the invoice (discount_amount) but
subtotal / line totals stay pre-discount. These tests prove the discount is netted
out of P&L revenue and top items, that a return on a discounted invoice refunds what
was actually paid, plus the related report fixes (Saturday weeks, range cap,
net movement volume, customer analytics paging).
"""

import datetime as dt
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.errors import ApiError
from pharmaos_api.models import Branch, Customer, Invoice, InvoiceItem, User
from pharmaos_api.services import (
    customer_service,
    inventory_service,
    reporting_service,
    return_service,
    sales_service,
)
from pharmaos_api.services.sales_service import SaleLine
from pharmaos_api.timeutil import pharmacy_today
from tests.test_reports_m4 import _make_strip_med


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


async def _sale(
    db_session: AsyncSession,
    actor: User,
    branch: Branch,
    barcode: str,
    strips: int,
    *,
    customer_id: uuid.UUID | None = None,
    redeem_points: int = 0,
) -> Invoice:
    return await sales_service.create_sale(
        db_session,
        branch_id=branch.id,
        lines=[SaleLine(quantity=Decimal(strips), barcode=barcode)],
        cashier=actor,
        customer_id=customer_id,
        redeem_points=redeem_points,
    )


async def _discounted_scenario(
    db_session: AsyncSession, actor: User, branch: Branch, name: str = "ولاء"
) -> tuple[str, Invoice, Invoice]:
    """Sale 1: 2 strips = 60.00 (earns 60 pts). Sale 2: 2 strips = 60.00 gross,
    redeeming 60 pts = 6.00 discount -> paid 54.00."""
    barcode = await _make_strip_med(db_session, branch.id)
    customer = await customer_service.create_customer(db_session, actor=actor, name=name)
    first = await _sale(db_session, actor, branch, barcode, 2, customer_id=customer.id)
    second = await _sale(
        db_session, actor, branch, barcode, 2, customer_id=customer.id, redeem_points=60
    )
    return barcode, first, second


def test_ten_points_are_one_egp() -> None:
    assert customer_service.discount_for_points(10) == Decimal("1.00")
    assert customer_service.discount_for_points(100) == Decimal("10.00")
    assert customer_service.discount_for_points(5) == Decimal("0.50")
    # Earning is untouched: 1 point per whole EGP of the paid total.
    assert customer_service.points_for_amount(Decimal("54.00")) == 54


async def test_redeeming_10_points_discounts_1_egp(
    db_session: AsyncSession, actor: User, branch: Branch
) -> None:
    _, _, second = await _discounted_scenario(db_session, actor, branch)
    assert second.discount_amount == Decimal("6.00")
    assert second.total == Decimal("54.00")


async def test_profit_loss_nets_out_redeemed_loyalty_discount(
    db_session: AsyncSession, actor: User, branch: Branch
) -> None:
    """Revenue 60 + (60 - 6) = 114.00; COGS 4 strips x 10 tablets x 2.00 = 80.00;
    gross profit 34.00 (it was 40.00 before the discount was netted out)."""
    await _discounted_scenario(db_session, actor, branch)
    today = pharmacy_today()
    report = await reporting_service.profit_loss_report(
        db_session, branch_id=branch.id, date_from=today, date_to=today
    )
    summary = report["summary"]
    assert isinstance(summary, dict)
    assert summary["net_revenue"] == "114.00"
    assert summary["net_cogs"] == "80.00"
    assert summary["gross_profit"] == "34.00"
    assert report["basis"] == "net_of_vat_after_discount"
    top = report["top_items"]
    assert isinstance(top, list)
    assert top[0]["revenue"] == "114.00"
    assert top[0]["profit"] == "34.00"
    trend = report["trend"]
    assert isinstance(trend, list)
    assert trend[0]["revenue"] == "114.00"


async def test_sales_top_items_reconcile_with_gross_sales(
    db_session: AsyncSession, actor: User, branch: Branch
) -> None:
    await _discounted_scenario(db_session, actor, branch)
    today = pharmacy_today()
    report = await reporting_service.sales_report(
        db_session, branch_id=branch.id, date_from=today, date_to=today
    )
    summary = report["summary"]
    assert isinstance(summary, dict)
    assert summary["gross_sales"] == "114.00"
    top = report["top_items"]
    assert isinstance(top, list)
    assert top[0]["revenue"] == "114.00"  # was 120.00 (pre-discount) before the fix
    assert report["basis"] == "vat_inclusive"


async def test_return_on_discounted_invoice_refunds_what_was_paid(
    db_session: AsyncSession, actor: User, branch: Branch
) -> None:
    _, _, second = await _discounted_scenario(db_session, actor, branch)
    item = (
        (await db_session.execute(select(InvoiceItem).where(InvoiceItem.invoice_id == second.id)))
        .scalars()
        .one()
    )
    view = await return_service.get_returnable(db_session, second.id)
    # 1.0, not 0.9: the sale now writes line totals NET of the discount, so the
    # preview refunds the recorded line total directly. The ratio only scales an
    # invoice from before that change (subtotal + tax != total).
    assert Decimal(str(view["paid_ratio"])) == Decimal("1.000000")

    ret1 = await return_service.create_return(
        db_session,
        actor=actor,
        original_invoice_id=second.id,
        lines=[return_service.ReturnLine(invoice_item_id=item.id, quantity=Decimal(1))],
    )
    assert ret1.total == Decimal("27.00")  # half of the 54.00 actually paid, not 30.00
    ret2 = await return_service.create_return(
        db_session,
        actor=actor,
        original_invoice_id=second.id,
        lines=[return_service.ReturnLine(invoice_item_id=item.id, quantity=Decimal(1))],
    )
    assert ret2.total == Decimal("27.00")
    assert ret1.total + ret2.total == second.total  # never more than the customer paid

    # P&L: revenue 114.00 - refunds 54.00 = 60.00, COGS 80 - 40 = 40.00.
    today = pharmacy_today()
    report = await reporting_service.profit_loss_report(
        db_session, branch_id=branch.id, date_from=today, date_to=today
    )
    summary = report["summary"]
    assert isinstance(summary, dict)
    assert summary["refunds_subtotal"] == "54.00"
    assert summary["net_revenue"] == "60.00"
    assert summary["gross_profit"] == "20.00"


async def test_full_return_restores_redeemed_points(
    db_session: AsyncSession, actor: User, branch: Branch
) -> None:
    _, first, second = await _discounted_scenario(db_session, actor, branch)
    customer = (
        await db_session.execute(select(Customer).where(Customer.id == second.customer_id))
    ).scalar_one()
    item = (
        (await db_session.execute(select(InvoiceItem).where(InvoiceItem.invoice_id == second.id)))
        .scalars()
        .one()
    )

    await return_service.create_return(
        db_session,
        actor=actor,
        original_invoice_id=second.id,
        lines=[return_service.ReturnLine(invoice_item_id=item.id, quantity=item.quantity)],
    )
    await db_session.refresh(customer)
    assert customer.loyalty_points == first.total


async def test_partial_returns_restore_redeemed_points_incrementally(
    db_session: AsyncSession, actor: User, branch: Branch
) -> None:
    _, first, second = await _discounted_scenario(db_session, actor, branch)
    customer = (
        await db_session.execute(select(Customer).where(Customer.id == second.customer_id))
    ).scalar_one()
    item = (
        (await db_session.execute(select(InvoiceItem).where(InvoiceItem.invoice_id == second.id)))
        .scalars()
        .one()
    )

    await return_service.create_return(
        db_session,
        actor=actor,
        original_invoice_id=second.id,
        lines=[return_service.ReturnLine(invoice_item_id=item.id, quantity=Decimal(1))],
    )
    await db_session.refresh(customer)
    # 54 pts from sale2 - 27 reversed + 30 restored = 57
    assert customer.loyalty_points == 57

    await return_service.create_return(
        db_session,
        actor=actor,
        original_invoice_id=second.id,
        lines=[return_service.ReturnLine(invoice_item_id=item.id, quantity=Decimal(1))],
    )
    await db_session.refresh(customer)
    assert customer.loyalty_points == first.total


async def test_full_discount_return_restores_all_redeemed_points(
    db_session: AsyncSession, actor: User, branch: Branch
) -> None:
    barcode = await _make_strip_med(db_session, branch.id)
    customer = await customer_service.create_customer(db_session, actor=actor, name="خصم كامل")
    await customer_service.adjust_points(
        db_session, actor=actor, customer=customer, points_delta=600, reason="رصيد اختبار"
    )
    sale = await _sale(
        db_session, actor, branch, barcode, 2, customer_id=customer.id, redeem_points=600
    )
    assert sale.total == Decimal("0.00")
    await db_session.refresh(customer)
    assert customer.loyalty_points == 0

    item = (
        (await db_session.execute(select(InvoiceItem).where(InvoiceItem.invoice_id == sale.id)))
        .scalars()
        .one()
    )
    await return_service.create_return(
        db_session,
        actor=actor,
        original_invoice_id=sale.id,
        lines=[return_service.ReturnLine(invoice_item_id=item.id, quantity=Decimal(1))],
    )
    await db_session.refresh(customer)
    assert customer.loyalty_points == 300

    await return_service.create_return(
        db_session,
        actor=actor,
        original_invoice_id=sale.id,
        lines=[return_service.ReturnLine(invoice_item_id=item.id, quantity=Decimal(1))],
    )
    await db_session.refresh(customer)
    assert customer.loyalty_points == 600


async def test_week_granularity_starts_on_saturday(
    db_session: AsyncSession, actor: User, branch: Branch
) -> None:
    await _discounted_scenario(db_session, actor, branch)
    today = pharmacy_today()
    report = await reporting_service.sales_report(
        db_session, branch_id=branch.id, date_from=today, date_to=today, granularity="week"
    )
    trend = report["trend"]
    assert isinstance(trend, list) and len(trend) == 1
    expected = today - dt.timedelta(days=(today.weekday() - 5) % 7)
    assert trend[0]["bucket"] == expected.isoformat()
    assert dt.date.fromisoformat(str(trend[0]["bucket"])).weekday() == 5  # Saturday
    pl = await reporting_service.profit_loss_report(
        db_session, branch_id=branch.id, date_from=today, date_to=today, granularity="week"
    )
    pl_trend = pl["trend"]
    assert isinstance(pl_trend, list) and pl_trend[0]["bucket"] == expected.isoformat()


async def test_report_date_range_is_capped(db_session: AsyncSession, branch: Branch) -> None:
    today = pharmacy_today()
    far = today - dt.timedelta(days=reporting_service.MAX_REPORT_RANGE_DAYS)
    with pytest.raises(ApiError):
        await reporting_service.sales_report(
            db_session, branch_id=branch.id, date_from=far, date_to=today
        )
    with pytest.raises(ApiError):
        await inventory_service.movement_report(
            db_session, branch_id=branch.id, date_from=far, date_to=today
        )
    ok = today - dt.timedelta(days=reporting_service.MAX_REPORT_RANGE_DAYS - 1)
    await reporting_service.sales_report(
        db_session, branch_id=branch.id, date_from=ok, date_to=today
    )


async def test_movement_report_fast_movers_net_of_returns(
    db_session: AsyncSession, actor: User, branch: Branch
) -> None:
    barcode = await _make_strip_med(db_session, branch.id)
    invoice = await _sale(db_session, actor, branch, barcode, 3)
    item = (
        (await db_session.execute(select(InvoiceItem).where(InvoiceItem.invoice_id == invoice.id)))
        .scalars()
        .one()
    )
    await return_service.create_return(
        db_session,
        actor=actor,
        original_invoice_id=invoice.id,
        lines=[return_service.ReturnLine(invoice_item_id=item.id, quantity=Decimal(1))],
    )
    today = pharmacy_today()
    report = await inventory_service.movement_report(
        db_session, branch_id=branch.id, date_from=today, date_to=today
    )
    fast = report["fast_movers"]
    assert isinstance(fast, list) and len(fast) == 1
    assert fast[0]["qty_sold"] == "20.000"  # (3 - 1) strips x 10 tablets


async def test_customer_analytics_pagination_and_basis(
    db_session: AsyncSession, actor: User, branch: Branch
) -> None:
    barcode = await _make_strip_med(db_session, branch.id)
    for i, strips in enumerate((1, 2)):
        c = await customer_service.create_customer(db_session, actor=actor, name=f"عميل {i}")
        await _sale(db_session, actor, branch, barcode, strips, customer_id=c.id)
    today = pharmacy_today()
    page1 = await reporting_service.customer_analytics_report(
        db_session, branch_id=branch.id, date_from=today, date_to=today, top_limit=1, skip=0
    )
    page2 = await reporting_service.customer_analytics_report(
        db_session, branch_id=branch.id, date_from=today, date_to=today, top_limit=1, skip=1
    )
    rows1, rows2 = page1["customers"], page2["customers"]
    assert isinstance(rows1, list) and isinstance(rows2, list)
    assert len(rows1) == 1 and len(rows2) == 1
    assert rows1[0]["customer_id"] != rows2[0]["customer_id"]
    assert rows1[0]["net_spend"] == "60.00" and rows2[0]["net_spend"] == "30.00"
    pagination = page1["pagination"]
    assert isinstance(pagination, dict) and pagination["total"] == 2
    assert page1["basis"] == "vat_inclusive"


async def test_pro_rata_refund_rounding_is_trimmed_to_the_amount_paid(
    db_session: AsyncSession, actor: User, branch: Branch
) -> None:
    """3 strips at 30.00 = 90.00 gross, 10 pts redeemed (1.00) -> paid 89.00.

    The refund is the difference of the CUMULATIVE paid share, rounded once per
    return: paid_before and paid_after are each rounded and the return refunds the
    difference. That is what keeps a FEFO-split line from drifting a piaster
    (return_service.py: each slice's credit comes from its own recorded total, not
    from unit_price), and it sums to exactly what the customer paid. It moves the
    odd piaster to the middle return: 29.67, 29.66, 29.67, not 29.67, 29.67, 29.66
    as the per-slice rounding used to. The total is what matters and it is exact.
    """
    barcode = await _make_strip_med(db_session, branch.id)
    customer = await customer_service.create_customer(db_session, actor=actor, name="تقريب")
    await _sale(db_session, actor, branch, barcode, 2, customer_id=customer.id)  # earns points
    invoice = await _sale(
        db_session, actor, branch, barcode, 3, customer_id=customer.id, redeem_points=10
    )
    assert invoice.total == Decimal("89.00") and invoice.discount_amount == Decimal("1.00")
    items = (
        (await db_session.execute(select(InvoiceItem).where(InvoiceItem.invoice_id == invoice.id)))
        .scalars()
        .all()
    )
    assert len(items) == 1 and items[0].quantity == Decimal("3.000")
    refunds: list[Decimal] = []
    for _ in range(3):
        credit = await return_service.create_return(
            db_session,
            actor=actor,
            original_invoice_id=invoice.id,
            lines=[return_service.ReturnLine(invoice_item_id=items[0].id, quantity=Decimal(1))],
        )
        refunds.append(credit.total)
    assert refunds == [Decimal("29.67"), Decimal("29.66"), Decimal("29.67")]
    assert sum(refunds, Decimal("0.00")) == invoice.total
    with pytest.raises(ApiError):  # nothing left to return
        await return_service.create_return(
            db_session,
            actor=actor,
            original_invoice_id=invoice.id,
            lines=[return_service.ReturnLine(invoice_item_id=items[0].id, quantity=Decimal(1))],
        )
