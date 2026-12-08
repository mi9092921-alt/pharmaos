"""Regression tests for the whole-repo audit (Dec 2026).

Each test here fails on the pre-audit tree and passes after the fix it names.
They are all quantity/credit precision bugs: the same class of defect that lets a
pharmacy refund money without returning stock, or move stock without moving the
ledger.
"""

import asyncio
import datetime as dt
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.errors import ApiError
from pharmaos_api.models import (
    AuditLog,
    Branch,
    Customer,
    ExpenseCategory,
    InvoiceItem,
    Medication,
    MedicationBarcode,
    MedicationPackaging,
    Role,
    User,
)
from pharmaos_api.security.passwords import hash_password
from pharmaos_api.services import (
    customer_service,
    expense_service,
    inventory_service,
    return_service,
    sales_service,
    users_admin_service,
)
from pharmaos_api.services.sales_service import SaleLine


@pytest.fixture
async def actor(db_session: AsyncSession, seeded_user: dict) -> User:
    return (
        await db_session.execute(select(User).where(User.username == seeded_user["username"]))
    ).scalar_one()


@pytest.fixture
async def branch(db_session: AsyncSession) -> Branch:
    b = Branch(name=f"audit {uuid.uuid4().hex[:6]}", country_code="EG", currency_code="EGP")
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
        trade_name=f"Aud {uuid.uuid4().hex[:6]}", trade_name_ar="صنف", is_medicine=True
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
    barcode = f"628{uuid.uuid4().int % 10**10:010d}"
    db_session.add(MedicationBarcode(medication_id=med.id, packaging_id=box.id, barcode=barcode))
    await db_session.commit()
    return str(med.id), barcode


async def _receive(db_session, actor, branch, med_id, *, qty):  # type: ignore[no-untyped-def]
    return await inventory_service.receive_stock(
        db_session,
        actor=actor,
        branch_id=branch.id,
        medication_id=uuid.UUID(med_id),
        batch_number=f"B-{uuid.uuid4().hex[:6]}",
        expiry_date=dt.date.today() + dt.timedelta(days=365),
        quantity=Decimal(qty),
        purchase_price=Decimal("1.00"),
    )


# ---------------------------------------------------------------------------
# 1. A sale line whose quantity rounds away to nothing must be refused.
#    Before the fix the invoice was written with a total and NO invoice_item and
#    NO stock movement: the customer is charged, the shelf never moves.
# ---------------------------------------------------------------------------
async def test_sale_line_that_rounds_to_zero_smallest_units_is_refused(
    db_session: AsyncSession, actor: User, branch: Branch
) -> None:
    med_id, barcode = await _make_med(db_session, price="50.00")
    await _receive(db_session, actor, branch, med_id, qty="10")

    with pytest.raises(ApiError):
        await sales_service.create_sale(
            db_session,
            branch_id=branch.id,
            lines=[SaleLine(quantity=Decimal("0.0004"), barcode=barcode)],
            cashier=actor,
        )

    count = (
        await db_session.execute(
            text("SELECT COUNT(*) FROM invoices WHERE branch_id = :b").bindparams(b=branch.id)
        )
    ).scalar_one()
    assert count == 0, "a refused sale must leave no invoice behind"


# ---------------------------------------------------------------------------
# 2. Naming the same sale line twice must not slip past the sold-quantity cap.
#    Before the fix each entry was checked against the already-RETURNED quantity
#    only, so [2, 2] on a 3-unit line refunded 4 units and restocked 4.
# ---------------------------------------------------------------------------
async def test_return_cannot_exceed_the_sold_quantity_by_repeating_a_line(
    db_session: AsyncSession, actor: User, branch: Branch
) -> None:
    med_id, barcode = await _make_med(db_session, price="50.00")
    await _receive(db_session, actor, branch, med_id, qty="10")
    invoice = await sales_service.create_sale(
        db_session,
        branch_id=branch.id,
        lines=[SaleLine(quantity=Decimal("3"), barcode=barcode)],
        cashier=actor,
    )
    item = (
        await db_session.execute(select(InvoiceItem).where(InvoiceItem.invoice_id == invoice.id))
    ).scalar_one()

    with pytest.raises(ApiError):
        await return_service.create_return(
            db_session,
            actor=actor,
            original_invoice_id=invoice.id,
            lines=[
                return_service.ReturnLine(invoice_item_id=item.id, quantity=Decimal("2")),
                return_service.ReturnLine(invoice_item_id=item.id, quantity=Decimal("2")),
            ],
            reason="تكرار السطر",
        )


