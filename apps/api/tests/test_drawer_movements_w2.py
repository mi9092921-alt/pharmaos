# ruff: noqa: F811, F401  (fixtures are imported from test_receivables_w2)
"""WAVE 2 (B-16): cash paid in to / out of the drawer outside a sale.

Pinned: movements enter expected cash (and survive into the frozen close), a
pay-out can never exceed what the drawer holds, reasons are validated against
the direction ("other" needs a note), only the drawer's own cashier or a
manager may post to it, a closed drawer refuses, the ledger is append-only at
the database level, and the Z-report shows the day's totals.

The last test is the drawer choke point itself: a pay-out racing a cash refund
(and a cash expense racing either) is serialised on the cash_sessions row, so
two outflows can never both decide they fit and drive expected_cash negative.
"""

import asyncio
import datetime as dt
import uuid
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.models import Branch
from pharmaos_api.services import cashier_service, expense_service
from pharmaos_api.timeutil import pharmacy_today
from tests.test_exchange_w2 import _item_id
from tests.test_pos_api import _login, _seed_role_user
from tests.test_receivables_w2 import Env, _env, _post, _sale, actor, branch


async def _move(
    client: httpx.AsyncClient,
    env: Env,
    direction: str,
    amount: str,
    reason: str,
    note: str | None = None,
    session_id: uuid.UUID | None = None,
) -> httpx.Response:
    return await client.post(
        f"/api/v1/cashier/sessions/{session_id or env.drawer.id}/movements",
        headers={"X-CSRF-Token": env.csrf},
        json={"direction": direction, "amount": amount, "reason_code": reason, "note": note},
    )


def _code(r: httpx.Response) -> str:
    return str(r.json()["error"]["code"])


