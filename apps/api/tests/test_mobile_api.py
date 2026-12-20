"""HTTP surface of the eleven mobile read routes (plan Rev 5.9 §6.2).

What this file proves, on the real app + real PostgreSQL:
  * every route answers with a Bearer token and refuses a cookie-only request;
  * a role without `mobile.access` is refused with E-MOB-005 (not E-AUTH-002);
  * `Cache-Control: no-store` on every response;
  * pagination caps, unknown filter values and extra body fields are rejected;
  * an ambiguous branch is refused with E-MOB-006 plus the accessible list.
"""

import datetime as dt
import uuid
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.models import Branch, Medication, Role, User
from pharmaos_api.security.passwords import hash_password
from pharmaos_api.timeutil import pharmacy_today

GET_ROUTES = (
    "/api/v1/mobile/dashboard",
    "/api/v1/mobile/overview",
    "/api/v1/mobile/alerts",
    "/api/v1/mobile/alerts/summary",
    "/api/v1/mobile/expiry",
    "/api/v1/mobile/inventory",
    "/api/v1/mobile/shortages",
    "/api/v1/mobile/notifications",
    "/api/v1/mobile/notifications/unread-count",
)


@pytest.fixture
async def branch(db_session: AsyncSession) -> Branch:
    b = Branch(name=f"فرع {uuid.uuid4().hex[:6]}", country_code="EG", currency_code="EGP")
    db_session.add(b)
    await db_session.commit()
    return b


@pytest.fixture
async def stocked(db_session: AsyncSession, branch: Branch) -> dict[str, str]:
    """One medication with a sellable batch, an inventory row, a barcode and a
    shortage row — enough for every route to return a real row."""
    med = Medication(trade_name=f"MobMed {uuid.uuid4().hex[:6]}", trade_name_ar="دواء موبايل")
    db_session.add(med)
    await db_session.commit()
    await db_session.execute(
        text(
            "INSERT INTO medication_batches (branch_id, medication_id, batch_number, "
            "expiry_date, quantity, purchase_price) VALUES (:b, :m, :n, :e, :q, :p)"
        ).bindparams(
            b=branch.id,
            m=med.id,
            n=f"B{uuid.uuid4().hex[:6]}",
            e=pharmacy_today() + dt.timedelta(days=40),
            q=Decimal("6"),
            p=Decimal("9.0000"),
        )
    )
    await db_session.execute(
        text(
            "INSERT INTO branch_inventory (branch_id, medication_id, cached_quantity, "
            "reorder_point) VALUES (:b, :m, 6, 5)"
        ).bindparams(b=branch.id, m=med.id)
    )
    code = f"62{uuid.uuid4().int % 10**10:010d}"
    await db_session.execute(
        text("INSERT INTO medication_barcodes (medication_id, barcode) VALUES (:m, :c)").bindparams(
            m=med.id, c=code
        )
    )
    await db_session.execute(
        text(
            "INSERT INTO alerts (branch_id, rule_key, severity, message_key, params, status, "
            "dedup_key) VALUES (:b, 'low_stock', 'warning', 'alert.low_stock', "
            '\'{"invoice_number": "INV-1", "reason": "stock"}\'::jsonb, \'active\', :d)'
        ).bindparams(b=branch.id, d=uuid.uuid4().hex)
    )
    await db_session.execute(
        text(
            "INSERT INTO notifications (branch_id, channel, title_key, body_key, params) VALUES "
            "(:b, 'in_app', 'notif.title', 'notif.body', '{\"discount\": \"10.00\"}'::jsonb)"
        ).bindparams(b=branch.id)
    )
    shortage_id = (
        await db_session.execute(
            text(
                "INSERT INTO shortage_items (branch_id, kind, source, name_text, customer_name, "
                "customer_phone) VALUES (:b, 'pharmacy', 'manual', :n, 'أحمد', '01000000000') "
                "RETURNING id"
            ).bindparams(b=branch.id, n=f"دواء ناقص {uuid.uuid4().hex[:4]}")
        )
    ).scalar_one()
    await db_session.commit()
    return {"branch_id": str(branch.id), "barcode": code, "shortage_id": str(shortage_id)}


async def _bearer(client: httpx.AsyncClient, username: str, password: str) -> dict[str, str]:
    r = await client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    token = r.json()["data"]["access_token"]
    client.cookies.clear()  # the mobile client never sends the web cookie
    return {"Authorization": f"Bearer {token}"}


