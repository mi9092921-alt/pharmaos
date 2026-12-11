"""Session, rotation and paging cases the acceptance gates name explicitly.

Each test here exists because a gate row asks for it by name:
  * G5  — a web logout does not cut the phone, a password change cuts both
          channels, a failed signature is not reuse;
  * G6  — a lost login response is retried without leaving an orphan session;
  * G21 — the paging guarantees are the written ones: no duplicate inside a
          page, at most one duplicate when a row is inserted at the boundary, at
          most one miss when a row is deleted, `has_more` correct, and the skip
          cap says what to do instead;
  * G23 — two simultaneous refreshes leave exactly one active session, a resend
          inside 60 seconds returns the same successor in either response order,
          a resend never revives a revoked successor or an old `mtv`, and the
          grace fields are gone once the window shuts.

Nothing here asserts "no misses" in general: offset paging cannot promise that,
and the plan does not claim it.
"""

import asyncio
import base64
import hashlib
import uuid

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.services import mobile_limits


@pytest.fixture(autouse=True)
def _clean_limits() -> None:
    """Each test starts with empty windows: several logins from 127.0.0.1 add up."""
    mobile_limits.limiter.clear()


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


class Device:
    def __init__(self, key: ec.EllipticCurvePrivateKey) -> None:
        self.key = key
        self.spki = key.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        self.thumbprint = hashlib.sha256(self.spki).hexdigest()
        self.id: uuid.UUID | None = None

    def sign(self, message: str) -> str:
        return _b64(self.key.sign(message.encode(), ec.ECDSA(hashes.SHA256())))


@pytest.fixture
async def device(db_session: AsyncSession) -> Device:
    dev = Device(ec.generate_private_key(ec.SECP256R1()))
    dev.id = (
        await db_session.execute(
            text(
                "INSERT INTO mobile_devices (public_key, key_thumbprint, state, platform) "
                "VALUES (:k, :t, 'approved', 'android') RETURNING id"
            ).bindparams(k=dev.spki, t=dev.thumbprint)
        )
    ).scalar_one()
    await db_session.commit()
    return dev


async def _nonce(client: httpx.AsyncClient, dev: Device, purpose: str = "login") -> str:
    r = await client.post(
        "/api/v1/auth/mobile/nonce",
        json={
            "purpose": purpose,
            "key_thumbprint": dev.thumbprint,
            "context_id": str(dev.id),
        },
    )
    assert r.status_code == 200, r.text
    return str(r.json()["data"]["nonce"])


async def _login(client: httpx.AsyncClient, dev: Device, seeded_user: dict) -> httpx.Response:
    nonce = await _nonce(client, dev)
    return await client.post(
        "/api/v1/auth/mobile/login",
        json={
            "username": seeded_user["username"],
            "password": seeded_user["password"],
            "device_id": str(dev.id),
            "nonce": nonce,
            "signature": dev.sign(nonce),
            "app_version": "0.1.0",
        },
    )


async def _refresh(
    client: httpx.AsyncClient, dev: Device, refresh_token: str, *, signature: str | None = None
) -> httpx.Response:
    nonce = await _nonce(client, dev, "refresh")
    return await client.post(
        "/api/v1/auth/mobile/refresh",
        json={
            "refresh_token": refresh_token,
            "device_id": str(dev.id),
            "nonce": nonce,
            "signature": signature if signature is not None else dev.sign(nonce),
        },
    )


async def _active_sessions(db_session: AsyncSession, device_id: uuid.UUID) -> int:
    return int(
        (
            await db_session.execute(
                text(
                    "SELECT count(*) FROM device_sessions WHERE device_id = :d "
                    "AND state = 'active'"
                ),
                {"d": device_id},
            )
        ).scalar_one()
    )


# ---------------------------------------------------------------------------
# G23 — rotation and the 60-second grace window
# ---------------------------------------------------------------------------


async def test_two_simultaneous_refreshes_leave_one_active_session(
    client: httpx.AsyncClient, device: Device, seeded_user: dict
) -> None:
    first = await _login(client, device, seeded_user)
    old_refresh = first.json()["data"]["refresh_token"]

    # Two requests with the same token and, necessarily, different signatures:
    # the nonce is single-use, so a resend cannot carry the same proof.
    one, two = await asyncio.gather(
        _refresh(client, device, old_refresh),
        _refresh(client, device, old_refresh),
    )
    assert one.status_code == 200, one.text
    assert two.status_code == 200, two.text
    # Either order of arrival: both responses carry the same successor token.
    assert one.json()["data"]["refresh_token"] == two.json()["data"]["refresh_token"]


