# ruff: noqa: F811, F401  (fixtures are imported from test_receivables_w2)
"""WAVE 2 (D-04): store credit (رصيد متجر) — issued by a return refunded as store
credit, spent as a sale tender. Pinned: the credit has an owner (no customer =>
rejected before any stock moves), the balance is exact, spending needs enough
balance and books nothing when refused, neither drawer nor card moves, the Z
report keeps gross/net right, and the ledger is append-only."""

import datetime as dt
import uuid
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.models import Branch, CustomerStoreCreditEntry, Invoice, Payment
from pharmaos_api.services import cashier_service, store_credit_service
from pharmaos_api.timeutil import pharmacy_today
from tests.test_receivables_w2 import (  # noqa: F401  (fixtures + helpers)
    _customer,
    _env,
    _post,
    _sale,
    actor,
    branch,
)


async def _item_id(db: AsyncSession, invoice_id: str) -> uuid.UUID:
    return (
        await db.execute(
            text("SELECT id FROM invoice_items WHERE invoice_id = :i"),
            {"i": uuid.UUID(invoice_id)},
        )
    ).scalar_one()


async def _return(client, env, invoice_id, item_id, qty, method):
    return await client.post(
        "/api/v1/returns",
        headers={"X-CSRF-Token": env.csrf},
        json={
            "original_invoice_id": invoice_id,
            "lines": [{"invoice_item_id": str(item_id), "quantity": qty}],
            "refund_method": method,
        },
    )


async def test_return_as_store_credit_issues_a_balance_that_can_be_spent(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    env = await _env(client, db_session, branch)
    cust = await _customer(db_session, branch, limit=None)
    cust_id = cust.id
    sale = (
        await _post(client, env, _sale(branch, env, [{"method": "cash"}], customer_id=str(cust_id)))
    ).json()["data"]
    item_id = await _item_id(db_session, sale["invoice_id"])

    r = await _return(client, env, sale["invoice_id"], item_id, "1", "store_credit")
    assert r.status_code == 200, r.text
    assert await store_credit_service.balance(db_session, cust_id) == Decimal("30.00")
    api = (await client.get(f"/api/v1/customers/{cust_id}/store-credit")).json()["data"]
    assert api["balance"] == "30.00" and api["entries"][0]["entry_type"] == "issue"

    # Spend it all on a new 60.00 sale: 30 store credit + the rest in cash.
    second = await _post(
        client,
        env,
        _sale(
            branch,
            env,
            [{"method": "store_credit", "amount": "30.00"}, {"method": "cash"}],
            customer_id=str(cust_id),
        ),
    )
    assert second.status_code == 200, second.text
    data = second.json()["data"]
    assert data["payment_method"] == "mixed"
    assert {p["method"]: p["amount"] for p in data["payments"]} == {
        "store_credit": "30.00",
        "cash": "30.00",
    }
    assert await store_credit_service.balance(db_session, cust_id) == Decimal("0.00")

    # Drawer: float 100 + 60 cash (1st sale) + 30 cash (2nd); the store-credit
    # refund and the store-credit tender moved no cash at all.
    summary = await cashier_service.session_summary(db_session, env.drawer)
    assert summary["expected_cash"] == "190.00"

    report = await cashier_service.day_report(db_session, branch_id=branch.id, day=pharmacy_today())
    assert report["total_sales"] == "120.00"
    assert report["store_credit_sales"] == {"count": 1, "total": "30.00"}
    assert report["refunds_store_credit"]["total"] == "30.00"
    assert report["net_total_sales"] == "90.00"


async def test_store_credit_refund_without_a_customer_is_rejected_before_stock_moves(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    env = await _env(client, db_session, branch)
    sale = (await _post(client, env, _sale(branch, env, [{"method": "cash"}]))).json()["data"]
    item_id = await _item_id(db_session, sale["invoice_id"])
    r = await _return(client, env, sale["invoice_id"], item_id, "1", "store_credit")
    assert r.status_code == 422 and r.json()["error"]["code"] == "E-CRD-005"
    # Nothing booked: only the sale's own payment row exists.
    assert (
        await db_session.execute(
            select(Payment).where(Payment.branch_id == branch.id, Payment.return_id.is_not(None))
        )
    ).first() is None
    # A normal cash refund of the same invoice still works (no state was left behind).
    ok = await _return(client, env, sale["invoice_id"], item_id, "2", "cash")
    assert ok.status_code == 200, ok.text


@pytest.mark.parametrize(
    ("with_customer", "code"),
    [(False, "E-CRD-005"), (True, "E-CRD-006")],
)
async def test_refused_store_credit_tender_books_nothing(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    with_customer: bool,
    code: str,
) -> None:
    env = await _env(client, db_session, branch)
    cust = await _customer(db_session, branch, limit=None)
    extra = {"customer_id": str(cust.id)} if with_customer else {}
    r = await _post(client, env, _sale(branch, env, [{"method": "store_credit"}], **extra))
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == code
    assert (
        await db_session.execute(select(Invoice).where(Invoice.branch_id == branch.id))
    ).first() is None
    assert (
        await db_session.execute(
            select(CustomerStoreCreditEntry.id).where(
                CustomerStoreCreditEntry.branch_id == branch.id
            )
        )
    ).first() is None


async def test_store_credit_return_of_a_credit_sale_relieves_debt_first(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    """Debt relief (D-03) comes before store credit: no credit is issued for
    money the customer never paid."""
    env = await _env(client, db_session, branch)
    cust = await _customer(db_session, branch, limit="500.00")
    cust_id = cust.id
    sale = (
        await _post(
            client, env, _sale(branch, env, [{"method": "credit"}], customer_id=str(cust_id))
        )
    ).json()["data"]
    item_id = await _item_id(db_session, sale["invoice_id"])
    r = await _return(client, env, sale["invoice_id"], item_id, "1", "store_credit")
    assert r.status_code == 200, r.text
    assert await store_credit_service.balance(db_session, cust_id) == Decimal("0.00")
    from pharmaos_api.services import receivables_service

    assert await receivables_service.balance(db_session, cust_id) == Decimal("30.00")


async def test_store_credit_ledger_is_append_only(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    env = await _env(client, db_session, branch)
    cust = await _customer(db_session, branch, limit=None)
    cust_id = cust.id
    sale = (
        await _post(client, env, _sale(branch, env, [{"method": "cash"}], customer_id=str(cust_id)))
    ).json()["data"]
    item_id = await _item_id(db_session, sale["invoice_id"])
    assert (
        await _return(client, env, sale["invoice_id"], item_id, "1", "store_credit")
    ).status_code == 200
    for sql in (
        "UPDATE customer_store_credit_entries SET amount = 1 WHERE customer_id = :c",
        "DELETE FROM customer_store_credit_entries WHERE customer_id = :c",
    ):
        with pytest.raises(DBAPIError, match="append-only"):
            await db_session.execute(text(sql), {"c": cust_id})
        await db_session.rollback()
    assert await store_credit_service.balance(db_session, cust_id) == Decimal("30.00")
