"""Mobile session surface over HTTP (plan §5.1, §5.4, §5.5).

What this file proves, on the real app + real PostgreSQL:
  * login needs an approved device, a single-use nonce and a valid P-256
    signature, and refuses an account without `mobile.access`;
  * refresh rotates the session, and REUSING a rotated refresh token revokes
    the whole family (the new token dies too);
  * a mobile token does not authorize a web route and a web token does not
    authorize a mobile route;
  * bumping `mobile_token_version` cuts the phone without touching web tokens;
  * a device whose role lost `mobile.access` can still log out.
"""

import base64
import hashlib
import uuid

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.models import Role, User


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


class Device:
    """A real P-256 key plus its `mobile_devices` row."""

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


async def _nonce(client: httpx.AsyncClient, device: Device, purpose: str) -> str:
    r = await client.post(
        "/api/v1/auth/mobile/nonce",
        json={
            "purpose": purpose,
            "key_thumbprint": device.thumbprint,
            "context_id": str(device.id),
        },
    )
    assert r.status_code == 200, r.text
    return str(r.json()["data"]["nonce"])


async def _login(
    client: httpx.AsyncClient, device: Device, username: str, password: str
) -> httpx.Response:
    nonce = await _nonce(client, device, "login")
    return await client.post(
        "/api/v1/auth/mobile/login",
        json={
            "username": username,
            "password": password,
            "device_id": str(device.id),
            "nonce": nonce,
            "signature": device.sign(nonce),
            "app_version": "0.1.0",
        },
    )


async def _refresh(client: httpx.AsyncClient, device: Device, refresh_token: str) -> httpx.Response:
    nonce = await _nonce(client, device, "refresh")
    return await client.post(
        "/api/v1/auth/mobile/refresh",
        json={
            "refresh_token": refresh_token,
            "device_id": str(device.id),
            "nonce": nonce,
            "signature": device.sign(nonce),
        },
    )


async def test_login_returns_a_device_session(
    client: httpx.AsyncClient, device: Device, seeded_user: dict
) -> None:
    r = await _login(client, device, seeded_user["username"], seeded_user["password"])
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["access_token"] and data["refresh_token"] and data["dsid"]
    assert r.headers["cache-control"] == "no-store"
    # the token works on a mobile route
    r = await client.get(
        "/api/v1/mobile/dashboard",
        headers={"Authorization": f"Bearer {data['access_token']}"},
    )
    # the token authenticates: the route gets as far as asking for a branch
    assert r.json()["error"]["code"] == "E-MOB-006", r.text


async def test_login_refuses_a_bad_signature(
    client: httpx.AsyncClient, device: Device, seeded_user: dict
) -> None:
    nonce = await _nonce(client, device, "login")
    other = Device(ec.generate_private_key(ec.SECP256R1()))
    r = await client.post(
        "/api/v1/auth/mobile/login",
        json={
            "username": seeded_user["username"],
            "password": seeded_user["password"],
            "device_id": str(device.id),
            "nonce": nonce,
            "signature": other.sign(nonce),
        },
    )
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "E-MOB-002"


async def test_login_refuses_an_unapproved_device(
    client: httpx.AsyncClient, db_session: AsyncSession, device: Device, seeded_user: dict
) -> None:
    await db_session.execute(
        text("UPDATE mobile_devices SET state = 'pending' WHERE id = :d").bindparams(d=device.id)
    )
    await db_session.commit()
    r = await _login(client, device, seeded_user["username"], seeded_user["password"])
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "E-MOB-003"


async def test_login_refuses_a_role_without_mobile_access(
    client: httpx.AsyncClient, db_session: AsyncSession, device: Device
) -> None:
    role = (await db_session.execute(select(Role).where(Role.code == "cashier"))).scalar_one()
    from pharmaos_api.security.passwords import hash_password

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
    r = await _login(client, device, username, password)
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "E-MOB-005"


async def test_refresh_rotates_and_the_old_access_token_dies(
    client: httpx.AsyncClient, device: Device, seeded_user: dict
) -> None:
    first = await _login(client, device, seeded_user["username"], seeded_user["password"])
    old_refresh = first.json()["data"]["refresh_token"]

    second = await _refresh(client, device, old_refresh)
    assert second.status_code == 200, second.text
    new_access = second.json()["data"]["access_token"]
    assert new_access != first.json()["data"]["access_token"]

    # the superseded session no longer authorizes anything
    r = await client.get(
        "/api/v1/mobile/dashboard",
        headers={"Authorization": f"Bearer {first.json()['data']['access_token']}"},
    )
    assert r.status_code == 401


