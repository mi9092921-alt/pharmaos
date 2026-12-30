"""Pairing and re-approval guards found in the branch review."""

import base64
import uuid

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from tests.test_mobile_pairing import _csrf, _device_key, _status_token
from tests.test_mobile_reapproval import _nonce, _sign, parked

__all__ = ["parked"]  # the fixture is used by name below


async def _pair(client: httpx.AsyncClient, csrf: dict[str, str], spki: bytes) -> str:
    code = (await client.post("/api/v1/devices/pairing/start", headers=csrf)).json()["data"][
        "pair_code"
    ]
    r = await client.post(
        "/api/v1/mobile/pair/complete",
        json={
            "pair_code": code,
            "public_key": base64.b64encode(spki).decode(),
            "status_token": _status_token(),
            "client_attempt_id": str(uuid.uuid4()),
            "platform": "android",
            "model": "test",
        },
    )
    assert r.status_code == 200, r.text
    return str(r.json()["data"]["pairing_id"])


async def test_five_wrong_guesses_burn_the_reapproval_code(
    client: httpx.AsyncClient, seeded_user: dict, parked: dict
) -> None:
    csrf = await _csrf(client, seeded_user)
    real = (
        await client.post(f"/api/v1/devices/{parked['id']}/reapprove/start", headers=csrf)
    ).json()["data"]["code"]
    wrong = [c for c in (f"{n:06d}" for n in range(10)) if c != real][:5]
    statuses = []
    for code in [*wrong, real]:
        nonce = await _nonce(client, str(parked["thumb"]))
        r = await client.post(
            "/api/v1/mobile/device/reapprove",
            json={
                "device_id": str(parked["id"]),
                "code": code,
                "nonce": nonce,
                "signature": _sign(parked["key"], nonce),
            },
        )
        statuses.append(r.status_code)
    assert statuses == [400] * 6


async def test_an_expired_request_cannot_be_approved(
    client: httpx.AsyncClient, db_session: AsyncSession, seeded_user: dict
) -> None:
    csrf = await _csrf(client, seeded_user)
    pairing_id = await _pair(client, csrf, _device_key()[1])
    await db_session.execute(
        text(
            "UPDATE mobile_pairing_requests SET expires_at = NOW() - interval '1 minute' "
            "WHERE id = :p"
        ),
        {"p": pairing_id},
    )
    await db_session.commit()
    r = await client.post(f"/api/v1/devices/pairing/{pairing_id}/approve", headers=csrf)
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "E-MOB-008"


async def test_a_revoked_key_can_pair_again_and_old_requests_disappear(
    client: httpx.AsyncClient, seeded_user: dict
) -> None:
    csrf = await _csrf(client, seeded_user)
    _, spki, thumb = _device_key()
    first = await _pair(client, csrf, spki)
    second = await _pair(client, csrf, spki)
    pending = (await client.get("/api/v1/devices/pairing/pending", headers=csrf)).json()
    ids = {i["pairing_id"] for i in pending["data"]["items"]}
    assert second in ids and first not in ids

    await client.post(f"/api/v1/devices/pairing/{second}/approve", headers=csrf)
    devices = (await client.get("/api/v1/devices", headers=csrf)).json()["data"]["items"]
    device_id = next(d["device_id"] for d in devices if d["key_thumbprint"] == thumb)
    await client.post(f"/api/v1/devices/{device_id}/revoke", headers=csrf)

    third = await _pair(client, csrf, spki)
    r = await client.post(f"/api/v1/devices/pairing/{third}/approve", headers=csrf)
    assert r.status_code == 200, r.text