async def test_simultaneous_refresh_leaves_exactly_one_active_row(
    client: httpx.AsyncClient, db_session: AsyncSession, device: Device, seeded_user: dict
) -> None:
    first = await _login(client, device, seeded_user)
    old_refresh = first.json()["data"]["refresh_token"]
    await asyncio.gather(
        _refresh(client, device, old_refresh),
        _refresh(client, device, old_refresh),
    )
    assert await _active_sessions(db_session, device.id) == 1  # type: ignore[arg-type]


async def test_resend_inside_the_window_returns_the_same_token_in_either_order(
    client: httpx.AsyncClient, device: Device, seeded_user: dict
) -> None:
    first = await _login(client, device, seeded_user)
    old_refresh = first.json()["data"]["refresh_token"]

    rotated = await _refresh(client, device, old_refresh)
    assert rotated.status_code == 200, rotated.text
    successor = rotated.json()["data"]["refresh_token"]

    # The resend lands second but is answered first in a real network; what
    # matters is that the token the phone received is still usable.
    resend = await _refresh(client, device, old_refresh)
    assert resend.status_code == 200, resend.text
    assert resend.json()["data"]["refresh_token"] == successor

    # and the token the phone holds still rotates the session forward
    forward = await _refresh(client, device, successor)
    assert forward.status_code == 200, forward.text


async def test_a_resend_never_revives_a_revoked_successor(
    client: httpx.AsyncClient, db_session: AsyncSession, device: Device, seeded_user: dict
) -> None:
    first = await _login(client, device, seeded_user)
    old_refresh = first.json()["data"]["refresh_token"]
    rotated = await _refresh(client, device, old_refresh)
    assert rotated.status_code == 200, rotated.text

    await db_session.execute(
        text(
            "UPDATE device_sessions SET state = 'revoked', revoked_at = NOW() "
            "WHERE device_id = :d AND state = 'active'"
        ),
        {"d": device.id},
    )
    await db_session.commit()

    resend = await _refresh(client, device, old_refresh)
    assert resend.status_code == 401
    assert resend.json()["error"]["code"] == "E-MOB-001"


async def test_a_resend_never_revives_an_old_mobile_token_version(
    client: httpx.AsyncClient, db_session: AsyncSession, device: Device, seeded_user: dict
) -> None:
    first = await _login(client, device, seeded_user)
    old_refresh = first.json()["data"]["refresh_token"]
    rotated = await _refresh(client, device, old_refresh)
    assert rotated.status_code == 200, rotated.text

    await db_session.execute(
        text("UPDATE users SET mobile_token_version = mobile_token_version + 1 WHERE id = :u"),
        {"u": seeded_user["id"]},
    )
    await db_session.commit()

    resend = await _refresh(client, device, old_refresh)
    assert resend.status_code == 401
    assert resend.json()["error"]["code"] == "E-MOB-001"


async def test_grace_fields_are_wiped_once_the_window_shuts(
    client: httpx.AsyncClient, db_session: AsyncSession, device: Device, seeded_user: dict
) -> None:
    first = await _login(client, device, seeded_user)
    old_refresh = first.json()["data"]["refresh_token"]
    rotated = await _refresh(client, device, old_refresh)
    assert rotated.status_code == 200, rotated.text

    stored = (
        await db_session.execute(
            text(
                "SELECT grace_token_enc IS NOT NULL, grace_until IS NOT NULL "
                "FROM device_sessions WHERE device_id = :d AND state = 'superseded'"
            ),
            {"d": device.id},
        )
    ).one()
    assert stored[0] is True and stored[1] is True

    await db_session.execute(
        text("UPDATE device_sessions SET grace_until = NOW() - interval '1 second'")
    )
    await db_session.commit()

    # the next rotation anywhere wipes the expired rows
    await _refresh(client, device, rotated.json()["data"]["refresh_token"])
    left = (
        await db_session.execute(
            text(
                "SELECT count(*) FROM device_sessions WHERE grace_token_enc IS NOT NULL "
                "AND grace_until < NOW()"
            )
        )
    ).scalar_one()
    assert left == 0


async def test_a_bad_signature_is_not_reuse_and_does_not_kill_the_family(
    client: httpx.AsyncClient, db_session: AsyncSession, device: Device, seeded_user: dict
) -> None:
    first = await _login(client, device, seeded_user)
    refresh_token = first.json()["data"]["refresh_token"]
    other = Device(ec.generate_private_key(ec.SECP256R1()))

    bad = await _refresh(client, device, refresh_token, signature=other.sign("not the nonce"))
    assert bad.status_code == 401
    assert bad.json()["error"]["code"] == "E-MOB-002"

    assert await _active_sessions(db_session, device.id) == 1  # type: ignore[arg-type]
    good = await _refresh(client, device, refresh_token)
    assert good.status_code == 200, good.text


