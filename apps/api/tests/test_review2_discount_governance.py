"""Second outside review of feature 2: four claims, each pinned here.

Written as failing tests FIRST, on the r2 tree, before any fix.

1. The idempotency fingerprint ignored ``manual_discount``, so the same key
   resent with a different discount returned the first invoice silently instead
   of conflicting.
2. The discount audit wrote ``source: loyalty_redemption`` and
   ``points_redeemed: 0`` even when the discount was a cashier's manual one.
3. A manual discount was bounded only by the branch cap: no permission of its own.
4. The old/new era test (``subtotal + tax == total``) misjudges an invoice that
   carries BOTH a manual discount and a loyalty redemption when the loyalty
   switch is off, so a full return refunds less than the customer paid.
"""

import datetime as dt
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import (
    AuditLog,
    Branch,
    Invoice,
    InvoiceItem,
    Medication,
    MedicationBarcode,
    MedicationPackaging,
    Role,
    User,
)
from pharmaos_api.security.passwords import hash_password
from pharmaos_api.services import (
    config_service,
    customer_service,
    inventory_service,
    return_service,
    sales_service,
)
from pharmaos_api.services.return_service import ReturnLine
from pharmaos_api.services.sales_service import SaleLine
from pharmaos_api.timeutil import pharmacy_today


@pytest.fixture
async def actor(db_session: AsyncSession, seeded_user: dict) -> User:
    return (
        await db_session.execute(select(User).where(User.username == seeded_user["username"]))
    ).scalar_one()


@pytest.fixture
async def branch(db_session: AsyncSession) -> Branch:
    b = Branch(name=f"مراجعة {uuid.uuid4().hex[:6]}", country_code="EG", currency_code="EGP")
    db_session.add(b)
    await db_session.commit()
    return b


async def _make_med(db_session: AsyncSession, *, price: str) -> tuple[str, str]:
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
        trade_name=f"Rev2 {uuid.uuid4().hex[:6]}", trade_name_ar="صنف", is_medicine=False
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
    barcode = f"626{uuid.uuid4().int % 10**10:010d}"
    db_session.add(MedicationBarcode(medication_id=med.id, packaging_id=box.id, barcode=barcode))
    await db_session.commit()
    return str(med.id), barcode


