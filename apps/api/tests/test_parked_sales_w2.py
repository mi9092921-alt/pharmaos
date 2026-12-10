# ruff: noqa: F811, F401  (fixtures are imported from test_receivables_w2)
"""WAVE 2 (B18): park / hold a sale (تعليق البيع).

Pinned here: parking books nothing at all (no invoice, no money, no stock), the
cart comes back exactly as it was parked, the lifecycle only moves forward
(parked -> resumed / cancelled, never twice), a cart without lines or without
quantities is refused, a resumed cart can be linked to the invoice it became, and
the permission tier keeps viewers out of the mutations.
"""

import datetime as dt
import uuid
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.models import AuditLog, Branch, Invoice, ParkedSale, Payment
from pharmaos_api.services import inventory_service
from tests.test_pos_api import _login, _seed_role_user
from tests.test_receivables_w2 import (  # noqa: F401  (fixtures + helpers)
    Env,
    _env,
    _post,
    _sale,
    actor,
    branch,
)


def _cart(env: Env, quantity: str = "2") -> dict[str, object]:
    return {
        "lines": [
            {
                "medication_id": env.ids["med_id"],
                "packaging_id": env.ids["strip_id"],
                "quantity": quantity,
            }
        ],
        "customer_id": None,
        "redeem_points": 0,
    }


async def _park(
    client: httpx.AsyncClient, env: Env, branch: Branch, cart: dict, **extra: object
) -> httpx.Response:
    body: dict[str, object] = {
        "branch_id": str(branch.id),
        "cart": cart,
        "label": "انتظار العميل",
        "expected_total": "60.00",
    }
    body.update(extra)
    return await client.post("/api/v1/pos/parked", headers={"X-CSRF-Token": env.csrf}, json=body)


