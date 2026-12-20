"""Licence modes against the mobile surface (plan §12.2 G8, §6.5).

The rule this file pins: an expired licence is not a reason to lock the staff
out of the system. READ_ONLY keeps the control plane alive — web and mobile
sessions, nonce, barcode lookup, and both device re-approval paths — while every
write stays refused and no new device can pair. Locked states (TAMPER,
KEY_LOST, UNLICENSED, CLOCK_ERROR) refuse everything mobile before the handler.

What is proven on the real app + real PostgreSQL:
  * a phone can sign in, refresh and log out while the licence is READ_ONLY;
  * barcode lookup reaches its handler in READ_ONLY (404 for an unknown code,
    not a licence refusal);
  * a restored device parked in `pending_reapproval` completes the full
    re-approval cycle in READ_ONLY (desktop six digits + phone signature);
  * new pairing is refused in READ_ONLY: `pairing/start`, `pair/complete` and
    `pairing/{id}/approve` are all 403 `E-LIC-002`, and `pair/status` is a GET
    that the gate does not touch;
  * a POS write stays 403 `E-LIC-002`;
  * the same control-plane allowlist applies to the dynamic-expiry branch
    (ACTIVE state whose grace window has passed);
  * TAMPER and KEY_LOST refuse every mobile path, allowlist included.
"""

import base64
import hashlib
import uuid

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.errors import ErrorCode
from pharmaos_api.licensing import runtime
from pharmaos_api.licensing.runtime import LicenseRuntimeState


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


def _read_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        runtime,
        "get_state",
        lambda: LicenseRuntimeState(status=runtime.STATUS_READ_ONLY),
    )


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


@pytest.fixture
async def parked(db_session: AsyncSession) -> dict[str, object]:
    """A device in exactly the state a restore leaves it in."""
    dev = Device(ec.generate_private_key(ec.SECP256R1()))
    device_id = (
        await db_session.execute(
            text(
                "INSERT INTO mobile_devices (public_key, key_thumbprint, state, platform, model) "
                "VALUES (:k, :t, 'pending_reapproval', 'android', 'Pixel parked') RETURNING id"
            ).bindparams(k=dev.spki, t=dev.thumbprint)
        )
    ).scalar_one()
    await db_session.commit()
    return {"id": device_id, "device": dev}


async def _nonce(client: httpx.AsyncClient, dev: Device, purpose: str) -> str:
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


async def _login(
    client: httpx.AsyncClient, dev: Device, username: str, password: str
) -> httpx.Response:
    nonce = await _nonce(client, dev, "login")
    return await client.post(
        "/api/v1/auth/mobile/login",
        json={
            "username": username,
            "password": password,
            "device_id": str(dev.id),
            "nonce": nonce,
            "signature": dev.sign(nonce),
            "app_version": "0.1.0",
        },
    )


async def _csrf(client: httpx.AsyncClient, seeded_user: dict) -> dict[str, str]:
    r = await client.post(
        "/api/v1/auth/login",
        json={"username": seeded_user["username"], "password": seeded_user["password"]},
    )
    assert r.status_code == 200, r.text
    return {"X-CSRF-Token": r.json()["data"]["csrf_token"]}


# ---------------------------------------------------------------------------
# READ_ONLY keeps the control plane alive
# ---------------------------------------------------------------------------