# ---------------------------------------------------------------------------
# 3. A sub-milligram return quantity used to be stored as 0.000 while the credit
#    was computed from the raw value: the "already returned" counter never moved,
#    so the same request refunded again and again, returning no stock.
# ---------------------------------------------------------------------------
async def test_return_rejects_a_quantity_below_the_stored_precision(
    db_session: AsyncSession, actor: User, branch: Branch
) -> None:
    med_id, barcode = await _make_med(db_session, price="1000.00")
    await _receive(db_session, actor, branch, med_id, qty="10")
    invoice = await sales_service.create_sale(
        db_session,
        branch_id=branch.id,
        lines=[SaleLine(quantity=Decimal("1"), barcode=barcode)],
        cashier=actor,
    )
    item = (
        await db_session.execute(select(InvoiceItem).where(InvoiceItem.invoice_id == invoice.id))
    ).scalar_one()

    with pytest.raises(ApiError):
        await return_service.create_return(
            db_session,
            actor=actor,
            original_invoice_id=invoice.id,
            lines=[return_service.ReturnLine(invoice_item_id=item.id, quantity=Decimal("0.0004"))],
            reason="كسور",
        )

    refunded = (
        await db_session.execute(
            text("SELECT COUNT(*) FROM returns WHERE original_invoice_id = :i").bindparams(
                i=invoice.id
            )
        )
    ).scalar_one()
    assert refunded == 0


# ---------------------------------------------------------------------------
# 4. Receiving stock with more precision than the batch column keeps drives the
#    derived cache away from the batch truth: the batch stores 1.000 while the
#    cache is credited 1.0004, and inventory drift-check reports a phantom unit.
# ---------------------------------------------------------------------------
async def test_receiving_a_quantity_below_stored_precision_is_refused(
    db_session: AsyncSession, actor: User, branch: Branch
) -> None:
    med_id, _ = await _make_med(db_session, price="10.00")

    with pytest.raises(ApiError):
        await _receive(db_session, actor, branch, med_id, qty="1.0004")

    drift = await inventory_service.drift_check(db_session, branch.id)
    assert drift == []


# ---------------------------------------------------------------------------
# 5. The same precision rule on a manual adjustment (count correction).
# ---------------------------------------------------------------------------
async def test_adjusting_a_quantity_below_stored_precision_is_refused(
    db_session: AsyncSession, actor: User, branch: Branch
) -> None:
    med_id, _ = await _make_med(db_session, price="10.00")
    batch = await _receive(db_session, actor, branch, med_id, qty="5")

    with pytest.raises(ApiError):
        await inventory_service.adjust_batch(
            db_session,
            actor=actor,
            batch=batch,
            quantity_delta=Decimal("0.0004"),
            reason="كسور",
        )

    drift = await inventory_service.drift_check(db_session, branch.id)
    assert drift == []


# ---------------------------------------------------------------------------
# 6. The mobile rate limiter claims a bounded table. It only dropped buckets that
#    were ALREADY empty, so a caller sending a fresh key per request (a garbage
#    refresh token is enough) grew the dict without limit — memory the device does
#    not have. Pruning by age keeps the bound real.
# ---------------------------------------------------------------------------
def test_mobile_rate_limiter_memory_is_bounded() -> None:
    from pharmaos_api.services.mobile_limits import SlidingWindow

    window = SlidingWindow(max_keys=100)
    for i in range(500):
        window.hit("refresh_token", f"digest-{i}")
    assert len(window._hits) <= 100


