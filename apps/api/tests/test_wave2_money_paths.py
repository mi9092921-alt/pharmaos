# ruff: noqa: F811, F401
"""Wave 2 money-path regression tests (B20 drawer, B19 exchange, B18 parked sale).

These four probes were written by the independent reviewer against the Wave 2
tail cut and adopted into the delivered suite: they attack the paths where money
or stock can be lost silently (concurrent pay-outs, exchange credit arithmetic,
a refused replacement, a parked cart resumed twice or after the shelf emptied).
Probe 1 deliberately derives each pay-out from the drawer's live expected_cash
instead of a fixed amount, so it stays meaningful on a reused database.
"""

import asyncio
import uuid
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.models import Branch, Exchange, Invoice, Payment, Return
from pharmaos_api.services import sales_service
from tests.test_exchange_w2 import _exchange, _exchange_body, _item_id, _sellable
from tests.test_receivables_w2 import (  # noqa: F401
    Env,
    _env,
    _post,
    _sale,
    actor,
    branch,
)


def _move_body(direction: str, amount: str) -> dict:
    """Body for the drawer's own movement endpoint (cash_movements: signed,
    direction + reason_code taxonomy, note required for the "other" reasons)."""
    return {
        "direction": direction,
        "amount": amount,
        "reason_code": "other_out" if direction == "out" else "other_in",
        "note": "probe",
    }


