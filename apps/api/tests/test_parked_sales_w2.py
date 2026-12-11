# ruff: noqa: F811, F401  (fixtures are imported from test_receivables_w2)
"""WAVE 2 (B18): park / hold a sale (تعليق البيع).

Pinned here: parking books nothing at all (no invoice, no money, no stock), the
cart comes back exactly as it was parked, the lifecycle only moves forward
(parked -> resumed / cancelled, never twice), a cart without lines or without
quantities is refused, a resumed cart can be linked to the invoice it became, and
the permission tier keeps viewers out of the mutations.

The tail of the file is the CLAIM: resuming takes the cart for one till (an
atomic UPDATE ... WHERE status='parked'), the same till may take it back again
while it has not become an invoice, another till is refused with E-PRK-001, and
a claim nobody finished goes back to the queue through /requeue so it is never
stranded. Cancelling is the same conditional UPDATE.
"""

import asyncio
import datetime as dt
import uuid
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import select, text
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

    # The claim is idempotent for the SAME till while the cart has not become an
    # invoice: a reloaded tab or a lost response must hand the cart back, not
    # strand it. The row is untouched (same resumed_at, same claimant).
    again = await client.post(
        f"/api/v1/pos/parked/{parked['id']}/resume",
        params={"branch_id": str(branch_id)},
        headers={"X-CSRF-Token": env.csrf},
        json={},
    )
    assert again.status_code == 200, again.text
    assert again.json()["data"]["resumed_at"] == data["resumed_at"]
    assert again.json()["data"]["resumed_by"] == data["resumed_by"]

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


def _second_client() -> httpx.AsyncClient:
    """A second terminal: its own cookie jar, so two actors can act at once."""
    from pharmaos_api.main import create_app

    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(license_scheduler=False)),
        base_url="http://testserver",
    )


def _resume_body(invoice_id: str | None = None) -> dict[str, object]:
    return {"invoice_id": invoice_id} if invoice_id else {}


async def _resume(
    client: httpx.AsyncClient,
    csrf: str,
    branch_id: uuid.UUID,
    parked_id: str,
    invoice_id: str | None = None,
) -> httpx.Response:
    return await client.post(
        f"/api/v1/pos/parked/{parked_id}/resume",
        params={"branch_id": str(branch_id)},
        headers={"X-CSRF-Token": csrf},
        json=_resume_body(invoice_id),
    )


async def _requeue(
    client: httpx.AsyncClient,
    csrf: str,
    branch_id: uuid.UUID,
    parked_id: str,
    reason: str | None = "لم يكمل العميل",
) -> httpx.Response:
    return await client.post(
        f"/api/v1/pos/parked/{parked_id}/requeue",
        params={"branch_id": str(branch_id)},
        headers={"X-CSRF-Token": csrf},
        json={"reason": reason},
    )