# ---------------------------------------------------------------------------
# 7. A full return of a FEFO-split line must refund exactly what was paid.
#    Before the fix each slice's credit was rounded on its own from
#    unit_price x quantity x paid_ratio, so three 4.45 slices of a 13.35 line
#    under a 0.20 loyalty discount refunded 13.14 instead of 13.15 (the customer
#    loses a piaster) and other prices refunded a piaster too much.
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("price", "redeem_points", "expected_total"),
    [
        ("4.45", 2, "13.15"),
        ("3.33", 1, "9.89"),
        ("12.35", 2, "36.85"),
        ("33.33", 1, "99.89"),
    ],
)
async def test_full_return_of_every_slice_refunds_exactly_what_was_paid(
    db_session: AsyncSession,
    actor: User,
    branch: Branch,
    price: str,
    redeem_points: int,
    expected_total: str,
) -> None:
    from pharmaos_api.models import Customer

    med_id, barcode = await _make_med(db_session, price=price)
    # Three batches of one unit each => the sale splits into three FEFO slices.
    for _ in range(3):
        await _receive(db_session, actor, branch, med_id, qty="1")

    customer = Customer(name=f"cust {uuid.uuid4().hex[:6]}", loyalty_points=Decimal("50"))
    db_session.add(customer)
    await db_session.commit()

    invoice = await sales_service.create_sale(
        db_session,
        branch_id=branch.id,
        lines=[SaleLine(quantity=Decimal("3"), barcode=barcode)],
        cashier=actor,
        customer_id=customer.id,
        redeem_points=redeem_points,
    )
    assert invoice.total == Decimal(expected_total)

    items = (
        (
            await db_session.execute(
                select(InvoiceItem)
                .where(InvoiceItem.invoice_id == invoice.id)
                .order_by(InvoiceItem.created_at)
            )
        )
        .scalars()
        .all()
    )
    assert len(items) == 3, "the sale must be sliced across the three batches"

    refunded = Decimal("0.00")
    for item in items:
        credit = await return_service.create_return(
            db_session,
            actor=actor,
            original_invoice_id=invoice.id,
            lines=[return_service.ReturnLine(invoice_item_id=item.id, quantity=item.quantity)],
            reason="full return",
        )
        refunded += credit.total
    assert refunded == invoice.total


@pytest.mark.parametrize("price", ["24.99", "12.49", "3.33", "0.05"])
async def test_full_return_of_fractional_slices_refunds_the_line_total(
    db_session: AsyncSession, actor: User, branch: Branch, price: str
) -> None:
    """No discount at all: two 1.5-unit slices of a 3-unit line.

    round(unit_price x 1.5) on its own is not half the line total at these prices
    (24.99 x 3 = 74.97 refunded 74.96; 0.05 x 3 = 0.15 refunded 0.16), and with no
    discount the never-more-than-paid trim never runs. The credit must come from each
    slice's recorded total, so the two halves add back to exactly the line total.
    """
    med_id, barcode = await _make_med(db_session, price=price)
    await _receive(db_session, actor, branch, med_id, qty="1.5")
    await _receive(db_session, actor, branch, med_id, qty="1.5")

    invoice = await sales_service.create_sale(
        db_session,
        branch_id=branch.id,
        lines=[SaleLine(quantity=Decimal("3"), barcode=barcode)],
        cashier=actor,
    )
    items = (
        (
            await db_session.execute(
                select(InvoiceItem)
                .where(InvoiceItem.invoice_id == invoice.id)
                .order_by(InvoiceItem.created_at)
            )
        )
        .scalars()
        .all()
    )
    assert len(items) == 2

    refunded = Decimal("0.00")
    for item in items:
        credit = await return_service.create_return(
            db_session,
            actor=actor,
            original_invoice_id=invoice.id,
            lines=[return_service.ReturnLine(invoice_item_id=item.id, quantity=item.quantity)],
            reason="full return",
        )
        refunded += credit.total
    assert refunded == invoice.total


