"""Feature 2: a manual invoice discount, the VAT base it leaves behind, and the
one switch point for the loyalty question.

A discount granted at the moment of sale reduces the consideration, so VAT is due
on what the customer actually pays. These tests pin the arithmetic that used to
be wrong: the invoice used to keep the pre-discount subtotal and tax while the
total dropped, so subtotal + tax no longer equalled the total and the VAT
reported on the sale was higher than the law allows.
"""

import datetime as dt
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import (
    Branch,
    Invoice,
    InvoiceItem,
    Medication,
    MedicationBarcode,
    MedicationPackaging,
    User,
)
from pharmaos_api.services import (
    config_service,
    customer_service,
    inventory_service,
    sales_service,
)
from pharmaos_api.services.sales_service import SaleLine
from pharmaos_api.timeutil import pharmacy_today


@pytest.fixture
async def actor(db_session: AsyncSession, seeded_user: dict) -> User:
    return (
        await db_session.execute(select(User).where(User.username == seeded_user["username"]))
    ).scalar_one()


@pytest.fixture
async def branch(db_session: AsyncSession) -> Branch:
    b = Branch(name=f"خصم {uuid.uuid4().hex[:6]}", country_code="EG", currency_code="EGP")
    db_session.add(b)
    await db_session.commit()
    return b


async def _make_med(db_session: AsyncSession, *, is_medicine: bool, price: str) -> tuple[str, str]:
    unit_id = (
        await db_session.execute(
            text(
                "INSERT INTO units (name_ar) VALUES ('علبة') "
                "ON CONFLICT (name_ar) DO UPDATE SET name_ar=EXCLUDED.name_ar RETURNING id"
            )
        )
    ).scalar_one()
    await db_session.commit()
    med = Medication(
        trade_name=f"Disc {uuid.uuid4().hex[:6]}", trade_name_ar="صنف", is_medicine=is_medicine
    )
    db_session.add(med)
    await db_session.flush()
    box = MedicationPackaging(
        medication_id=med.id,
        level=1,
        unit_id=unit_id,
        name_ar="علبة",
        qty_in_parent=None,
        selling_price=Decimal(price),
        is_default_sale=True,
    )
    db_session.add(box)
    await db_session.flush()
    barcode = f"625{uuid.uuid4().int % 10**10:010d}"
    db_session.add(MedicationBarcode(medication_id=med.id, packaging_id=box.id, barcode=barcode))
    await db_session.commit()
    return str(med.id), barcode


async def _receive(
    db_session: AsyncSession, actor: User, branch: Branch, med_id: str, *, qty: str
) -> None:
    await inventory_service.receive_stock(
        db_session,
        actor=actor,
        branch_id=branch.id,
        medication_id=uuid.UUID(med_id),
        batch_number=f"B-{uuid.uuid4().hex[:6]}",
        expiry_date=pharmacy_today() + dt.timedelta(days=365),
        quantity=Decimal(qty),
        purchase_price=Decimal("1.00"),
    )


async def _set_cap(db_session: AsyncSession, actor: User, branch: Branch, percent: str) -> None:
    await config_service.upsert_settings(
        db_session,
        actor=actor,
        branch_id=branch.id,
        values={"pharmacy_name": "صيدلية الاختبار", "max_discount_percent": Decimal(percent)},
    )


async def test_manual_discount_reduces_the_vat_base_and_the_invoice_reconciles(
    db_session: AsyncSession, actor: User, branch: Branch
) -> None:
    med_id, barcode = await _make_med(db_session, is_medicine=False, price="114.00")
    await _receive(db_session, actor, branch, med_id, qty="10")
    await _set_cap(db_session, actor, branch, "20")

    invoice = await sales_service.create_sale(
        db_session,
        branch_id=branch.id,
        lines=[SaleLine(quantity=Decimal(1), barcode=barcode)],
        cashier=actor,
        manual_discount=Decimal("11.40"),  # 10% off a 114.00 shelf price
    )

    assert invoice.discount_amount == Decimal("11.40")
    assert invoice.total == Decimal("102.60")
    # VAT is due on the 102.60 actually charged: 102.60 / 1.14 = 90.00 net, 12.60 VAT.
    assert invoice.tax_amount == Decimal("12.60")
    assert invoice.subtotal == Decimal("90.00")
    # The invariant the old code broke: the invoice adds up.
    assert invoice.subtotal + invoice.tax_amount == invoice.total

    item = (
        await db_session.execute(select(InvoiceItem).where(InvoiceItem.invoice_id == invoice.id))
    ).scalar_one()
    assert item.tax_amount == Decimal("12.60")
    assert item.line_total == Decimal("102.60")
    # The shelf price is not rewritten by a concession.
    assert item.unit_price == Decimal("114.00")