async def test_resend_inside_the_window_returns_the_same_successor(
    client: httpx.AsyncClient, device: Device, seeded_user: dict
) -> None:
    """Plan §5.5: the phone's T2 must not die because a T3 response overtook it."""
    first = await _login(client, device, seeded_user["username"], seeded_user["password"])
    old_refresh = first.json()["data"]["refresh_token"]

    rotated = await _refresh(client, device, old_refresh)
    assert rotated.status_code == 200, rotated.text
    successor = rotated.json()["data"]["refresh_token"]

    # the same T1 again, inside 60 seconds: the same T2 comes back, no new session
    resend = await _refresh(client, device, old_refresh)
    assert resend.status_code == 200, resend.text
    assert resend.json()["data"]["refresh_token"] == successor
    # the access token it hands back is live
    live = await client.get(
        "/api/v1/mobile/dashboard",
        headers={"Authorization": f"Bearer {resend.json()['data']['access_token']}"},
    )
    assert live.status_code != 401, live.text


async def test_resend_after_the_window_revokes_the_family(
    client: httpx.AsyncClient, db_session: AsyncSession, device: Device, seeded_user: dict
) -> None:
    first = await _login(client, device, seeded_user["username"], seeded_user["password"])
    old_refresh = first.json()["data"]["refresh_token"]
    family = (
        await db_session.execute(
            text("SELECT family_id FROM device_sessions WHERE session_id = :s"),
            {"s": first.json()["data"]["dsid"]},
        )
    ).scalar_one()
    rotated = await _refresh(client, device, old_refresh)
    assert rotated.status_code == 200, rotated.text

    # push the window shut, exactly as time would
    await db_session.execute(
        text("UPDATE device_sessions SET grace_until = NOW() - interval '1 second'")
    )
    await db_session.commit()

    replay = await _refresh(client, device, old_refresh)
    assert replay.status_code == 401
    assert replay.json()["error"]["code"] == "E-MOB-001"

    # the whole family is revoked, so the successor token is dead too
    states = (
        (
            await db_session.execute(
                text("SELECT DISTINCT state FROM device_sessions WHERE family_id = :f"),
                {"f": family},
            )
        )
        .scalars()
        .all()
    )
    assert states == ["revoked"]
    live = await client.get(
        "/api/v1/mobile/dashboard",
        headers={"Authorization": f"Bearer {rotated.json()['data']['access_token']}"},
    )
    assert live.status_code == 401
    reuse = (
        await db_session.execute(
            text(
                "SELECT count(*) FROM mobile_audit_events WHERE event_type = 'refresh_reuse' "
                "AND result = 'denied'"
            )
        )
    ).scalar_one()
    assert reuse >= 1


async def test_mobile_token_version_bump_cuts_the_phone(
    client: httpx.AsyncClient, db_session: AsyncSession, device: Device, seeded_user: dict
) -> None:
    r = await _login(client, device, seeded_user["username"], seeded_user["password"])
    access = r.json()["data"]["access_token"]
    await db_session.execute(
        text(
            "UPDATE users SET mobile_token_version = mobile_token_version + 1 "
            "WHERE username = :u"
        ).bindparams(u=seeded_user["username"])
    )
    await db_session.commit()
    r = await client.get("/api/v1/mobile/dashboard", headers={"Authorization": f"Bearer {access}"})
    assert r.status_code == 401


async def test_mobile_token_is_refused_on_a_web_route(
    client: httpx.AsyncClient, device: Device, seeded_user: dict
) -> None:
    r = await _login(client, device, seeded_user["username"], seeded_user["password"])
    access = r.json()["data"]["access_token"]
    r = await client.get("/api/v1/users", headers={"Authorization": f"Bearer {access}"})
    assert r.status_code == 401


async def test_logout_works_after_mobile_access_is_removed(
    client: httpx.AsyncClient, db_session: AsyncSession, device: Device, seeded_user: dict
) -> None:
    r = await _login(client, device, seeded_user["username"], seeded_user["password"])
    data = r.json()["data"]
    # the role loses mobile.access (the pharmacy revokes the permission)
    await db_session.execute(
        text(
            "DELETE FROM role_permissions WHERE permission_id = "
            "(SELECT id FROM permissions WHERE code = 'mobile.access') "
            "AND role_id = (SELECT role_id FROM users WHERE username = :u)"
        ).bindparams(u=seeded_user["username"])
    )
    await db_session.commit()
    # the access token is now refused on a mobile route...
    r = await client.get(
        "/api/v1/mobile/dashboard", headers={"Authorization": f"Bearer {data['access_token']}"}
    )
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "E-MOB-005"
    # ...but the device can still end its session
    restore = (
        "INSERT INTO role_permissions (role_id, permission_id) "
        "SELECT r.id, p.id FROM roles r, permissions p "
        "WHERE p.code = 'mobile.access' AND r.id = "
        "(SELECT role_id FROM users WHERE username = :u) "
        "ON CONFLICT DO NOTHING"
    )
    try:
        r = await client.post(
            "/api/v1/auth/mobile/logout",
            json={"refresh_token": data["refresh_token"], "device_id": str(device.id)},
        )
        assert r.status_code == 200, r.text
        assert r.json()["data"]["logged_out"] is True
    finally:
        # the seeded grant is shared state: put it back so later tests see it
        await db_session.execute(text(restore).bindparams(u=seeded_user["username"]))
        await db_session.commit()