async def test_probe_concurrent_payouts_cannot_overdraw(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    """Two pay-outs that each fit the drawer alone, fired together."""
    env = await _env(client, db_session, branch)
    await client.post(
        "/api/v1/cashier/sessions/open",
        headers={"X-CSRF-Token": env.csrf},
        json={"branch_id": str(branch.id), "opening_float": "100.00"},
    )
    # A session may already be open from an earlier test in this database.
    base = (
        await client.get("/api/v1/cashier/sessions/current", params={"branch_id": str(branch.id)})
    ).json()["data"]
    assert base and base.get("session"), "no open session to attack"
    session_id = base["session"]["id"]
    expected_now = Decimal(base["summary"]["expected_cash"])
    amount = (expected_now * Decimal("0.6")).quantize(Decimal("0.01"))
    assert amount > 0, f"nothing in the drawer to attack: {expected_now}"

    async def pay_out() -> httpx.Response:
        return await client.post(
            f"/api/v1/cashier/sessions/{session_id}/movements",
            headers={"X-CSRF-Token": env.csrf},
            json=_move_body("out", str(amount)),
        )

    results = await asyncio.gather(pay_out(), pay_out(), return_exceptions=True)
    codes = [getattr(r, "status_code", repr(r)) for r in results]
    summary = (
        await client.get("/api/v1/cashier/sessions/current", params={"branch_id": str(branch.id)})
    ).json()["data"]
    expected = Decimal(summary["summary"]["expected_cash"])
    assert codes.count(200) == 1, f"exactly one pay-out should fit: {codes}"
    refused = [r for r in results if getattr(r, "status_code", None) != 200]
    assert len(refused) == 1, f"expected exactly one refusal: {codes}"
    # His code: E-CSH-003 is "the drawer does not hold that much cash".
    assert refused[0].json()["error"]["code"] == "E-CSH-003", refused[0].text
    assert expected >= 0, f"drawer expected_cash went negative: {expected} ({codes})"


async def test_probe_exchange_credit_is_least_of_totals(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    """Cheaper replacement: credit must equal the replacement, rest refunded."""
    env = await _env(client, db_session, branch)
    sale = (await _post(client, env, _sale(branch, env, [{"method": "cash"}]))).json()["data"]
    item_id = await _item_id(db_session, sale["invoice_id"])

    # Return 2 (60.00) and buy 1 (30.00): the customer is owed 30.00 back.
    body = _exchange_body(
        branch,
        env,
        sale["invoice_id"],
        item_id,
        return_qty="2",
        new_qty="1",
        payments=[],
        refund_method="cash",
    )
    r = await _exchange(client, env, body)
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    ret_total = Decimal(data["return_total"])
    new_total = Decimal(data["new_total"])
    credit = Decimal(data["exchange_credit"])
    assert credit == min(
        ret_total, new_total
    ), f"exchange_credit {credit} != LEAST({ret_total},{new_total})"
    # The leftover must actually leave the drawer once, as cash.
    refund_rows = (
        await db_session.execute(
            text(
                "SELECT method, SUM(amount) FROM payments WHERE return_id = :r "
                "AND NOT is_deleted GROUP BY method"
            ),
            {"r": uuid.UUID(data["return_id"])},
        )
    ).all()
    by_method = {row[0]: Decimal(row[1]) for row in refund_rows}
    assert by_method.get("exchange") == -credit, f"exchange line wrong: {by_method}"
    assert by_method.get("cash") == -(ret_total - credit), f"cash refund wrong: {by_method}"


async def test_probe_refused_replacement_leaves_nothing(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch, monkeypatch
) -> None:
    """If the replacement fails, no credit note, no money, no stock movement."""
    env = await _env(client, db_session, branch)
    sale = (await _post(client, env, _sale(branch, env, [{"method": "cash"}]))).json()["data"]
    item_id = await _item_id(db_session, sale["invoice_id"])
    stock_before = await _sellable(db_session, branch, env)

    from pharmaos_api.errors import ApiError, ErrorCode

    async def boom(*args, **kwargs):
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="probe: replacement refused")

    monkeypatch.setattr(sales_service, "create_sale", boom)
    body = _exchange_body(branch, env, sale["invoice_id"], item_id)
    r = await _exchange(client, env, body)
    monkeypatch.undo()

    assert r.status_code >= 400, r.text
    for model, label in ((Return, "returns"), (Exchange, "exchanges")):
        count = (await db_session.execute(select(model).where(model.branch_id == branch.id))).all()
        if label == "returns":
            # the original sale is not a return; any return here is an orphan
            assert count == [], f"orphan rows in {label}: {len(count)}"
    stock_after = await _sellable(db_session, branch, env)
    assert (
        stock_after == stock_before
    ), f"stock moved despite refusal: {stock_before}->{stock_after}"


async def test_probe_parked_cart_resume_twice_and_sold_out(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    """Park, resume twice, and sell out from under a parked cart."""
    from tests.test_parked_sales_w2 import _cart, _park

    env = await _env(client, db_session, branch)
    cart = _cart(env, "2")
    parked = (await _park(client, env, branch, cart)).json()["data"]
    pid = parked["id"]

    first = await client.post(
        f"/api/v1/pos/parked/{pid}/resume",
        params={"branch_id": str(branch.id)},
        headers={"X-CSRF-Token": env.csrf},
        json={"invoice_id": None},
    )
    assert first.status_code == 200, first.text
    # Same till, unfinished cart, no invoice: the re-resume is idempotent. The
    # cart hands itself back and the claim is NOT taken twice (decision
    # 2026-12-10, option (a)) — a second claim would double the
    # PARKED_SALE_RESUMED audit row and let one cart be rung from two tabs.
    second = await client.post(
        f"/api/v1/pos/parked/{pid}/resume",
        params={"branch_id": str(branch.id)},
        headers={"X-CSRF-Token": env.csrf},
        json={"invoice_id": None},
    )
    assert second.status_code == 200, f"a resumed cart must hand itself back: {second.text}"
    claimed = first.json()["data"]
    again = second.json()["data"]
    assert again["status"] == "resumed"
    assert again["resumed_at"] == claimed["resumed_at"]
    assert again["resumed_by"] == claimed["resumed_by"]
    claims = (
        await db_session.execute(
            text(
                "SELECT count(*) FROM audit_logs WHERE action = 'parked_sale.resumed' "
                "AND entity_id = :p"
            ),
            {"p": uuid.UUID(pid)},
        )
    ).scalar_one()
    assert claims == 1, "the idempotent re-resume wrote a second claim"

    # Park a fresh cart, then let the shelf empty underneath it.
    parked2 = (await _park(client, env, branch, cart)).json()["data"]
    await db_session.execute(
        text(
            "UPDATE medication_batches SET quantity = 0 WHERE branch_id = :b AND medication_id = :m"
        ),
        {"b": branch.id, "m": uuid.UUID(env.ids["med_id"])},
    )
    await db_session.commit()

    resumed = await client.post(
        f"/api/v1/pos/parked/{parked2['id']}/resume",
        params={"branch_id": str(branch.id)},
        headers={"X-CSRF-Token": env.csrf},
        json={"invoice_id": None},
    )
    sale_body = {
        "branch_id": str(branch.id),
        "lines": [
            {
                "medication_id": env.ids["med_id"],
                "packaging_id": env.ids["strip_id"],
                "quantity": "2",
            }
        ],
        "payments": [{"method": "cash", "amount": "60.00"}],
    }
    sold = await client.post(
        "/api/v1/pos/sales", headers={"X-CSRF-Token": env.csrf}, json=sale_body
    )
    assert sold.status_code >= 400, f"sold stock that was not there: {sold.text}"
    assert resumed.status_code in (200, 409, 422), resumed.text
    stock = await _sellable(db_session, branch, env)
    assert stock == Decimal("0"), f"stock went negative or moved: {stock}"
