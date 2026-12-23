"""WAVE 2 (D-03): credit sales (آجل), the customer receivables ledger,
collections and return relief.

Pinned here: credit needs a customer with a limit and never exceeds it (and a
refused credit sale books nothing), the ledger/payments/Z-report stay
consistent, a collection reaches the drawer, a return of a credit sale cancels
debt instead of paying out cash that was never received, the ledger is
append-only at the database level, and the permission tiers hold.
"""

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.models import (
    Branch,
    Customer,
    CustomerLedgerEntry,
    Invoice,
    Payment,
    User,
)
from pharmaos_api.services import cashier_service, inventory_service, receivables_service
from pharmaos_api.timeutil import pharmacy_today
from tests.test_pos_api import _login, _make_pos_med, _seed_role_user


@pytest.fixture
async def actor(db_session: AsyncSession, seeded_user: dict[str, Any]) -> User:
    return (
        await db_session.execute(select(User).where(User.username == seeded_user["username"]))
    ).scalar_one()


@pytest.fixture
async def branch(db_session: AsyncSession) -> Branch:
    b = Branch(name=f"فرع {uuid.uuid4().hex[:6]}", country_code="EG", currency_code="EGP")
    db_session.add(b)
    await db_session.commit()
    return b


class Env:
    def __init__(self, csrf: str, ids: dict[str, str], seller: User, drawer: Any) -> None:
        self.csrf = csrf
        self.ids = ids
        self.seller = seller
        self.drawer = drawer


async def _env(client: httpx.AsyncClient, db: AsyncSession, branch: Branch) -> Env:
    username = await _seed_role_user(db, "super_admin")
    csrf = await _login(client, username)
    seller = (await db.execute(select(User).where(User.username == username))).scalar_one()
    ids = await _make_pos_med(db)
    await inventory_service.receive_stock(
        db,
        actor=seller,
        branch_id=branch.id,
        medication_id=uuid.UUID(ids["med_id"]),
        batch_number=f"CR-{uuid.uuid4().hex[:6]}",
        expiry_date=pharmacy_today() + dt.timedelta(days=365),
        quantity=Decimal(500),
        purchase_price=Decimal("2.00"),
    )
    drawer = await cashier_service.open_session(
        db, actor=seller, branch_id=branch.id, opening_float=Decimal("100.00")
    )
    return Env(csrf, ids, seller, drawer)


async def _customer(
    db: AsyncSession, branch: Branch, *, limit: str | None, active: bool = True
) -> Customer:
    c = Customer(name=f"عميل {uuid.uuid4().hex[:6]}", is_active=active)
    if limit is not None:
        c.credit_limit = Decimal(limit)
    db.add(c)
    await db.commit()  # the QA shim grants branch membership (conftest)
    return c


def _sale(branch: Branch, env: Env, payments: list[dict[str, str]], **extra: object) -> dict:
    """Two strips of 30.00 => total 60.00."""
    body: dict[str, object] = {
        "branch_id": str(branch.id),
        "lines": [
            {
                "medication_id": env.ids["med_id"],
                "packaging_id": env.ids["strip_id"],
                "quantity": "2",
            }
        ],
        "payments": payments,
    }
    body.update(extra)
    return body


async def _post(client: httpx.AsyncClient, env: Env, body: dict) -> httpx.Response:
    return await client.post("/api/v1/pos/sale", headers={"X-CSRF-Token": env.csrf}, json=body)


async def _balance(db: AsyncSession, customer: Customer) -> Decimal:
    return await receivables_service.balance(db, customer.id)