def test_restore_drill_reads_five_named_counts(monkeypatch, tmp_path) -> None:
    """The drill must not depend on which psql is on PATH.

    psql 14 prints only the LAST result of a multi-statement -c while psql 15+ prints
    all of them, so five statements in one -c read as one count on an operator machine
    with an older psql and a healthy backup was reported as broken. One UNION ALL
    returns five named rows on every version.
    """
    from types import SimpleNamespace

    from pharmaos_api.services import backup_service

    def fake_run(args, input=None):  # noqa: A002 - mirrors _run's signature
        if str(args[0]).endswith("pg_restore"):
            return SimpleNamespace(stdout=b"")
        return SimpleNamespace(
            stdout=b"users|3\npermissions|10\nmedications|7\ninvoices|42\naudit_logs|99\n"
        )

    monkeypatch.setattr(backup_service, "_run", fake_run)
    monkeypatch.setattr(
        backup_service, "decrypt_backup", lambda path: {"db.dump": b"x", "keys.json": b"{}"}
    )
    monkeypatch.setattr(
        backup_service, "_parse_keys", lambda members, require_db_password=True: {}
    )
    monkeypatch.setattr(backup_service.pg_bin, "resolve", lambda name: name)

    counts = backup_service.restore_drill(
        tmp_path / "b.phbackup", drill_database_url="postgresql://u@127.0.0.1:5432/scratch"
    )
    assert counts == {
        "users": 3,
        "permissions": 10,
        "medications": 7,
        "invoices": 42,
        "audit_logs": 99,
    }


# ---------------------- audit-trail completeness (round 5) -------------------


async def _mk_user(session: AsyncSession, role_code: str = "super_admin") -> User:
    role = (await session.execute(select(Role).where(Role.code == role_code))).scalar_one()
    user = User(
        username=f"aud_{uuid.uuid4().hex[:10]}",
        full_name="مستخدم تدقيق",
        password_hash=hash_password("T3st@user!"),
        role_id=role.id,
    )
    session.add(user)
    await session.commit()
    return user


async def _audit_rows(
    session: AsyncSession, action: str, entity_id: uuid.UUID
) -> list[AuditLog]:
    return list(
        (
            await session.execute(
                select(AuditLog).where(
                    AuditLog.action == action, AuditLog.entity_id == entity_id
                )
            )
        )
        .scalars()
        .all()
    )


async def test_admin_password_reset_writes_an_audit_row(db_session: AsyncSession) -> None:
    """An admin resetting another user's password is an account-takeover
    capability; it used to leave only a mobile token_version_bump."""
    actor = await _mk_user(db_session)
    target = await _mk_user(db_session, "pharmacist")
    await users_admin_service.reset_user_password(
        db_session, actor=actor, user=target, new_password="N3w@pass!x"
    )
    rows = await _audit_rows(db_session, "user.password_reset", target.id)
    assert len(rows) == 1
    assert rows[0].actor_user_id == actor.id
    assert "N3w@pass!x" not in str(rows[0].metadata_)


async def test_phone_change_writes_an_audit_row_without_the_number(
    db_session: AsyncSession,
) -> None:
    actor = await _mk_user(db_session)
    target = await _mk_user(db_session, "pharmacist")
    await users_admin_service.update_user_profile(
        db_session, actor=actor, user=target, phone="+201234567890", set_phone=True
    )
    rows = await _audit_rows(db_session, "user.profile_changed", target.id)
    assert len(rows) == 1
    assert rows[0].metadata_["fields"] == ["phone"]
    assert "201234567890" not in str(rows[0].metadata_)