async def test_pay_in_and_out_change_expected_cash_and_are_audited(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    env = await _env(client, db_session, branch)  # float 100.00
    r_in = await _move(client, env, "in", "50.00", "float_topup")
    assert r_in.status_code == 200, r_in.text
    s = r_in.json()["data"]["summary"]
    assert s["expected_cash"] == "150.00" and s["cash_in_total"] == "50.00"
    assert s["cash_in_count"] == 1 and s["cash_out_total"] == "0.00"

    r_out = await _move(client, env, "out", "120.00", "safe_drop")
    assert r_out.status_code == 200, r_out.text
    s = r_out.json()["data"]["summary"]
    assert s["expected_cash"] == "30.00" and s["cash_out_total"] == "120.00"
    assert r_out.json()["data"]["movement"]["amount"] == "120.00"  # shown unsigned

    audited = (
        await db_session.execute(
            text(
                "SELECT count(*) FROM audit_logs WHERE action = 'cash_session.movement' "
                "AND entity_id = :i"
            ),
            {"i": env.drawer.id},
        )
    ).scalar_one()
    assert audited == 2
    listing = await client.get(f"/api/v1/cashier/sessions/{env.drawer.id}/movements")
    assert [m["direction"] for m in listing.json()["data"]["items"]] == ["in", "out"]


async def test_movements_combine_with_sales_and_survive_into_the_frozen_close(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    env = await _env(client, db_session, branch)
    sale = await _post(client, env, _sale(branch, env, [{"method": "cash"}]))
    assert sale.status_code == 200, sale.text  # +60.00 cash
    assert (await _move(client, env, "out", "30.00", "change_purchase")).status_code == 200
    summary = await cashier_service.session_summary(db_session, env.drawer)
    assert summary["expected_cash"] == "130.00"  # 100 + 60 - 30

    closed = await cashier_service.close_session(
        db_session, actor=env.seller, cash_session=env.drawer, counted_cash=Decimal("130.00")
    )
    assert closed.expected_cash == Decimal("130.00") and closed.discrepancy == Decimal("0.00")


async def test_payout_cannot_exceed_the_drawer(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    env = await _env(client, db_session, branch)
    over = await _move(client, env, "out", "100.01", "safe_drop")
    assert over.status_code == 409 and _code(over) == "E-CSH-003"
    assert (await _move(client, env, "out", "100.00", "safe_drop")).status_code == 200  # all of it
    again = await _move(client, env, "out", "0.01", "safe_drop")
    assert again.status_code == 409 and _code(again) == "E-CSH-003"
    n = (
        await db_session.execute(
            text("SELECT count(*) FROM cash_movements WHERE cash_session_id = :s"),
            {"s": env.drawer.id},
        )
    ).scalar_one()
    assert n == 1  # refused movements book nothing


async def test_reason_must_fit_the_direction_and_other_needs_a_note(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    env = await _env(client, db_session, branch)
    for direction, reason in (("in", "safe_drop"), ("out", "float_topup"), ("in", "bogus")):
        r = await _move(client, env, direction, "5.00", reason)
        assert r.status_code == 422 and _code(r) == "E-CSH-004", (direction, reason)
    no_note = await _move(client, env, "in", "5.00", "other_in")
    assert no_note.status_code == 422 and _code(no_note) == "E-CSH-004"
    blank = await _move(client, env, "in", "5.00", "other_in", note="   ")
    assert blank.status_code == 422
    ok = await _move(client, env, "in", "5.00", "other_in", note="تبرع")
    assert ok.status_code == 200, ok.text
    for bad in ("0", "-3", "1000000.01"):
        r = await _move(client, env, "in", bad, "float_topup")
        assert r.status_code == 422, bad


async def test_a_closed_drawer_refuses_movements(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    env = await _env(client, db_session, branch)
    await cashier_service.close_session(
        db_session, actor=env.seller, cash_session=env.drawer, counted_cash=Decimal("100.00")
    )
    r = await _move(client, env, "in", "10.00", "float_topup")
    assert r.status_code == 409 and _code(r) == "E-CSH-002"


async def test_only_the_drawer_owner_or_a_manager_may_post(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    env = await _env(client, db_session, branch)  # drawer owned by the super_admin seller
    other_cashier = await _seed_role_user(db_session, "cashier")
    env.csrf = await _login(client, other_cashier)
    denied = await _move(client, env, "in", "10.00", "float_topup")
    assert denied.status_code == 403
    assert (
        await client.get(f"/api/v1/cashier/sessions/{env.drawer.id}/movements")
    ).status_code == 403

    viewer = await _seed_role_user(db_session, "viewer")
    env.csrf = await _login(client, viewer)
    assert (await _move(client, env, "in", "10.00", "float_topup")).status_code == 403

    manager = await _seed_role_user(db_session, "branch_manager")
    env.csrf = await _login(client, manager)
    ok = await _move(client, env, "in", "10.00", "float_topup")
    assert ok.status_code == 200, ok.text


async def test_the_ledger_is_append_only_in_the_database(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    env = await _env(client, db_session, branch)
    assert (await _move(client, env, "in", "10.00", "float_topup")).status_code == 200
    with pytest.raises(DBAPIError):
        await db_session.execute(text("UPDATE cash_movements SET amount = 99"))
    await db_session.rollback()
    with pytest.raises(DBAPIError):
        await db_session.execute(text("DELETE FROM cash_movements"))
    await db_session.rollback()


async def test_z_report_shows_the_days_drawer_movements(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    env = await _env(client, db_session, branch)
    await _move(client, env, "in", "40.00", "owner_deposit")
    await _move(client, env, "in", "10.00", "float_topup")
    await _move(client, env, "out", "25.00", "safe_drop")
    report = await cashier_service.day_report(db_session, branch_id=branch.id, day=pharmacy_today())
    assert report["drawer_cash_in"] == {"count": 2, "total": "50.00"}
    assert report["drawer_cash_out"] == {"count": 1, "total": "25.00"}


async def test_payout_racing_a_cash_refund_cannot_overdraw_the_drawer(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    """A pay-out and a cash refund fired together: exactly one fits the drawer.

    Regression (adversarial pass on c36c71e9): the refund booked its negative
    payment row without ever touching the cash_sessions row, so a pay-out that
    had already read the drawer still saw the full balance. Both answered 200 and
    the drawer read -30.00. Both paths now take the same drawer lock and re-read
    the balance under it, so the loser is refused with E-CSH-003 and books
    nothing.
    """
    env = await _env(client, db_session, branch)
    sale = await _post(client, env, _sale(branch, env, [{"method": "cash"}]))
    assert sale.status_code == 200, sale.text  # +60.00 cash into a 100.00 float
    invoice_id = sale.json()["data"]["invoice_id"]
    item_id = await _item_id(db_session, invoice_id)
    before = Decimal(
        (
            await client.get(
                "/api/v1/cashier/sessions/current", params={"branch_id": str(branch.id)}
            )
        ).json()["data"]["summary"]["expected_cash"]
    )
    assert before == Decimal("160.00"), before

    async def pay_out() -> httpx.Response:
        return await _move(client, env, "out", str(before), "safe_drop")

    async def refund() -> httpx.Response:
        return await client.post(
            "/api/v1/returns",
            headers={"X-CSRF-Token": env.csrf},
            json={
                "original_invoice_id": invoice_id,
                "lines": [{"invoice_item_id": str(item_id), "quantity": "1"}],
                "reason": "drawer race",
                "refund_method": "cash",
            },
        )

    payout, refunded = await asyncio.gather(pay_out(), refund())
    after = Decimal(
        (
            await client.get(
                "/api/v1/cashier/sessions/current", params={"branch_id": str(branch.id)}
            )
        ).json()["data"]["summary"]["expected_cash"]
    )
    assert after >= 0, (
        f"drawer went negative: {after} "
        f"(payout={payout.status_code} refund={refunded.status_code})"
    )
    assert sorted([payout.status_code, refunded.status_code]) == [200, 409], (
        payout.text,
        refunded.text,
    )
    loser = payout if payout.status_code == 409 else refunded
    assert _code(loser) == "E-CSH-003"

    movement_sum, movement_count = (
        await db_session.execute(
            text(
                "SELECT COALESCE(SUM(amount), 0), COUNT(*) FROM cash_movements "
                "WHERE cash_session_id = :s AND NOT is_deleted"
            ),
            {"s": env.drawer.id},
        )
    ).one()
    return_count = (
        await db_session.execute(
            text("SELECT COUNT(*) FROM returns WHERE original_invoice_id = :i AND NOT is_deleted"),
            {"i": uuid.UUID(invoice_id)},
        )
    ).scalar_one()
    # The refused side booked nothing: exactly one outflow exists, and the
    # drawer equals float + the sale - whatever actually left.
    assert int(movement_count) + int(return_count) == 1, (movement_count, return_count)
    assert after == Decimal("160.00") + Decimal(movement_sum) - Decimal("30.00") * int(
        return_count
    ), (after, movement_sum, return_count)


async def test_cash_expense_racing_a_payout_cannot_overdraw_the_drawer(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    """The same choke point covers a cash expense: one fits, the other is refused.

    A cash expense is the third path that moves cash out of the drawer; it linked
    the session and reduced expected cash but never took the drawer lock, so it
    had the same race as a refund.
    """
    env = await _env(client, db_session, branch)
    category = await expense_service.create_category(
        db_session, actor=env.seller, name_ar="مصروف سباق الدرج"
    )
    before = Decimal(
        (
            await client.get(
                "/api/v1/cashier/sessions/current", params={"branch_id": str(branch.id)}
            )
        ).json()["data"]["summary"]["expected_cash"]
    )
    assert before == Decimal("100.00"), before  # float only

    async def pay_out() -> httpx.Response:
        return await _move(client, env, "out", str(before), "safe_drop")

    async def expense() -> httpx.Response:
        return await client.post(
            "/api/v1/finance/expenses",
            headers={"X-CSRF-Token": env.csrf},
            json={
                "branch_id": str(branch.id),
                "expense_category_id": str(category.id),
                "amount": "100.00",
                "expense_date": pharmacy_today().isoformat(),
                "description": "drawer race",
                "payment_method": "cash",
            },
        )

    payout, spent = await asyncio.gather(pay_out(), expense())
    after = Decimal(
        (
            await client.get(
                "/api/v1/cashier/sessions/current", params={"branch_id": str(branch.id)}
            )
        ).json()["data"]["summary"]["expected_cash"]
    )
    assert after >= 0, f"drawer went negative: {after} ({payout.status_code} {spent.status_code})"
    assert sorted([payout.status_code, spent.status_code]) == [200, 409], (
        payout.text,
        spent.text,
    )
    loser = payout if payout.status_code == 409 else spent
    assert _code(loser) == "E-CSH-003"
    assert after == Decimal("0.00"), after