async def _receive(
    db_session: AsyncSession, actor: User, branch: Branch, med_id: str, *, qty: str = "10"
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


async def _user_with_role(db_session: AsyncSession, role_code: str) -> User:
    role = (await db_session.execute(select(Role).where(Role.code == role_code))).scalar_one()
    user = User(
        username=f"{role_code}_{uuid.uuid4().hex[:8]}",
        full_name=f"اختبار {role_code}",
        password_hash=hash_password("T3st@user!"),
        role_id=role.id,
    )
    db_session.add(user)
    await db_session.commit()
    return user


# --------------------------------------------------------------------------
# 1. idempotency fingerprint must cover the manual discount
# --------------------------------------------------------------------------
async def test_same_key_with_a_different_manual_discount_is_a_conflict(
    db_session: AsyncSession, actor: User, branch: Branch
) -> None:
    med_id, barcode = await _make_med(db_session, price="114.00")
    await _receive(db_session, actor, branch, med_id)
    await _set_cap(db_session, actor, branch, "20")

    first = await sales_service.create_sale(
        db_session,
        branch_id=branch.id,
        lines=[SaleLine(quantity=Decimal(1), barcode=barcode)],
        cashier=actor,
        manual_discount=Decimal("5.00"),
        idempotency_key="rev2-key-0001",
    )
    assert first.total == Decimal("109.00")

    # Same key, different discount: a different sale, so it must conflict - not
    # silently hand back the first invoice.
    with pytest.raises(ApiError) as raised:
        await sales_service.create_sale(
            db_session,
            branch_id=branch.id,
            lines=[SaleLine(quantity=Decimal(1), barcode=barcode)],
            cashier=actor,
            manual_discount=Decimal("10.00"),
            idempotency_key="rev2-key-0001",
        )
    assert raised.value.code == ErrorCode.SYNC_CONFLICT

    invoices = (
        (await db_session.execute(select(Invoice).where(Invoice.branch_id == branch.id)))
        .scalars()
        .all()
    )
    assert len(invoices) == 1


async def test_the_same_key_and_the_same_discount_still_returns_the_same_invoice(
    db_session: AsyncSession, actor: User, branch: Branch
) -> None:
    med_id, barcode = await _make_med(db_session, price="114.00")
    await _receive(db_session, actor, branch, med_id)
    await _set_cap(db_session, actor, branch, "20")

    kwargs = {
        "branch_id": branch.id,
        "lines": [SaleLine(quantity=Decimal(1), barcode=barcode)],
        "cashier": actor,
        "manual_discount": Decimal("5.00"),
        "idempotency_key": "rev2-key-0002",
    }
    first = await sales_service.create_sale(db_session, **kwargs)
    # A retry of the SAME request is not a conflict, even though the value is
    # written "5" here and "5.00" above (the fingerprint normalises the amount).
    kwargs["manual_discount"] = Decimal("5")
    second = await sales_service.create_sale(db_session, **kwargs)
    assert second.id == first.id


# --------------------------------------------------------------------------
# 2. the discount audit must name the discount it recorded
# --------------------------------------------------------------------------
async def test_a_manual_discount_is_audited_as_a_manual_discount(
    db_session: AsyncSession, actor: User, branch: Branch
) -> None:
    med_id, barcode = await _make_med(db_session, price="114.00")
    await _receive(db_session, actor, branch, med_id)
    await _set_cap(db_session, actor, branch, "20")

    invoice = await sales_service.create_sale(
        db_session,
        branch_id=branch.id,
        lines=[SaleLine(quantity=Decimal(1), barcode=barcode)],
        cashier=actor,
        manual_discount=Decimal("11.40"),
    )

    row = (
        await db_session.execute(
            select(AuditLog).where(
                AuditLog.entity_id == invoice.id,
                AuditLog.action == "invoice.discount_applied",
            )
        )
    ).scalar_one()
    meta = row.metadata_
    # The manual-amount path audits under the shipping lineage's contract:
    # source "manual_discount" with the amount, the authorising account and
    # self_authorised, alongside the branch cap it was measured against.
    assert meta["source"] == "manual_discount"
    assert Decimal(str(meta["manual_discount"])) == Decimal("11.40")
    assert Decimal(str(meta["manual_amount"])) == Decimal("11.40")
    assert meta["self_authorised"] is True
    assert Decimal(str(meta["loyalty_discount"])) == Decimal("0.00")
    assert meta["points_redeemed"] == 0
    assert Decimal(str(meta["max_discount_percent"])) == Decimal("20")
    assert meta["max_discount_amount"] == "22.80"


async def test_a_loyalty_redemption_is_audited_as_loyalty(
    db_session: AsyncSession, actor: User, branch: Branch
) -> None:
    med_id, barcode = await _make_med(db_session, price="114.00")
    await _receive(db_session, actor, branch, med_id)
    customer = await customer_service.create_customer(db_session, actor=actor, name="نقاط")
    customer.loyalty_points = 60
    await db_session.commit()

    invoice = await sales_service.create_sale(
        db_session,
        branch_id=branch.id,
        lines=[SaleLine(quantity=Decimal(1), barcode=barcode)],
        cashier=actor,
        customer_id=customer.id,
        redeem_points=60,
    )
    row = (
        await db_session.execute(
            select(AuditLog).where(
                AuditLog.entity_id == invoice.id,
                AuditLog.action == "invoice.discount_applied",
            )
        )
    ).scalar_one()
    meta = row.metadata_
    assert meta["source"] == "loyalty"
    assert meta["points_redeemed"] == 60
    assert Decimal(str(meta["manual_discount"])) == Decimal("0.00")


# --------------------------------------------------------------------------
# 3. the manual discount needs its own permission, on top of the branch cap
# --------------------------------------------------------------------------
async def test_a_cashier_cannot_grant_a_manual_discount(
    db_session: AsyncSession, actor: User, branch: Branch
) -> None:
    med_id, barcode = await _make_med(db_session, price="114.00")
    await _receive(db_session, actor, branch, med_id)
    await _set_cap(db_session, actor, branch, "20")
    cashier = await _user_with_role(db_session, "cashier")

    # The cap allows 22.80 here; the missing permission is what stops it.
    with pytest.raises(ApiError) as raised:
        await sales_service.create_sale(
            db_session,
            branch_id=branch.id,
            lines=[SaleLine(quantity=Decimal(1), barcode=barcode)],
            cashier=cashier,
            manual_discount=Decimal("5.00"),
        )
    assert raised.value.code == ErrorCode.PERMISSION_DENIED

    # The same cashier still sells at full price.
    invoice = await sales_service.create_sale(
        db_session,
        branch_id=branch.id,
        lines=[SaleLine(quantity=Decimal(1), barcode=barcode)],
        cashier=cashier,
    )
    assert invoice.total == Decimal("114.00")


async def test_a_manager_can_grant_a_manual_discount(
    db_session: AsyncSession, actor: User, branch: Branch
) -> None:
    med_id, barcode = await _make_med(db_session, price="114.00")
    await _receive(db_session, actor, branch, med_id)
    await _set_cap(db_session, actor, branch, "20")
    manager = await _user_with_role(db_session, "branch_manager")

    invoice = await sales_service.create_sale(
        db_session,
        branch_id=branch.id,
        lines=[SaleLine(quantity=Decimal(1), barcode=barcode)],
        cashier=manager,
        manual_discount=Decimal("11.40"),
    )
    assert invoice.total == Decimal("102.60")


# --------------------------------------------------------------------------
# 4. a full return refunds exactly what was paid, whatever the loyalty switch
# --------------------------------------------------------------------------
@pytest.mark.parametrize("loyalty_is_a_discount", [True, False])
async def test_a_sale_with_both_discounts_refunds_exactly_what_was_paid(
    db_session: AsyncSession,
    actor: User,
    branch: Branch,
    monkeypatch: pytest.MonkeyPatch,
    loyalty_is_a_discount: bool,
) -> None:
    monkeypatch.setattr(
        sales_service, "LOYALTY_REDEMPTION_IS_A_DISCOUNT", loyalty_is_a_discount, raising=True
    )
    med_id, barcode = await _make_med(db_session, price="114.00")
    await _receive(db_session, actor, branch, med_id)
    await _set_cap(db_session, actor, branch, "20")
    customer = await customer_service.create_customer(db_session, actor=actor, name="نقاط")
    customer.loyalty_points = 60
    await db_session.commit()

    invoice = await sales_service.create_sale(
        db_session,
        branch_id=branch.id,
        lines=[SaleLine(quantity=Decimal(1), barcode=barcode)],
        cashier=actor,
        customer_id=customer.id,
        redeem_points=60,  # 6.00 off
        manual_discount=Decimal("11.40"),  # 10% off, inside the 20% cap
    )
    assert invoice.discount_amount == Decimal("17.40")
    assert invoice.total == Decimal("96.60")

    item = (
        await db_session.execute(select(InvoiceItem).where(InvoiceItem.invoice_id == invoice.id))
    ).scalar_one()
    credit = await return_service.create_return(
        db_session,
        actor=actor,
        original_invoice_id=invoice.id,
        lines=[ReturnLine(invoice_item_id=item.id, quantity=item.quantity)],
    )
    assert credit.total == invoice.total