async def mobile_headers(db_session: AsyncSession, username: str) -> dict[str, str]:
    """A real device session: the mobile contract needs `aud`, `dsid` and `mtv`,
    so a plain web bearer is no longer a valid mobile credential."""
    from pharmaos_api.security.jwt import create_token

    user = (await db_session.execute(select(User).where(User.username == username))).scalar_one()
    device_id = (
        await db_session.execute(
            text(
                "INSERT INTO mobile_devices (public_key, key_thumbprint, state, platform) "
                "VALUES (:k, :t, 'approved', 'android') RETURNING id"
            ).bindparams(k=b"0Y", t=uuid.uuid4().hex + uuid.uuid4().hex)
        )
    ).scalar_one()
    dsid = uuid.uuid4()
    await db_session.execute(
        text(
            "INSERT INTO device_sessions (session_id, user_id, device_id, family_id, "
            "refresh_jti_hash, expires_at) VALUES (:s, :u, :d, :f, :h, NOW() + interval '7 days')"
        ).bindparams(
            s=dsid, u=user.id, d=device_id, f=uuid.uuid4(), h=uuid.uuid4().hex + uuid.uuid4().hex
        )
    )
    await db_session.commit()
    token = create_token(
        user_id=user.id,
        token_version=user.token_version,
        token_type="access",
        role_code=user.role.code if user.role is not None else None,
        audience="pharmaos-mobile",
        extra_claims={"dsid": str(dsid), "mtv": user.mobile_token_version, "ct": "mobile"},
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
async def auth(db_session: AsyncSession, seeded_user: dict) -> dict[str, str]:
    return await mobile_headers(db_session, seeded_user["username"])


async def test_every_route_answers_with_bearer(
    client: httpx.AsyncClient, auth: dict[str, str], stocked: dict[str, str]
) -> None:
    b = stocked["branch_id"]
    for path in GET_ROUTES:
        r = await client.get(path, params={"branch_id": b}, headers=auth)
        assert r.status_code == 200, (path, r.text)
        assert r.json()["success"] is True
        assert r.headers["cache-control"] == "no-store", path
    sub = await client.get(
        f"/api/v1/mobile/shortages/{stocked['shortage_id']}/substitutes",
        params={"branch_id": b},
        headers=auth,
    )
    assert sub.status_code == 200, sub.text
    scan = await client.post(
        "/api/v1/mobile/barcode/lookup",
        json={"barcode": stocked["barcode"], "branch_id": b},
        headers=auth,
    )
    assert scan.status_code == 200, scan.text
    assert Decimal(scan.json()["data"]["sellable_stock"]) == Decimal("6")


async def test_cookie_alone_is_refused(
    client: httpx.AsyncClient, seeded_user: dict, stocked: dict[str, str]
) -> None:
    r = await client.post(
        "/api/v1/auth/login",
        json={"username": seeded_user["username"], "password": seeded_user["password"]},
    )
    assert r.status_code == 200 and "pharmaos_access" in r.cookies
    # the client keeps the cookie; a mobile route must still refuse it
    r = await client.get("/api/v1/mobile/overview", params={"branch_id": stocked["branch_id"]})
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "E-AUTH-001"


async def test_bearer_beats_cookie_on_mobile_route(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    seeded_user: dict,
    stocked: dict[str, str],
) -> None:
    # a web login leaves its cookie in the jar
    r = await client.post(
        "/api/v1/auth/login",
        json={"username": seeded_user["username"], "password": seeded_user["password"]},
    )
    assert r.status_code == 200
    headers = await mobile_headers(db_session, seeded_user["username"])
    # cookie is still in the jar; the mobile Bearer token decides
    r = await client.get(
        "/api/v1/mobile/overview",
        params={"branch_id": stocked["branch_id"]},
        headers=headers,
    )
    assert r.status_code == 200, r.text


async def test_role_without_mobile_access_is_e_mob_005(
    client: httpx.AsyncClient, db_session: AsyncSession, stocked: dict[str, str]
) -> None:
    role = (await db_session.execute(select(Role).where(Role.code == "cashier"))).scalar_one()
    username, password = f"cash_{uuid.uuid4().hex[:8]}", "C4shier!aa"
    db_session.add(
        User(
            username=username,
            full_name="كاشير اختبار",
            password_hash=hash_password(password),
            role_id=role.id,
        )
    )
    await db_session.commit()
    headers = await mobile_headers(db_session, username)
    r = await client.get(
        "/api/v1/mobile/inventory", params={"branch_id": stocked["branch_id"]}, headers=headers
    )
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "E-MOB-005"


async def test_ambiguous_branch_returns_the_accessible_list(
    client: httpx.AsyncClient, auth: dict[str, str], stocked: dict[str, str]
) -> None:
    r = await client.get("/api/v1/mobile/overview", headers=auth)
    assert r.status_code == 403
    body = r.json()["error"]
    assert body["code"] == "E-MOB-006"
    choices = body["details"]["available_branches"]
    assert choices and all({"branch_id", "name"} <= set(c) for c in choices)


async def test_filters_and_paging_caps_are_enforced(
    client: httpx.AsyncClient, auth: dict[str, str], stocked: dict[str, str]
) -> None:
    b = stocked["branch_id"]
    bad = await client.get(
        "/api/v1/mobile/alerts", params={"branch_id": b, "status": "bogus"}, headers=auth
    )
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "E-VAL-001"
    cap = await client.get(
        "/api/v1/mobile/inventory", params={"branch_id": b, "skip": 501}, headers=auth
    )
    assert cap.status_code == 422
    expiry_cap = await client.get(
        "/api/v1/mobile/expiry", params={"branch_id": b, "skip": 2001}, headers=auth
    )
    assert expiry_cap.status_code == 422
    ok = await client.get(
        "/api/v1/mobile/expiry", params={"branch_id": b, "skip": 2000, "limit": 1}, headers=auth
    )
    assert ok.status_code == 200


async def test_redaction_and_pii(
    client: httpx.AsyncClient, auth: dict[str, str], stocked: dict[str, str]
) -> None:
    b = stocked["branch_id"]
    alerts = (
        await client.get("/api/v1/mobile/alerts", params={"branch_id": b}, headers=auth)
    ).json()
    params = alerts["data"]["items"][0]["params_redacted"]
    # super_admin holds reports.financial, so the invoice number survives HERE;
    # the deny-by-default rule itself is covered in test_mobile_read.py.
    assert "reason" in params
    shortages = (
        await client.get("/api/v1/mobile/shortages", params={"branch_id": b}, headers=auth)
    ).json()
    item = shortages["data"]["items"][0]
    assert "customer_name" not in item and "customer_phone" not in item


async def test_barcode_body_rules(
    client: httpx.AsyncClient, auth: dict[str, str], stocked: dict[str, str]
) -> None:
    b = stocked["branch_id"]
    extra = await client.post(
        "/api/v1/mobile/barcode/lookup",
        json={"barcode": stocked["barcode"], "branch_id": b, "sale": True},
        headers=auth,
    )
    assert extra.status_code == 422 and extra.json()["error"]["code"] == "E-VAL-001"
    missing = await client.post(
        "/api/v1/mobile/barcode/lookup",
        json={"barcode": "0000000000000", "branch_id": b},
        headers=auth,
    )
    assert missing.status_code == 404


def test_every_mobile_route_declares_its_auth_mode() -> None:
    """Plan §5.1: a route without a declared mode fails the build, not review."""
    from fastapi.routing import APIRoute

    from pharmaos_api.main import create_app

    def walk(routes):  # type: ignore[no-untyped-def]
        for r in routes:
            if isinstance(r, APIRoute):
                yield r
            elif hasattr(r, "original_router"):
                yield from walk(r.original_router.routes)

    app = create_app(license_scheduler=False)
    mobile = [r for r in walk(app.routes) if r.path.startswith("/api/v1/mobile")]
    read_routes = [r for r in mobile if getattr(r, "auth_mode", None) == "mobile_access"]
    assert len(read_routes) == 11, [r.path for r in mobile]
    # pairing runs before any session and declares its own mode instead
    undeclared = [r.path for r in mobile if not getattr(r, "auth_mode", None)]
    assert undeclared == []


async def test_mobile_branch_isolation(
    client: httpx.AsyncClient, db_session: AsyncSession, stocked: dict[str, str]
) -> None:
    """A mobile caller naming a branch it is not a member of is refused, not served."""
    role = (await db_session.execute(select(Role).where(Role.code == "pharmacist"))).scalar_one()
    username, password = f"pharm_{uuid.uuid4().hex[:8]}", "Ph4rmacist!aa"
    user = User(
        username=username,
        full_name="صيدلاني اختبار",
        password_hash=hash_password(password),
        role_id=role.id,
    )
    db_session.add(user)
    await db_session.commit()
    other = Branch(name=f"فرع آخر {uuid.uuid4().hex[:6]}", country_code="EG", currency_code="EGP")
    db_session.add(other)
    await db_session.commit()
    await db_session.execute(
        text("DELETE FROM user_branches WHERE user_id = :u AND branch_id = :b").bindparams(
            u=user.id, b=other.id
        )
    )
    await db_session.commit()
    headers = await mobile_headers(db_session, username)
    r = await client.get(
        "/api/v1/mobile/inventory", params={"branch_id": str(other.id)}, headers=headers
    )
    assert r.status_code == 403
    assert r.json()["error"]["code"] in {"E-MOB-006", "E-AUTH-002"}
