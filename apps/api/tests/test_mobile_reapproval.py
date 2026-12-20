"""Re-approval after a backup restore (plan §5.4, §5.7, M1).

The transition is two-sided on purpose: a restore brings `mobile_devices.state`
back as it was, so a device revoked after the backup date would otherwise return
approved. Every device is parked in `pending_reapproval`; getting out needs the
desktop to mint six digits AND the phone to prove its key with them.
"""

import base64
import hashlib

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


def _key() -> tuple[ec.EllipticCurvePrivateKey, bytes, str]:
    priv = ec.generate_private_key(ec.SECP256R1())
    spki = priv.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return priv, spki, hashlib.sha256(spki).hexdigest()


def _sign(priv: ec.EllipticCurvePrivateKey, message: str) -> str:
    return (
        base64.urlsafe_b64encode(priv.sign(message.encode(), ec.ECDSA(hashes.SHA256())))
        .decode()
        .rstrip("=")
    )


async def _csrf(client: httpx.AsyncClient, seeded_user: dict) -> dict[str, str]:
    r = await client.post(
        "/api/v1/auth/login",
        json={"username": seeded_user["username"], "password": seeded_user["password"]},
    )
    assert r.status_code == 200, r.text
    return {"X-CSRF-Token": r.json()["data"]["csrf_token"]}


@pytest.fixture
async def parked(db_session: AsyncSession) -> dict[str, object]:
    """A device in exactly the state a restore leaves it in."""
    priv, spki, thumb = _key()
    device_id = (
        await db_session.execute(
            text(
                "INSERT INTO mobile_devices (public_key, key_thumbprint, state, platform, model) "
                "VALUES (:k, :t, 'pending_reapproval', 'android', 'Pixel parked') RETURNING id"
            ).bindparams(k=spki, t=thumb)
        )
    ).scalar_one()
    await db_session.commit()
    return {"id": device_id, "key": priv, "thumb": thumb}


async def _nonce(client: httpx.AsyncClient, thumb: str) -> str:
    r = await client.post(
        "/api/v1/auth/mobile/nonce",
        json={"purpose": "reapprove", "key_thumbprint": thumb, "context_id": "reapprove"},
    )
    assert r.status_code == 200, r.text
    return str(r.json()["data"]["nonce"])


async def test_desktop_issues_six_digits_for_a_parked_device(
    client: httpx.AsyncClient, seeded_user: dict, parked: dict
) -> None:
    csrf = await _csrf(client, seeded_user)
    r = await client.post(f"/api/v1/devices/{parked['id']}/reapprove/start", headers=csrf)
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert len(data["code"]) == 6 and data["code"].isdigit()
    assert data["device_id"] == str(parked["id"])


async def test_desktop_refuses_a_device_that_is_not_parked(
    client: httpx.AsyncClient, db_session: AsyncSession, seeded_user: dict, parked: dict
) -> None:
    await db_session.execute(
        text("UPDATE mobile_devices SET state = 'approved' WHERE id = :d").bindparams(
            d=parked["id"]
        )
    )
    await db_session.commit()
    csrf = await _csrf(client, seeded_user)
    r = await client.post(f"/api/v1/devices/{parked['id']}/reapprove/start", headers=csrf)
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "E-MOB-003"