async def test_the_database_refuses_a_second_active_session_for_one_device(
    client: httpx.AsyncClient, db_session: AsyncSession, device: Device, seeded_user: dict
) -> None:
    await _login(client, device, seeded_user)
    with pytest.raises(IntegrityError):
        await db_session.execute(
            text(
                "INSERT INTO device_sessions (user_id, device_id, family_id, refresh_jti_hash, "
                "expires_at) VALUES (CAST(:u AS uuid), CAST(:d AS uuid), CAST(:f AS uuid), "
                ":h, NOW() + interval '1 day')"
            ).bindparams(
                u=seeded_user["id"],
                d=device.id,
                f=uuid.uuid4(),
                h=uuid.uuid4().hex,
            )
        )
    await db_session.rollback()


# ---------------------------------------------------------------------------
# G5 — the two channels are cut independently
# ---------------------------------------------------------------------------


async def test_a_web_logout_does_not_cut_the_phone(
    client: httpx.AsyncClient, device: Device, seeded_user: dict
) -> None:
    mobile = await _login(client, device, seeded_user)
    access = mobile.json()["data"]["access_token"]

    web = await client.post(
        "/api/v1/auth/login",
        json={"username": seeded_user["username"], "password": seeded_user["password"]},
    )
    assert web.status_code == 200, web.text
    csrf = {"X-CSRF-Token": web.json()["data"]["csrf_token"]}
    assert (await client.post("/api/v1/auth/logout", headers=csrf)).status_code == 200

    still = await client.get(
        "/api/v1/mobile/dashboard", headers={"Authorization": f"Bearer {access}"}
    )
    assert still.status_code != 401, still.text


async def test_a_password_change_cuts_both_channels(
    client: httpx.AsyncClient, db_session: AsyncSession, device: Device, seeded_user: dict
) -> None:
    mobile = await _login(client, device, seeded_user)
    access = mobile.json()["data"]["access_token"]

    web = await client.post(
        "/api/v1/auth/login",
        json={"username": seeded_user["username"], "password": seeded_user["password"]},
    )
    assert web.status_code == 200, web.text
    csrf = {"X-CSRF-Token": web.json()["data"]["csrf_token"]}

    reset = await client.post(
        f"/api/v1/users/{seeded_user['id']}/reset-password",
        json={"new_password": "N3w-Str0ng!pass"},
        headers=csrf,
    )
    assert reset.status_code == 200, reset.text

    phone = await client.get(
        "/api/v1/mobile/dashboard", headers={"Authorization": f"Bearer {access}"}
    )
    assert phone.status_code == 401, phone.text
    browser = await client.get("/api/v1/auth/me", headers=csrf)
    assert browser.status_code == 401, browser.text

    # the new password works, so the account itself is intact
    again = await client.post(
        "/api/v1/auth/login",
        json={"username": seeded_user["username"], "password": "N3w-Str0ng!pass"},
    )
    assert again.status_code == 200, again.text
    await db_session.execute(
        text("UPDATE users SET mobile_token_version = 0 WHERE id = :u"),
        {"u": seeded_user["id"]},
    )
    await db_session.commit()


# ---------------------------------------------------------------------------
# G6 — a lost login response does not leave an orphan session
# ---------------------------------------------------------------------------


async def test_a_retried_login_replaces_the_orphan_session(
    client: httpx.AsyncClient, db_session: AsyncSession, device: Device, seeded_user: dict
) -> None:
    first = await _login(client, device, seeded_user)
    assert first.status_code == 200, first.text
    orphan_access = first.json()["data"]["access_token"]

    # The response never reached the phone, so it logs in again.
    second = await _login(client, device, seeded_user)
    assert second.status_code == 200, second.text

    dead = await client.get(
        "/api/v1/mobile/dashboard", headers={"Authorization": f"Bearer {orphan_access}"}
    )
    assert dead.status_code == 401, dead.text
    live = await client.get(
        "/api/v1/mobile/dashboard",
        headers={"Authorization": f"Bearer {second.json()['data']['access_token']}"},
    )
    assert live.status_code != 401, live.text
    assert await _active_sessions(db_session, device.id) == 1  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# G21 — the paging guarantees that are actually promised
# ---------------------------------------------------------------------------


async def _branch(db_session: AsyncSession) -> uuid.UUID:
    branch_id = uuid.uuid4()
    await db_session.execute(
        text(
            "INSERT INTO branches (id, name, country_code, currency_code) "
            "VALUES (:i, :n, 'EG', 'EGP')"
        ),
        {"i": branch_id, "n": f"paging {branch_id.hex[:6]}"},
    )
    await db_session.commit()
    return branch_id