async def test_manual_discount_above_the_branch_cap_is_refused(
    db_session: AsyncSession, actor: User, branch: Branch
) -> None:
    med_id, barcode = await _make_med(db_session, is_medicine=False, price="114.00")
    await _receive(db_session, actor, branch, med_id, qty="10")
    await _set_cap(db_session, actor, branch, "5")

    with pytest.raises(ApiError) as raised:
        await sales_service.create_sale(
            db_session,
            branch_id=branch.id,
            lines=[SaleLine(quantity=Decimal(1), barcode=barcode)],
            cashier=actor,
            manual_discount=Decimal("11.40"),  # 10% > the 5% policy
        )
    assert raised.value.code == ErrorCode.DISCOUNT_LIMIT_EXCEEDED

    invoices = (
        (await db_session.execute(select(Invoice).where(Invoice.branch_id == branch.id)))
        .scalars()
        .all()
    )
    assert invoices == []


async def test_a_branch_without_a_discount_policy_allows_no_manual_discount(
    db_session: AsyncSession, actor: User, branch: Branch
) -> None:
    """No settings row means no cap, and the schema default is 0%: fail closed."""
    med_id, barcode = await _make_med(db_session, is_medicine=False, price="114.00")
    await _receive(db_session, actor, branch, med_id, qty="10")

    with pytest.raises(ApiError) as raised:
        await sales_service.create_sale(
            db_session,
            branch_id=branch.id,
            lines=[SaleLine(quantity=Decimal(1), barcode=barcode)],
            cashier=actor,
            manual_discount=Decimal("1.00"),
        )
    assert raised.value.code == ErrorCode.DISCOUNT_LIMIT_EXCEEDED


async def test_a_discount_above_the_sale_total_is_refused(
    db_session: AsyncSession, actor: User, branch: Branch
) -> None:
    med_id, barcode = await _make_med(db_session, is_medicine=False, price="114.00")
    await _receive(db_session, actor, branch, med_id, qty="10")
    await _set_cap(db_session, actor, branch, "100")

    with pytest.raises(ApiError) as raised:
        await sales_service.create_sale(
            db_session,
            branch_id=branch.id,
            lines=[SaleLine(quantity=Decimal(1), barcode=barcode)],
            cashier=actor,
            manual_discount=Decimal("200.00"),
        )
    assert raised.value.code == ErrorCode.VALIDATION_FAILED


async def test_loyalty_redemption_reduces_the_vat_base_too(
    db_session: AsyncSession, actor: User, branch: Branch
) -> None:
    """The switch point's default reading: a redemption is a discount, so VAT is
    due on the reduced consideration, exactly like a manual discount."""
    med_id, barcode = await _make_med(db_session, is_medicine=False, price="114.00")
    await _receive(db_session, actor, branch, med_id, qty="10")
    customer = await customer_service.create_customer(db_session, actor=actor, name="نقاط")
    customer.loyalty_points = 60
    await db_session.commit()

    invoice = await sales_service.create_sale(
        db_session,
        branch_id=branch.id,
        lines=[SaleLine(quantity=Decimal(1), barcode=barcode)],
        cashier=actor,
        customer_id=customer.id,
        redeem_points=60,  # 10 pts = 1 EGP -> 6.00 off
    )

    assert invoice.discount_amount == Decimal("6.00")
    assert invoice.total == Decimal("108.00")
    assert invoice.tax_amount == Decimal("13.26")  # 108.00 / 1.14 = 94.74 net
    assert invoice.subtotal == Decimal("94.74")
    assert invoice.subtotal + invoice.tax_amount == invoice.total
    assert sales_service.LOYALTY_REDEMPTION_IS_A_DISCOUNT is True