async def test_read_only_lets_a_phone_sign_in_refresh_and_log_out(
    client: httpx.AsyncClient, device: Device, seeded_user: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    _read_only(monkeypatch)

    logged_in = await _login(client, device, seeded_user["username"], seeded_user["password"])
    assert logged_in.status_code == 200, logged_in.text
    data = logged_in.json()["data"]

    nonce = await _nonce(client, device, "refresh")
    refreshed = await client.post(
        "/api/v1/auth/mobile/refresh",
        json={
            "refresh_token": data["refresh_token"],
            "device_id": str(device.id),
            "nonce": nonce,
            "signature": device.sign(nonce),
        },
    )
    assert refreshed.status_code == 200, refreshed.text

    out = await client.post(
        "/api/v1/auth/mobile/logout",
        json={
            "refresh_token": refreshed.json()["data"]["refresh_token"],
            "device_id": str(device.id),
        },
    )
    assert out.status_code == 200, out.text
    assert out.json()["data"]["logged_out"] is True


async def test_read_only_lets_the_web_session_work_too(
    client: httpx.AsyncClient, seeded_user: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pre-existing gap: web login/refresh/logout were refused in READ_ONLY."""
    _read_only(monkeypatch)
    login = await client.post(
        "/api/v1/auth/login",
        json={"username": seeded_user["username"], "password": seeded_user["password"]},
    )
    assert login.status_code == 200, login.text
    csrf = {"X-CSRF-Token": login.json()["data"]["csrf_token"]}
    out = await client.post("/api/v1/auth/logout", headers=csrf)
    assert out.status_code == 200, out.text


async def _branch(db_session: AsyncSession) -> uuid.UUID:
    """A live branch for this file, seeded here rather than borrowed.

    A freshly migrated QA database has no branches: every earlier version of
    this test read whichever branch another module happened to leave behind, so
    it passed in the full sequence and died alone. One idempotent row is enough
    and it changes no assertion.
    """
    bid = (
        await db_session.execute(text("SELECT id FROM branches WHERE NOT is_deleted LIMIT 1"))
    ).scalar_one_or_none()
    if bid is not None:
        return bid
    bid = (
        await db_session.execute(
            text(
                "INSERT INTO branches (name, country_code, currency_code) "
                "VALUES ('Licence-mode QA branch', 'EG', 'EGP') RETURNING id"
            )
        )
    ).scalar_one()
    await db_session.commit()
    return bid


async def test_read_only_lets_barcode_lookup_reach_its_handler(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    device: Device,
    seeded_user: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _read_only(monkeypatch)
    branch_id = await _branch(db_session)
    logged_in = await _login(client, device, seeded_user["username"], seeded_user["password"])
    access = logged_in.json()["data"]["access_token"]
    r = await client.post(
        "/api/v1/mobile/barcode/lookup",
        json={"barcode": "0000000000000", "branch_id": str(branch_id)},
        headers={"Authorization": f"Bearer {access}"},
    )
    # The gate let it through: the answer comes from the handler, not the licence.
    assert r.status_code == 404, r.text
    assert r.json()["error"]["code"] == ErrorCode.NOT_FOUND


async def test_read_only_completes_the_reapproval_cycle_after_a_restore(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    seeded_user: dict,
    parked: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dev = parked["device"]
    assert isinstance(dev, Device)
    _read_only(monkeypatch)

    csrf = await _csrf(client, seeded_user)
    started = await client.post(f"/api/v1/devices/{parked['id']}/reapprove/start", headers=csrf)
    assert started.status_code == 200, started.text
    code = started.json()["data"]["code"]

    nonce = await _nonce(client, dev, "reapprove")
    confirmed = await client.post(
        "/api/v1/mobile/device/reapprove",
        json={
            "device_id": str(parked["id"]),
            "code": code,
            "nonce": nonce,
            "signature": dev.sign(nonce),
        },
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["data"]["state"] == "approved"
    state = (
        await db_session.execute(
            text("SELECT state FROM mobile_devices WHERE id = :d"), {"d": parked["id"]}
        )
    ).scalar_one()
    assert state == "approved"


# ---------------------------------------------------------------------------
# READ_ONLY still refuses every write and every new device
# ---------------------------------------------------------------------------


async def test_read_only_refuses_new_pairing(
    client: httpx.AsyncClient, seeded_user: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    _read_only(monkeypatch)
    csrf = await _csrf(client, seeded_user)

    started = await client.post("/api/v1/devices/pairing/start", headers=csrf)
    assert started.status_code == 403
    assert started.json()["error"]["code"] == ErrorCode.LICENSE_READ_ONLY

    completed = await client.post("/api/v1/mobile/pair/complete", json={})
    assert completed.status_code == 403
    assert completed.json()["error"]["code"] == ErrorCode.LICENSE_READ_ONLY

    approved = await client.post(f"/api/v1/devices/pairing/{uuid.uuid4()}/approve", headers=csrf)
    assert approved.status_code == 403
    assert approved.json()["error"]["code"] == ErrorCode.LICENSE_READ_ONLY


async def test_read_only_does_not_touch_pair_status_because_it_is_a_get(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _read_only(monkeypatch)
    r = await client.get("/api/v1/mobile/pair/status")
    assert r.status_code != 403 or r.json()["error"]["code"] != ErrorCode.LICENSE_READ_ONLY


async def test_read_only_keeps_a_pos_write_refused(
    client: httpx.AsyncClient, seeded_user: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    _read_only(monkeypatch)
    csrf = await _csrf(client, seeded_user)
    r = await client.post("/api/v1/pos/invoices", json={}, headers=csrf)
    assert r.status_code == 403
    assert r.json()["error"]["code"] == ErrorCode.LICENSE_READ_ONLY


# ---------------------------------------------------------------------------
# The dynamic-expiry branch runs the same allowlist
# ---------------------------------------------------------------------------


async def test_dynamic_expiry_applies_the_same_control_plane(
    client: httpx.AsyncClient,
    device: Device,
    seeded_user: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import UTC, datetime, timedelta

    past = datetime.now(UTC) - timedelta(days=1)
    monkeypatch.setattr(
        runtime,
        "get_state",
        lambda: LicenseRuntimeState(
            status=runtime.STATUS_ACTIVE,
            hwid="PHAR-TEST-0000-0000-0000",
            valid_until=past - timedelta(days=30),
            grace_until=past,
        ),
    )

    logged_in = await _login(client, device, seeded_user["username"], seeded_user["password"])
    assert logged_in.status_code == 200, logged_in.text

    paired = await client.post("/api/v1/mobile/pair/complete", json={})
    assert paired.status_code == 403
    assert paired.json()["error"]["code"] == ErrorCode.LICENSE_READ_ONLY

    csrf = await _csrf(client, seeded_user)
    sale = await client.post("/api/v1/pos/invoices", json={}, headers=csrf)
    assert sale.status_code == 403
    assert sale.json()["error"]["code"] == ErrorCode.LICENSE_READ_ONLY


# ---------------------------------------------------------------------------
# Locked states refuse everything mobile, allowlist included
# ---------------------------------------------------------------------------


_LOCKED_PATHS = [
    ("POST", "/api/v1/auth/mobile/login", {}),
    ("POST", "/api/v1/auth/mobile/refresh", {}),
    ("POST", "/api/v1/auth/mobile/logout", {}),
    ("POST", "/api/v1/auth/mobile/nonce", {}),
    ("POST", "/api/v1/mobile/barcode/lookup", {}),
    ("POST", "/api/v1/mobile/device/reapprove", {}),
    ("POST", "/api/v1/devices/00000000-0000-4000-8000-000000000000/reapprove/start", None),
    ("POST", "/api/v1/mobile/pair/complete", {}),
    ("GET", "/api/v1/mobile/pair/status", None),
]


@pytest.mark.parametrize(("method", "path", "body"), _LOCKED_PATHS)
@pytest.mark.parametrize(
    ("status", "code"),
    [
        (runtime.STATUS_TAMPER, ErrorCode.LICENSE_TAMPER_DETECTED),
        (runtime.STATUS_KEY_LOST, ErrorCode.LICENSE_KEY_LOST),
        (runtime.STATUS_UNLICENSED, ErrorCode.LICENSE_REQUIRED),
    ],
)
async def test_locked_states_refuse_every_mobile_path(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    status: str,
    code: str,
    method: str,
    path: str,
    body: dict | None,
) -> None:
    monkeypatch.setattr(runtime, "get_state", lambda: LicenseRuntimeState(status=status))
    r = await client.request(method, path, json=body)
    assert r.status_code in (403, 423), r.text
    assert r.json()["error"]["code"] == code