async def test_parking_books_nothing_and_lists_the_cart(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    env = await _env(client, db_session, branch)
    branch_id = branch.id
    stock_before = (
        await inventory_service.get_sellable_stock_map(
            db_session, branch_id=branch_id, medication_ids=[uuid.UUID(env.ids["med_id"])]
        )
    )[env.ids["med_id"]]

    r = await _park(client, env, branch, _cart(env))
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["status"] == "parked"
    assert data["line_count"] == 1
    assert data["expected_total"] == "60.00"
    assert data["label"] == "انتظار العميل"
    assert data["cart"]["lines"][0]["quantity"] == "2"

    # Nothing was sold: no invoice, no payment, no stock movement.
    assert (
        await db_session.execute(select(Invoice.id).where(Invoice.branch_id == branch_id))
    ).first() is None
    assert (
        await db_session.execute(select(Payment.id).where(Payment.branch_id == branch_id))
    ).first() is None
    stock_after = (
        await inventory_service.get_sellable_stock_map(
            db_session, branch_id=branch_id, medication_ids=[uuid.UUID(env.ids["med_id"])]
        )
    )[env.ids["med_id"]]
    assert stock_after == stock_before

    listed = await client.get("/api/v1/pos/parked", params={"branch_id": str(branch_id)})
    assert listed.status_code == 200, listed.text
    rows = listed.json()["data"]
    assert [row["id"] for row in rows] == [data["id"]]
    assert rows[0]["cart"] == data["cart"]

    single = await client.get(
        f"/api/v1/pos/parked/{data['id']}", params={"branch_id": str(branch_id)}
    )
    assert single.status_code == 200
    assert single.json()["data"]["id"] == data["id"]

    actions = (
        (await db_session.execute(select(AuditLog.action).where(AuditLog.branch_id == branch_id)))
        .scalars()
        .all()
    )
    assert "parked_sale.parked" in actions


async def test_resume_returns_the_cart_once(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    env = await _env(client, db_session, branch)
    branch_id = branch.id
    parked = (await _park(client, env, branch, _cart(env))).json()["data"]

    resumed = await client.post(
        f"/api/v1/pos/parked/{parked['id']}/resume",
        params={"branch_id": str(branch_id)},
        headers={"X-CSRF-Token": env.csrf},
        json={},
    )
    assert resumed.status_code == 200, resumed.text
    data = resumed.json()["data"]
    assert data["status"] == "resumed"
    assert data["resumed_at"] is not None
    assert data["cart"] == parked["cart"]

    # A parked cart is taken back once; the row is history afterwards.
    again = await client.post(
        f"/api/v1/pos/parked/{parked['id']}/resume",
        params={"branch_id": str(branch_id)},
        headers={"X-CSRF-Token": env.csrf},
        json={},
    )
    assert again.status_code == 409, again.text
    assert again.json()["error"]["code"] == "E-PRK-001"

    cancelled = await client.post(
        f"/api/v1/pos/parked/{parked['id']}/cancel",
        params={"branch_id": str(branch_id)},
        headers={"X-CSRF-Token": env.csrf},
        json={"reason": "لا يهم"},
    )
    assert cancelled.status_code == 409
    assert cancelled.json()["error"]["code"] == "E-PRK-001"


async def test_resume_can_link_the_invoice_the_cart_became(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    env = await _env(client, db_session, branch)
    branch_id = branch.id
    parked = (await _park(client, env, branch, _cart(env))).json()["data"]

    # The POS re-submits the SAME cart through the ordinary sale endpoint.
    sale = (await _post(client, env, _sale(branch, env, [{"method": "cash"}]))).json()["data"]
    resumed = await client.post(
        f"/api/v1/pos/parked/{parked['id']}/resume",
        params={"branch_id": str(branch_id)},
        headers={"X-CSRF-Token": env.csrf},
        json={"invoice_id": sale["invoice_id"]},
    )
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["data"]["resumed_invoice_id"] == sale["invoice_id"]

    unknown = await client.post(
        f"/api/v1/pos/parked/{parked['id']}/resume",
        params={"branch_id": str(branch_id)},
        headers={"X-CSRF-Token": env.csrf},
        json={"invoice_id": str(uuid.uuid4())},
    )
    assert unknown.status_code == 409  # already resumed: the lifecycle is closed


async def test_cancel_abandons_the_cart(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    env = await _env(client, db_session, branch)
    branch_id = branch.id
    parked = (await _park(client, env, branch, _cart(env))).json()["data"]

    cancelled = await client.post(
        f"/api/v1/pos/parked/{parked['id']}/cancel",
        params={"branch_id": str(branch_id)},
        headers={"X-CSRF-Token": env.csrf},
        json={"reason": "العميل غادر"},
    )
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["data"]["status"] == "cancelled"
    assert cancelled.json()["data"]["cancelled_at"] is not None

    open_rows = (
        await client.get("/api/v1/pos/parked", params={"branch_id": str(branch_id)})
    ).json()["data"]
    assert open_rows == []  # the default list is the OPEN carts
    all_rows = (
        await client.get(
            "/api/v1/pos/parked", params={"branch_id": str(branch_id), "status": "all"}
        )
    ).json()["data"]
    assert [row["status"] for row in all_rows] == ["cancelled"]

    actions = (
        (await db_session.execute(select(AuditLog.action).where(AuditLog.branch_id == branch_id)))
        .scalars()
        .all()
    )
    assert "parked_sale.cancelled" in actions


@pytest.mark.parametrize(
    "cart",
    [
        {},
        {"lines": []},
        {"lines": [{"medication_id": "x", "quantity": "0"}]},
        {"lines": [{"medication_id": "x"}]},
        {"lines": [{"medication_id": "x", "quantity": "كثير"}]},
    ],
)
async def test_a_cart_without_usable_lines_is_refused(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch, cart: dict
) -> None:
    env = await _env(client, db_session, branch)
    r = await _park(client, env, branch, cart)
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "E-PRK-002"
    assert (
        await db_session.execute(select(ParkedSale.id).where(ParkedSale.branch_id == branch.id))
    ).first() is None


async def test_park_permission_tier(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    """sales.create parks; sales.view lists. A viewer can look but not hold a cart."""
    viewer = await _seed_role_user(db_session, "viewer")
    csrf = await _login(client, viewer)
    denied = await client.post(
        "/api/v1/pos/parked",
        headers={"X-CSRF-Token": csrf},
        json={"branch_id": str(branch.id), "cart": {"lines": [{"quantity": "1"}]}},
    )
    assert denied.status_code == 403, denied.text
    assert denied.json()["error"]["code"] == "E-AUTH-002"

    listed = await client.get("/api/v1/pos/parked", params={"branch_id": str(branch.id)})
    assert listed.status_code == 200

    # A cashier holds sales.create: parking is part of running the counter.
    cashier = await _seed_role_user(db_session, "cashier")
    cashier_csrf = await _login(client, cashier)
    allowed = await client.post(
        "/api/v1/pos/parked",
        headers={"X-CSRF-Token": cashier_csrf},
        json={
            "branch_id": str(branch.id),
            "cart": {"lines": [{"medication_id": str(uuid.uuid4()), "quantity": "1"}]},
        },
    )
    assert allowed.status_code == 200, allowed.text