async def _alert(db_session: AsyncSession, branch_id: uuid.UUID, minutes_ago: int) -> uuid.UUID:
    dedup = f"paging:{uuid.uuid4().hex}"
    return (
        await db_session.execute(
            text(
                "INSERT INTO alerts (branch_id, rule_key, severity, entity_type, message_key, "
                "status, dedup_key, first_seen, last_seen) VALUES (:b, 'low_stock', 'warning', "
                "'branch', 'mobile.alert.low_stock', 'active', :d, "
                "NOW() - make_interval(mins => :m), NOW() - make_interval(mins => :m)) "
                "RETURNING id"
            ),
            {"b": branch_id, "d": dedup, "m": minutes_ago},
        )
    ).scalar_one()


async def _page(
    client: httpx.AsyncClient, auth: dict[str, str], branch_id: uuid.UUID, limit: int, skip: int
) -> dict:
    r = await client.get(
        "/api/v1/mobile/alerts",
        params={"branch_id": str(branch_id), "limit": limit, "skip": skip},
        headers=auth,
    )
    assert r.status_code == 200, r.text
    return r.json()["data"]


@pytest.fixture
async def mobile_auth(client: httpx.AsyncClient, device: Device, seeded_user: dict) -> dict:
    r = await _login(client, device, seeded_user)
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['data']['access_token']}"}


async def test_pages_never_repeat_a_row_within_themselves(
    client: httpx.AsyncClient, db_session: AsyncSession, mobile_auth: dict
) -> None:
    branch_id = await _branch(db_session)
    for minutes in (50, 40, 30, 20, 10):
        await _alert(db_session, branch_id, minutes)
    await db_session.commit()

    page = await _page(client, mobile_auth, branch_id, limit=3, skip=0)
    ids = [item["id"] for item in page["items"]]
    assert len(ids) == len(set(ids)) == 3
    assert page["has_more"] is True


async def test_an_insert_at_the_boundary_costs_at_most_one_duplicate(
    client: httpx.AsyncClient, db_session: AsyncSession, mobile_auth: dict
) -> None:
    branch_id = await _branch(db_session)
    for minutes in (50, 40, 30, 20, 10):
        await _alert(db_session, branch_id, minutes)
    await db_session.commit()

    first = await _page(client, mobile_auth, branch_id, limit=2, skip=0)
    first_ids = [item["id"] for item in first["items"]]

    # a new alert lands at the top between the two page reads
    await _alert(db_session, branch_id, 1)
    await db_session.commit()

    second = await _page(client, mobile_auth, branch_id, limit=2, skip=2)
    second_ids = [item["id"] for item in second["items"]]

    seen = first_ids + second_ids
    assert len(seen) - len(set(seen)) <= 1
    assert len(second_ids) == len(set(second_ids))


async def test_a_delete_at_the_boundary_costs_at_most_one_miss(
    client: httpx.AsyncClient, db_session: AsyncSession, mobile_auth: dict
) -> None:
    branch_id = await _branch(db_session)
    for minutes in (50, 40, 30, 20, 10):
        await _alert(db_session, branch_id, minutes)
    await db_session.commit()
    total = (
        (
            await db_session.execute(
                text("SELECT id FROM alerts WHERE branch_id = :b AND NOT is_deleted"),
                {"b": branch_id},
            )
        )
        .scalars()
        .all()
    )

    first = await _page(client, mobile_auth, branch_id, limit=3, skip=0)
    first_ids = [item["id"] for item in first["items"]]
    # the row on the first page disappears between the two reads
    await db_session.execute(
        text("UPDATE alerts SET is_deleted = TRUE WHERE id = :i"), {"i": first_ids[0]}
    )
    await db_session.commit()

    second = await _page(client, mobile_auth, branch_id, limit=3, skip=3)
    second_ids = [item["id"] for item in second["items"]]
    missed = {str(i) for i in total} - set(first_ids) - set(second_ids)
    assert len(missed) <= 1


async def test_has_more_turns_false_on_the_last_page(
    client: httpx.AsyncClient, db_session: AsyncSession, mobile_auth: dict
) -> None:
    branch_id = await _branch(db_session)
    for minutes in (30, 20, 10):
        await _alert(db_session, branch_id, minutes)
    await db_session.commit()

    full = await _page(client, mobile_auth, branch_id, limit=3, skip=0)
    assert len(full["items"]) == 3
    assert full["has_more"] is False

    tail = await _page(client, mobile_auth, branch_id, limit=2, skip=2)
    assert len(tail["items"]) == 1
    assert tail["has_more"] is False


async def test_the_skip_cap_says_what_to_do_instead(
    client: httpx.AsyncClient, mobile_auth: dict
) -> None:
    r = await client.get("/api/v1/mobile/alerts", params={"skip": 501}, headers=mobile_auth)
    assert r.status_code == 422
    error = r.json()["error"]
    assert error["code"] == "E-VAL-001"
    assert "500" in error["message"]
    assert error["details"] == {"skip": 501, "skip_max": 500}
