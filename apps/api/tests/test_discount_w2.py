# ruff: noqa: F811, F401  (fixtures are imported from test_receivables_w2)
"""WAVE 2 (D-05): manual sale discount + manager approval.

Pinned: a manager discounts on their own authority; a pharmacist only up to the
branch ceiling (0 = none); a cashier (or anything above one's authority) needs a
single-use approval token bound to branch + requester + exact percent that a
manager mints with their own credentials; a refused discount books nothing; the
token is opaque on every mismatch; loyalty + manual can never exceed the sale;
a return refunds pro-rata of what was actually paid; an idempotent retry returns
the original invoice without needing the (already spent) token.
"""

import datetime as dt
import uuid
from decimal import Decimal

import httpx
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.models import Branch, Invoice
from pharmaos_api.services import cashier_service, discount_service
from pharmaos_api.timeutil import pharmacy_today
from tests.test_pos_api import _login, _seed_role_user
from tests.test_receivables_w2 import (  # noqa: F401  (fixtures + helpers)
    Env,
    _customer,
    _env,
    _post,
    _sale,
    actor,
    branch,
)

PWD = "T3st@user!"


async def _set_ceiling(db: AsyncSession, branch: Branch, pct: str) -> None:
    exists = (
        await db.execute(
            text("SELECT id FROM settings WHERE branch_id = :b AND NOT is_deleted"),
            {"b": branch.id},
        )
    ).first()
    if exists is None:
        await db.execute(
            text(
                "INSERT INTO settings (branch_id, pharmacy_name, max_discount_percent) "
                "VALUES (:b, 'صيدلية تست', :p)"
            ),
            {"b": branch.id, "p": Decimal(pct)},
        )
    else:
        await db.execute(
            text("UPDATE settings SET max_discount_percent = :p WHERE branch_id = :b"),
            {"b": branch.id, "p": Decimal(pct)},
        )
    await db.commit()


async def _as(client: httpx.AsyncClient, db: AsyncSession, env: Env, role: str) -> str:
    """Log in as a fresh user of `role`; the env then carries their CSRF token."""
    username = await _seed_role_user(db, role)
    env.csrf = await _login(client, username)
    return username


async def _approve(
    client: httpx.AsyncClient,
    env: Env,
    branch: Branch,
    pct: str,
    username: str,
    password: str = PWD,
) -> httpx.Response:
    return await client.post(
        "/api/v1/pos/discount-approval",
        headers={"X-CSRF-Token": env.csrf},
        json={
            "branch_id": str(branch.id),
            "discount_percent": pct,
            "approver_username": username,
            "approver_password": password,
        },
    )


async def _invoice_count(db: AsyncSession) -> int:
    return int((await db.execute(select(func.count()).select_from(Invoice))).scalar_one())


def _code(r: httpx.Response) -> str:
    return str(r.json()["error"]["code"])


def _cash_sale(branch: Branch, env: Env, pct: str, **extra: object) -> dict:
    return _sale(branch, env, [{"method": "cash"}], discount_percent=pct, **extra)