async def test_phone_confirms_with_the_code_and_becomes_approved(
    client: httpx.AsyncClient, db_session: AsyncSession, seeded_user: dict, parked: dict
) -> None:
    csrf = await _csrf(client, seeded_user)
    code = (
        await client.post(f"/api/v1/devices/{parked['id']}/reapprove/start", headers=csrf)
    ).json()["data"]["code"]
    nonce = await _nonce(client, str(parked["thumb"]))
    r = await client.post(
        "/api/v1/mobile/device/reapprove",
        json={
            "device_id": str(parked["id"]),
            "code": code,
            "nonce": nonce,
            "signature": _sign(parked["key"], nonce),  # type: ignore[arg-type]
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["state"] == "approved"
    state = (
        await db_session.execute(
            text("SELECT state, reapprove_code_hash FROM mobile_devices WHERE id = :d"),
            {"d": parked["id"]},
        )
    ).one()
    assert state[0] == "approved"
    assert state[1] is None  # the code is consumed, not left on the row
    events = (
        (
            await db_session.execute(
                text(
                    "SELECT detail->>'step' FROM mobile_audit_events "
                    "WHERE device_id = :d AND event_type = 'device_reapprove' ORDER BY ts"
                ),
                {"d": parked["id"]},
            )
        )
        .scalars()
        .all()
    )
    assert events == ["code_issued", "confirmed"]


async def test_wrong_code_is_e_mob_010_and_leaves_the_device_parked(
    client: httpx.AsyncClient, db_session: AsyncSession, seeded_user: dict, parked: dict
) -> None:
    csrf = await _csrf(client, seeded_user)
    real = (
        await client.post(f"/api/v1/devices/{parked['id']}/reapprove/start", headers=csrf)
    ).json()["data"]["code"]
    wrong = "000000" if real != "000000" else "111111"
    nonce = await _nonce(client, str(parked["thumb"]))
    r = await client.post(
        "/api/v1/mobile/device/reapprove",
        json={
            "device_id": str(parked["id"]),
            "code": wrong,
            "nonce": nonce,
            "signature": _sign(parked["key"], nonce),  # type: ignore[arg-type]
        },
    )
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "E-MOB-010"
    state = (
        await db_session.execute(
            text("SELECT state FROM mobile_devices WHERE id = :d"), {"d": parked["id"]}
        )
    ).scalar_one()
    assert state == "pending_reapproval"


async def test_expired_code_is_refused(
    client: httpx.AsyncClient, db_session: AsyncSession, seeded_user: dict, parked: dict
) -> None:
    csrf = await _csrf(client, seeded_user)
    code = (
        await client.post(f"/api/v1/devices/{parked['id']}/reapprove/start", headers=csrf)
    ).json()["data"]["code"]
    await db_session.execute(
        text(
            "UPDATE mobile_devices SET reapprove_expires_at = NOW() - interval '1 minute' "
            "WHERE id = :d"
        ),
        {"d": parked["id"]},
    )
    await db_session.commit()
    nonce = await _nonce(client, str(parked["thumb"]))
    r = await client.post(
        "/api/v1/mobile/device/reapprove",
        json={
            "device_id": str(parked["id"]),
            "code": code,
            "nonce": nonce,
            "signature": _sign(parked["key"], nonce),  # type: ignore[arg-type]
        },
    )
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "E-MOB-010"


async def test_bad_signature_is_refused_before_the_code_is_even_checked(
    client: httpx.AsyncClient, seeded_user: dict, parked: dict
) -> None:
    csrf = await _csrf(client, seeded_user)
    code = (
        await client.post(f"/api/v1/devices/{parked['id']}/reapprove/start", headers=csrf)
    ).json()["data"]["code"]
    other, _spki, _thumb = _key()
    nonce = await _nonce(client, str(parked["thumb"]))
    r = await client.post(
        "/api/v1/mobile/device/reapprove",
        json={
            "device_id": str(parked["id"]),
            "code": code,
            "nonce": nonce,
            "signature": _sign(other, nonce),
        },
    )
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "E-MOB-002"


async def test_restore_parks_every_device_and_the_full_path_recovers(
    client: httpx.AsyncClient, db_session: AsyncSession, seeded_user: dict, parked: dict
) -> None:
    """The reason this flow exists: after a restore a revoked device must not slip
    back in, and a parked one must recover without re-pairing."""
    from pharmaos_api.services import mobile_auth

    counts = await mobile_auth.post_restore_review(db_session)
    assert counts["devices"] >= 1
    state = (
        await db_session.execute(
            text("SELECT state FROM mobile_devices WHERE id = :d"), {"d": parked["id"]}
        )
    ).scalar_one()
    assert state == "pending_reapproval"

    csrf = await _csrf(client, seeded_user)
    code = (
        await client.post(f"/api/v1/devices/{parked['id']}/reapprove/start", headers=csrf)
    ).json()["data"]["code"]
    nonce = await _nonce(client, str(parked["thumb"]))
    r = await client.post(
        "/api/v1/mobile/device/reapprove",
        json={
            "device_id": str(parked["id"]),
            "code": code,
            "nonce": nonce,
            "signature": _sign(parked["key"], nonce),  # type: ignore[arg-type]
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["state"] == "approved"