async def test_credit_sale_books_debt_and_a_credit_tender_line(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    env = await _env(client, db_session, branch)
    cust = await _customer(db_session, branch, limit="500.00")
    r = await _post(
        client,
        env,
        _sale(
            branch,
            env,
            [{"method": "cash", "amount": "20.00"}, {"method": "credit"}],
            customer_id=str(cust.id),
        ),
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["payment_method"] == "mixed"
    assert {p["method"]: p["amount"] for p in data["payments"]} == {
        "cash": "20.00",
        "credit": "40.00",
    }
    assert await _balance(db_session, cust) == Decimal("40.00")
    entry = (
        await db_session.execute(
            select(CustomerLedgerEntry).where(CustomerLedgerEntry.customer_id == cust.id)
        )
    ).scalar_one()
    assert entry.entry_type == "credit_sale" and entry.amount == Decimal("40.00")
    assert str(entry.invoice_id) == data["invoice_id"]

    # Only the cash portion reaches the drawer.
    summary = await cashier_service.session_summary(db_session, env.drawer)
    assert summary["cash_total"] == "20.00"
    assert summary["card_total"] == "0.00"
    assert summary["expected_cash"] == "120.00"

    # Z-report: gross sales include the credit part on its own line.
    report = await cashier_service.day_report(db_session, branch_id=branch.id, day=pharmacy_today())
    assert report["total_sales"] == "60.00"
    assert report["credit_sales"] == {"count": 1, "total": "40.00"}
    assert report["cash_in_session"]["total"] == "20.00"


async def test_credit_sale_of_the_whole_total(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    env = await _env(client, db_session, branch)
    cust = await _customer(db_session, branch, limit="60.00")  # exactly the limit
    r = await _post(
        client, env, _sale(branch, env, [{"method": "credit"}], customer_id=str(cust.id))
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["payment_method"] == "credit"
    assert await _balance(db_session, cust) == Decimal("60.00")


@pytest.mark.parametrize(
    ("limit", "customer", "code"),
    [
        (None, False, "E-CRD-001"),  # no customer on the sale
        (None, True, "E-CRD-002"),  # customer without a limit => credit not allowed
        ("59.99", True, "E-CRD-003"),  # one cent over the limit
    ],
)
async def test_refused_credit_sale_books_nothing(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    limit: str | None,
    customer: bool,
    code: str,
) -> None:
    env = await _env(client, db_session, branch)
    cust = await _customer(db_session, branch, limit=limit)
    extra: dict[str, object] = {"customer_id": str(cust.id)} if customer else {}
    r = await _post(client, env, _sale(branch, env, [{"method": "credit"}], **extra))
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == code
    assert await _balance(db_session, cust) == Decimal("0.00")
    assert (
        await db_session.execute(select(Invoice).where(Invoice.branch_id == branch.id))
    ).first() is None
    assert (
        await db_session.execute(select(Payment).where(Payment.branch_id == branch.id))
    ).first() is None


async def test_limit_counts_the_existing_balance(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    env = await _env(client, db_session, branch)
    cust = await _customer(db_session, branch, limit="100.00")
    ok = await _post(
        client, env, _sale(branch, env, [{"method": "credit"}], customer_id=str(cust.id))
    )
    assert ok.status_code == 200, ok.text  # 60 of 100 used
    second = await _post(
        client, env, _sale(branch, env, [{"method": "credit"}], customer_id=str(cust.id))
    )
    assert second.status_code == 422
    assert second.json()["error"]["code"] == "E-CRD-003"
    assert second.json()["error"]["details"]["available"] == "40.00"
    assert await _balance(db_session, cust) == Decimal("60.00")


async def test_collection_reduces_debt_and_reaches_the_drawer(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    env = await _env(client, db_session, branch)
    cust = await _customer(db_session, branch, limit="500.00")
    assert (
        await _post(
            client, env, _sale(branch, env, [{"method": "credit"}], customer_id=str(cust.id))
        )
    ).status_code == 200

    async def collect(amount: str, method: str) -> httpx.Response:
        return await client.post(
            f"/api/v1/customers/{cust.id}/collections",
            headers={"X-CSRF-Token": env.csrf},
            json={"branch_id": str(branch.id), "amount": amount, "method": method},
        )

    first = await collect("25.00", "cash")
    assert first.status_code == 200, first.text
    assert first.json()["data"]["balance"] == "35.00"
    assert (await collect("10.00", "card")).json()["data"]["balance"] == "25.00"

    # More than is owed is refused: there is no customer credit balance yet.
    over = await collect("25.01", "cash")
    assert over.status_code == 422 and over.json()["error"]["code"] == "E-CRD-004"
    assert await _balance(db_session, cust) == Decimal("25.00")

    summary = await cashier_service.session_summary(db_session, env.drawer)
    assert summary["cash_total"] == "25.00" and summary["cash_collections"] == "25.00"
    assert summary["card_total"] == "10.00" and summary["card_collections"] == "10.00"
    assert summary["expected_cash"] == "125.00"  # float 100 + 25 collected in cash

    report = await cashier_service.day_report(db_session, branch_id=branch.id, day=pharmacy_today())
    assert report["collections_cash"] == {"count": 1, "total": "25.00"}
    assert report["collections_card"] == {"count": 1, "total": "10.00"}
    assert report["total_sales"] == "60.00"  # collections are not sales

    ledger = (await client.get(f"/api/v1/customers/{cust.id}/ledger")).json()["data"]
    assert ledger["balance"] == "25.00" and ledger["credit_limit"] == "500.00"
    assert [e["entry_type"] for e in ledger["entries"]] == [
        "collection",
        "collection",
        "credit_sale",
    ]

    debtors = (
        await client.get("/api/v1/receivables/debtors", params={"branch_id": str(branch.id)})
    ).json()["data"]
    assert debtors["total_outstanding"] == "25.00"
    assert [d["customer_id"] for d in debtors["debtors"]] == [str(cust.id)]

    # Paid in full => leaves the debtors list.
    assert (await collect("25.00", "cash")).json()["data"]["balance"] == "0.00"
    debtors = (
        await client.get("/api/v1/receivables/debtors", params={"branch_id": str(branch.id)})
    ).json()["data"]
    assert debtors["debtors"] == []


async def test_return_of_a_credit_sale_cancels_debt_before_paying_cash(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    env = await _env(client, db_session, branch)
    cust = await _customer(db_session, branch, limit="500.00")
    sale = (
        await _post(
            client,
            env,
            _sale(
                branch,
                env,
                [{"method": "cash", "amount": "20.00"}, {"method": "credit"}],
                customer_id=str(cust.id),
            ),
        )
    ).json()["data"]
    item_id = (
        await db_session.execute(
            text("SELECT id FROM invoice_items WHERE invoice_id = :i"),
            {"i": uuid.UUID(sale["invoice_id"])},
        )
    ).scalar_one()

    async def ret(qty: str) -> httpx.Response:
        return await client.post(
            "/api/v1/returns",
            headers={"X-CSRF-Token": env.csrf},
            json={
                "original_invoice_id": sale["invoice_id"],
                "lines": [{"invoice_item_id": str(item_id), "quantity": qty}],
                "refund_method": "cash",
            },
        )

    # Sold 60 = 20 cash + 40 debt. Returning one strip (30) is fully covered by debt.
    assert (await ret("1")).status_code == 200
    assert await _balance(db_session, cust) == Decimal("10.00")
    # Returning the second strip: 10 of debt left, so 10 cancelled + 20 paid in cash.
    assert (await ret("1")).status_code == 200
    assert await _balance(db_session, cust) == Decimal("0.00")

    rows = (
        await db_session.execute(
            select(Payment.method, Payment.amount).where(
                Payment.branch_id == branch.id, Payment.return_id.is_not(None)
            )
        )
    ).all()
    refunds: dict[str, Decimal] = {}
    for method, amount in rows:
        refunds[str(method)] = refunds.get(str(method), Decimal(0)) + Decimal(amount)
    assert refunds == {"credit": Decimal("-40.00"), "cash": Decimal("-20.00")}

    summary = await cashier_service.session_summary(db_session, env.drawer)
    # Drawer: float 100 + 20 cash sale - 20 cash actually paid out.
    assert summary["expected_cash"] == "100.00"

    report = await cashier_service.day_report(db_session, branch_id=branch.id, day=pharmacy_today())
    assert report["refunds_debt_relief"] == {"count": 2, "total": "40.00"}
    assert report["refunds_cash"]["total"] == "20.00"
    assert report["total_refunds"] == "60.00"
    assert report["net_total_sales"] == "0.00"


async def test_return_after_the_customer_paid_refunds_cash_in_full(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    env = await _env(client, db_session, branch)
    cust = await _customer(db_session, branch, limit="500.00")
    sale = (
        await _post(
            client, env, _sale(branch, env, [{"method": "credit"}], customer_id=str(cust.id))
        )
    ).json()["data"]
    await receivables_service.collect(
        db_session,
        actor=env.seller,
        customer_id=cust.id,
        branch_id=branch.id,
        amount=Decimal("60.00"),
        method="cash",
    )
    item_id = (
        await db_session.execute(
            text("SELECT id FROM invoice_items WHERE invoice_id = :i"),
            {"i": uuid.UUID(sale["invoice_id"])},
        )
    ).scalar_one()
    r = await client.post(
        "/api/v1/returns",
        headers={"X-CSRF-Token": env.csrf},
        json={
            "original_invoice_id": sale["invoice_id"],
            "lines": [{"invoice_item_id": str(item_id), "quantity": "1"}],
            "refund_method": "cash",
        },
    )
    assert r.status_code == 200, r.text
    # The customer owed nothing, so there is no debt to cancel: 30 cash goes back.
    assert await _balance(db_session, cust) == Decimal("0.00")
    cash_refund = (
        await db_session.execute(
            select(Payment.amount).where(
                Payment.return_id.is_not(None),
                Payment.method == "cash",
                Payment.branch_id == branch.id,
            )
        )
    ).scalar_one()
    assert cash_refund == Decimal("-30.00")


async def test_ledger_is_append_only_in_the_database(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    env = await _env(client, db_session, branch)
    cust = await _customer(db_session, branch, limit="500.00")
    cust_id = cust.id
    assert (
        await _post(
            client, env, _sale(branch, env, [{"method": "credit"}], customer_id=str(cust.id))
        )
    ).status_code == 200
    for sql in (
        "UPDATE customer_ledger_entries SET amount = 1 WHERE customer_id = :c",
        "DELETE FROM customer_ledger_entries WHERE customer_id = :c",
    ):
        with pytest.raises(DBAPIError, match="append-only"):
            await db_session.execute(text(sql), {"c": cust_id})
        await db_session.rollback()
    assert await receivables_service.balance(db_session, cust_id) == Decimal("60.00")


async def test_permission_tiers_and_limit_changes(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    cust = await _customer(db_session, branch, limit=None)
    cashier_name = await _seed_role_user(db_session, "cashier")
    csrf = await _login(client, cashier_name)

    # A cashier may see and collect, but not change the credit limit.
    assert (await client.get(f"/api/v1/customers/{cust.id}/ledger")).status_code == 200
    denied = await client.put(
        f"/api/v1/customers/{cust.id}/credit-limit",
        headers={"X-CSRF-Token": csrf},
        json={"credit_limit": "100.00"},
    )
    assert denied.status_code == 403 and denied.json()["error"]["code"] == "E-AUTH-002"

    # A manager sets it; clearing it (null) stops new credit.
    mgr_name = await _seed_role_user(db_session, "super_admin")
    mgr_csrf = await _login(client, mgr_name)
    ok = await client.put(
        f"/api/v1/customers/{cust.id}/credit-limit",
        headers={"X-CSRF-Token": mgr_csrf},
        json={"credit_limit": "250.00"},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["data"]["credit_limit"] == "250.00"
    negative = await client.put(
        f"/api/v1/customers/{cust.id}/credit-limit",
        headers={"X-CSRF-Token": mgr_csrf},
        json={"credit_limit": "-1"},
    )
    assert negative.status_code == 422
    cleared = await client.put(
        f"/api/v1/customers/{cust.id}/credit-limit",
        headers={"X-CSRF-Token": mgr_csrf},
        json={"credit_limit": None},
    )
    assert cleared.json()["data"]["credit_limit"] is None