async def test_two_tills_resuming_at_once_claim_the_cart_once(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    """Two tills pulling the same cart: one claims it, the other gets 409.

    Regression (adversarial pass on c36c71e9): both requests read status
    "parked" before either wrote, so both answered 200 with the same resumed_at
    and both tills rang the same held cart. The claim is now an atomic
    UPDATE ... WHERE status='parked' and the loser sees rowcount 0.
    """
    env = await _env(client, db_session, branch)
    parked = (await _park(client, env, branch, _cart(env))).json()["data"]
    other_username = await _seed_role_user(db_session, "cashier")

    async with _second_client() as other:
        other_csrf = await _login(other, other_username)
        mine, theirs = await asyncio.gather(
            _resume(client, env.csrf, branch.id, parked["id"]),
            _resume(other, other_csrf, branch.id, parked["id"]),
        )
    assert sorted([mine.status_code, theirs.status_code]) == [200, 409], (
        mine.text,
        theirs.text,
    )
    loser = mine if mine.status_code == 409 else theirs
    assert loser.json()["error"]["code"] == "E-PRK-001"
    claimant = (
        await db_session.execute(
            text("SELECT resumed_by FROM parked_sales WHERE id = :p"),
            {"p": uuid.UUID(parked["id"])},
        )
    ).scalar_one()
    assert claimant is not None, "the claim recorded no claimant"


async def test_the_same_cashier_re_resuming_their_own_cart_gets_it_back(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    """Same actor, unfinished cart, no invoice: 200 and the row is left alone."""
    env = await _env(client, db_session, branch)
    parked = (await _park(client, env, branch, _cart(env))).json()["data"]

    first = await _resume(client, env.csrf, branch.id, parked["id"])
    assert first.status_code == 200, first.text
    claimed = first.json()["data"]
    assert claimed["resumed_by"] == str(env.seller.id)

    again = await _resume(client, env.csrf, branch.id, parked["id"])
    assert again.status_code == 200, again.text
    assert again.json()["data"]["resumed_at"] == claimed["resumed_at"]
    assert again.json()["data"]["resumed_by"] == claimed["resumed_by"]
    assert again.json()["data"]["cart"] == parked["cart"]

    resumes = (
        await db_session.execute(
            text(
                "SELECT count(*) FROM audit_logs WHERE action = 'parked_sale.resumed' "
                "AND entity_id = :p"
            ),
            {"p": uuid.UUID(parked["id"])},
        )
    ).scalar_one()
    assert resumes == 1, "the idempotent re-resume must not audit a second claim"


async def test_another_till_cannot_take_a_cart_someone_else_claimed(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    """A cart claimed by one till is not available to another: 409 E-PRK-001."""
    env = await _env(client, db_session, branch)
    parked = (await _park(client, env, branch, _cart(env))).json()["data"]
    assert (await _resume(client, env.csrf, branch.id, parked["id"])).status_code == 200

    async with _second_client() as other:
        other_csrf = await _login(other, await _seed_role_user(db_session, "cashier"))
        stolen = await _resume(other, other_csrf, branch.id, parked["id"])
    assert stolen.status_code == 409, stolen.text
    assert stolen.json()["error"]["code"] == "E-PRK-001"


async def test_a_requeued_cart_can_be_resumed_by_another_till(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    """The till that claimed it releases it; another till can then take it."""
    env = await _env(client, db_session, branch)
    parked = (await _park(client, env, branch, _cart(env))).json()["data"]
    assert (await _resume(client, env.csrf, branch.id, parked["id"])).status_code == 200

    released = await _requeue(client, env.csrf, branch.id, parked["id"])
    assert released.status_code == 200, released.text
    data = released.json()["data"]
    assert data["status"] == "parked"
    assert data["resumed_at"] is None and data["resumed_by"] is None

    async with _second_client() as other:
        other_csrf = await _login(other, await _seed_role_user(db_session, "cashier"))
        taken = await _resume(other, other_csrf, branch.id, parked["id"])
    assert taken.status_code == 200, taken.text
    assert taken.json()["data"]["status"] == "resumed"
    assert taken.json()["data"]["resumed_by"] != str(env.seller.id)

    actions = (
        (
            await db_session.execute(
                select(AuditLog.action).where(AuditLog.entity_id == uuid.UUID(parked["id"]))
            )
        )
        .scalars()
        .all()
    )
    assert "parked_sale.requeued" in actions


async def test_a_manager_can_requeue_a_cart_another_till_claimed(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    """The manager tier may release someone else's claim; a plain cashier may not."""
    env = await _env(client, db_session, branch)  # env.seller is super_admin
    parked = (await _park(client, env, branch, _cart(env))).json()["data"]

    async with _second_client() as till:
        till_csrf = await _login(till, await _seed_role_user(db_session, "cashier"))
        assert (await _resume(till, till_csrf, branch.id, parked["id"])).status_code == 200
        # A different plain cashier is neither the claimant nor a manager.
        async with _second_client() as stranger:
            stranger_csrf = await _login(stranger, await _seed_role_user(db_session, "cashier"))
            denied = await _requeue(stranger, stranger_csrf, branch.id, parked["id"])
        assert denied.status_code == 403, denied.text
        assert denied.json()["error"]["code"] == "E-AUTH-002"

    by_manager = await _requeue(client, env.csrf, branch.id, parked["id"])
    assert by_manager.status_code == 200, by_manager.text
    assert by_manager.json()["data"]["status"] == "parked"


async def test_requeue_refuses_a_cart_that_became_an_invoice(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    """A cart that was rung up is history: it cannot go back to the queue."""
    env = await _env(client, db_session, branch)
    parked = (await _park(client, env, branch, _cart(env))).json()["data"]
    sale = (await _post(client, env, _sale(branch, env, [{"method": "cash"}]))).json()["data"]
    linked = await _resume(client, env.csrf, branch.id, parked["id"], sale["invoice_id"])
    assert linked.status_code == 200, linked.text

    refused = await _requeue(client, env.csrf, branch.id, parked["id"])
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["code"] == "E-PRK-001"

    # A cart that is still parked has nothing to release either.
    other = (await _park(client, env, branch, _cart(env))).json()["data"]
    assert (await _requeue(client, env.csrf, branch.id, other["id"])).status_code == 409


async def test_sale_completion_links_the_invoice_on_the_claimed_row(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    """Resume claims; the POS then re-sends resume with the invoice to link it."""
    env = await _env(client, db_session, branch)
    parked = (await _park(client, env, branch, _cart(env))).json()["data"]
    assert (await _resume(client, env.csrf, branch.id, parked["id"])).status_code == 200

    sale = (await _post(client, env, _sale(branch, env, [{"method": "cash"}]))).json()["data"]
    done = await _resume(client, env.csrf, branch.id, parked["id"], sale["invoice_id"])
    assert done.status_code == 200, done.text
    assert done.json()["data"]["resumed_invoice_id"] == sale["invoice_id"]
    assert done.json()["data"]["resumed_by"] == str(env.seller.id)

    # Once linked, the cart is closed to everyone, including the claimant.
    assert (await _resume(client, env.csrf, branch.id, parked["id"])).status_code == 409


async def test_a_parked_cart_cancels_exactly_once_under_a_double_tap(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    """Cancel is the same conditional UPDATE: one cancellation, one refusal."""
    env = await _env(client, db_session, branch)
    parked = (await _park(client, env, branch, _cart(env))).json()["data"]

    async def cancel() -> httpx.Response:
        return await client.post(
            f"/api/v1/pos/parked/{parked['id']}/cancel",
            params={"branch_id": str(branch.id)},
            headers={"X-CSRF-Token": env.csrf},
            json={"reason": "double tap"},
        )

    first, second = await asyncio.gather(cancel(), cancel())
    assert sorted([first.status_code, second.status_code]) == [200, 409], (
        first.text,
        second.text,
    )
    loser = first if first.status_code == 409 else second
    assert loser.json()["error"]["code"] == "E-PRK-001"
    cancelled = (
        await db_session.execute(
            text("SELECT count(*) FROM parked_sales WHERE id = :p AND status = 'cancelled'"),
            {"p": uuid.UUID(parked["id"])},
        )
    ).scalar_one()
    assert cancelled == 1