async def test_expense_deletion_writes_an_audit_row(db_session: AsyncSession) -> None:
    """Deleting an expense lifts reported profit; the trail cannot be a mutable
    updated_by column."""
    actor = await _mk_user(db_session)
    branch = Branch(name=f"فرع {uuid.uuid4().hex[:6]}", country_code="EG", currency_code="EGP")
    db_session.add(branch)
    await db_session.flush()
    category = ExpenseCategory(name_ar=f"مصروف {uuid.uuid4().hex[:6]}")
    db_session.add(category)
    await db_session.commit()
    expense = await expense_service.create_expense(
        db_session,
        actor=actor,
        branch_id=branch.id,
        expense_category_id=category.id,
        amount=Decimal("250.00"),
        expense_date=dt.date.today(),
    )
    await expense_service.delete_expense(db_session, actor=actor, expense=expense)
    rows = await _audit_rows(db_session, "expense.deleted", expense.id)
    assert len(rows) == 1
    assert rows[0].metadata_["amount"] == "250.00"


async def test_two_super_admins_cannot_demote_each_other(db_session: AsyncSession) -> None:
    """Both demotions used to succeed, leaving the install with no administrator:
    each transaction read the pre-change set of super_admins."""
    from pharmaos_api.db import get_session_factory

    first_admin = await _mk_user(db_session)
    second_admin = await _mk_user(db_session)
    role = (await db_session.execute(select(Role).where(Role.code == "super_admin"))).scalar_one()
    others = (
        (
            await db_session.execute(
                select(User.id).where(
                    User.role_id == role.id,
                    User.is_active.is_(True),
                    User.is_deleted.is_(False),
                    User.id.not_in([first_admin.id, second_admin.id]),
                )
            )
        )
        .scalars()
        .all()
    )
    await db_session.execute(
        text("UPDATE users SET is_active = FALSE WHERE id = ANY(:ids)").bindparams(ids=others)
    )
    await db_session.commit()
    try:
        factory = get_session_factory()
        async with factory() as session_one, factory() as session_two:
            actor_one = await session_one.get(User, first_admin.id)
            target_one = await session_one.get(User, second_admin.id)
            demote_second = asyncio.create_task(
                users_admin_service.change_user_role(
                    session_one, actor=actor_one, user=target_one, role_code="pharmacist"
                )
            )
            await asyncio.sleep(0.3)  # let the first transaction take the lock
            actor_two = await session_two.get(User, second_admin.id)
            target_two = await session_two.get(User, first_admin.id)
            demote_first = asyncio.create_task(
                users_admin_service.change_user_role(
                    session_two, actor=actor_two, user=target_two, role_code="pharmacist"
                )
            )
            await demote_second
            with pytest.raises(ApiError):
                await asyncio.wait_for(demote_first, timeout=20)
    finally:
        await db_session.execute(
            text("UPDATE users SET is_active = TRUE WHERE id = ANY(:ids)").bindparams(ids=others)
        )
        await db_session.commit()


async def test_loyalty_reversal_in_slices_returns_what_the_sale_granted(
    db_session: AsyncSession,
) -> None:
    """Earn floors once on the whole total; reversal used to floor every slice,
    so 4 x 30.00 with a 10.00 redemption (110 points earned) reversed 27 four
    times and the customer kept 2 points per buy-and-return cycle."""
    actor = await _mk_user(db_session)
    customer = Customer(name=f"عميل {uuid.uuid4().hex[:6]}", loyalty_points=110)
    db_session.add(customer)
    await db_session.commit()

    assert customer_service.points_for_amount(Decimal("110.00")) == 110
    refunded = Decimal("0.00")
    reversed_total = 0
    for _ in range(4):
        reversed_total += await customer_service.reverse_for_return(
            db_session,
            actor=actor,
            customer_id=customer.id,
            refunded_total=Decimal("27.50"),
            return_id=uuid.uuid4(),
            already_refunded=refunded,
        )
        refunded += Decimal("27.50")
    await db_session.commit()
    assert refunded == Decimal("110.00")
    assert reversed_total == 110
    refreshed = await db_session.get(Customer, customer.id)
    assert refreshed is not None and int(refreshed.loyalty_points) == 0