async def test_manager_discounts_on_own_authority_and_it_is_audited(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    env = await _env(client, db_session, branch)  # logged in as super_admin
    r = await _post(client, env, _cash_sale(branch, env, "10"))
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["discount_amount"] == "6.00" and data["total"] == "54.00"
    inv = (
        await db_session.execute(select(Invoice).where(Invoice.id == uuid.UUID(data["invoice_id"])))
    ).scalar_one()
    assert inv.manual_discount_percent == Decimal("10.00")
    assert inv.discount_approved_by == inv.created_by
    meta = (
        await db_session.execute(
            text(
                "SELECT metadata FROM audit_logs WHERE action = 'invoice.discount_applied' "
                "AND entity_id = :i"
            ),
            {"i": inv.id},
        )
    ).scalar_one()
    assert meta["source"] == "manual_discount" and meta["self_authorised"] is True
    assert meta["manual_amount"] == "6.00"


def test_percentage_rounds_half_up_to_the_cent() -> None:
    assert discount_service.amount_for(Decimal("60.00"), Decimal("33.33")) == Decimal("20.00")
    assert discount_service.amount_for(Decimal("0.05"), Decimal("50.00")) == Decimal("0.03")


async def test_pharmacist_is_limited_by_the_branch_ceiling(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    env = await _env(client, db_session, branch)
    await _set_ceiling(db_session, branch, "15")
    await _as(client, db_session, env, "pharmacist")
    ok = await _post(client, env, _cash_sale(branch, env, "15"))
    assert ok.status_code == 200, ok.text
    assert ok.json()["data"]["discount_amount"] == "9.00"
    before = await _invoice_count(db_session)
    over = await _post(client, env, _cash_sale(branch, env, "20"))
    assert over.status_code == 409 and _code(over) == "E-DSC-001"
    assert await _invoice_count(db_session) == before  # refused => nothing booked


async def test_ceiling_zero_means_no_self_service_discount(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    env = await _env(client, db_session, branch)
    await _set_ceiling(db_session, branch, "0")
    await _as(client, db_session, env, "pharmacist")
    r = await _post(client, env, _cash_sale(branch, env, "1"))
    assert r.status_code == 409 and _code(r) == "E-DSC-001"


async def test_cashier_needs_a_manager_approval_that_is_single_use(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    env = await _env(client, db_session, branch)
    manager = await _seed_role_user(db_session, "branch_manager")
    await _as(client, db_session, env, "cashier")

    no_token = await _post(client, env, _cash_sale(branch, env, "10"))
    assert no_token.status_code == 409 and _code(no_token) == "E-DSC-001"

    ap = await _approve(client, env, branch, "10", manager)
    assert ap.status_code == 200, ap.text
    token = ap.json()["data"]["token"]
    assert len(token) == 64 and ap.json()["data"]["approved_by_name"]
    # Only the hash is stored, never the token itself.
    stored = (await db_session.execute(text("SELECT token_hash FROM discount_approvals"))).all()
    assert token not in {row[0] for row in stored}

    body = _cash_sale(branch, env, "10", discount_approval_token=token)
    ok = await _post(client, env, body)
    assert ok.status_code == 200, ok.text
    data = ok.json()["data"]
    assert data["total"] == "54.00"
    inv = (
        await db_session.execute(select(Invoice).where(Invoice.id == uuid.UUID(data["invoice_id"])))
    ).scalar_one()
    mgr_id = (
        await db_session.execute(text("SELECT id FROM users WHERE username = :u"), {"u": manager})
    ).scalar_one()
    assert inv.discount_approved_by == mgr_id and inv.discount_approved_by != inv.created_by

    reuse = await _post(client, env, body)
    assert reuse.status_code == 409 and _code(reuse) == "E-DSC-002"


async def test_token_is_bound_to_percent_requester_and_time(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    env = await _env(client, db_session, branch)
    manager = await _seed_role_user(db_session, "branch_manager")
    await _as(client, db_session, env, "cashier")
    token = (await _approve(client, env, branch, "10", manager)).json()["data"]["token"]
    before = await _invoice_count(db_session)

    # Different percent (even a lower one) => opaque rejection.
    wrong_pct = await _post(
        client, env, _cash_sale(branch, env, "5", discount_approval_token=token)
    )
    assert wrong_pct.status_code == 409 and _code(wrong_pct) == "E-DSC-002"

    # Another cashier cannot spend it.
    await _as(client, db_session, env, "cashier")
    other = await _post(client, env, _cash_sale(branch, env, "10", discount_approval_token=token))
    assert other.status_code == 409 and _code(other) == "E-DSC-002"

    # A garbage token is the same error.
    junk = await _post(client, env, _cash_sale(branch, env, "10", discount_approval_token="0" * 64))
    assert junk.status_code == 409 and _code(junk) == "E-DSC-002"
    assert await _invoice_count(db_session) == before

    # Expired.
    await _as(client, db_session, env, "cashier")
    fresh = (await _approve(client, env, branch, "10", manager)).json()["data"]["token"]
    await db_session.execute(
        text("UPDATE discount_approvals SET expires_at = NOW() - INTERVAL '1 minute'")
    )
    await db_session.commit()
    late = await _post(client, env, _cash_sale(branch, env, "10", discount_approval_token=fresh))
    assert late.status_code == 409 and _code(late) == "E-DSC-002"


async def test_only_a_manager_can_approve_and_credentials_are_checked(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    env = await _env(client, db_session, branch)
    pharmacist = await _seed_role_user(db_session, "pharmacist")
    manager = await _seed_role_user(db_session, "branch_manager")
    await _as(client, db_session, env, "cashier")
    baseline = (
        await db_session.execute(text("SELECT count(*) FROM discount_approvals"))
    ).scalar_one()

    not_manager = await _approve(client, env, branch, "10", pharmacist)
    assert not_manager.status_code == 403 and _code(not_manager) == "E-DSC-003"
    bad_pwd = await _approve(client, env, branch, "10", manager, password="wrong-Pass1!")
    assert bad_pwd.status_code == 401
    ghost = await _approve(client, env, branch, "10", "nobody_" + uuid.uuid4().hex[:6])
    assert ghost.status_code == 401
    assert (
        await db_session.execute(text("SELECT count(*) FROM discount_approvals"))
    ).scalar_one() == baseline


async def test_approval_endpoint_applies_the_account_lockout(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    env = await _env(client, db_session, branch)
    manager = await _seed_role_user(db_session, "branch_manager")
    await _as(client, db_session, env, "cashier")
    codes = [
        (await _approve(client, env, branch, "10", manager, password="bad-Pass1!")).status_code
        for _ in range(5)
    ]
    assert codes[:4] == [401] * 4 and codes[4] == 423
    # Even the right password is refused while locked.
    assert (await _approve(client, env, branch, "10", manager)).status_code == 423


async def test_manual_plus_loyalty_cannot_exceed_the_sale(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    env = await _env(client, db_session, branch)
    cust = await _customer(db_session, branch, limit=None)
    before = await _invoice_count(db_session)
    r = await _post(
        client,
        env,
        _cash_sale(branch, env, "100", customer_id=str(cust.id), redeem_points=10),
    )
    assert r.status_code == 422, r.text
    assert await _invoice_count(db_session) == before


async def test_a_return_refunds_pro_rata_of_the_discounted_price(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    env = await _env(client, db_session, branch)
    sale = (await _post(client, env, _cash_sale(branch, env, "10"))).json()["data"]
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
    # float 100 + 54.00 sale − 27.00 refund (half of what was actually paid).
    summary = await cashier_service.session_summary(db_session, env.drawer)
    assert summary["expected_cash"] == "127.00"
    report = await cashier_service.day_report(db_session, branch_id=branch.id, day=pharmacy_today())
    assert report["total_sales"] == "54.00"


async def test_idempotent_retry_returns_the_original_without_the_spent_token(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    env = await _env(client, db_session, branch)
    manager = await _seed_role_user(db_session, "branch_manager")
    await _as(client, db_session, env, "cashier")
    token = (await _approve(client, env, branch, "10", manager)).json()["data"]["token"]
    body = _cash_sale(
        branch,
        env,
        "10",
        discount_approval_token=token,
        idempotency_key=uuid.uuid4().hex,
    )
    first = await _post(client, env, body)
    assert first.status_code == 200, first.text
    retry = await _post(client, env, body)
    assert retry.status_code == 200, retry.text
    assert retry.json()["data"]["invoice_id"] == first.json()["data"]["invoice_id"]

    # Same key with a different discount is a conflict, not a replay.
    conflict = await _post(client, env, dict(body, discount_percent="20"))
    assert conflict.status_code == 409


async def test_invalid_percent_is_rejected_by_validation(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    env = await _env(client, db_session, branch)
    for bad in ("0", "-5", "100.01"):
        r = await _post(client, env, _cash_sale(branch, env, bad))
        assert r.status_code == 422, (bad, r.text)
