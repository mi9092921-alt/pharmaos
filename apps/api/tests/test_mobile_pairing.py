"""Device pairing lifecycle (plan §5.2) — the only path to a trusted device.

Covered: code minting, idempotent pair/complete, a second status token being
refused, signed status polling, desktop approval, device listing and revoke,
and both rejection codes (E-MOB-008 invalid pairing, E-MOB-002 bad proof).
"""

import base64
import hashlib
import os
import pathlib
import uuid

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec


def _device_key() -> tuple[ec.EllipticCurvePrivateKey, bytes, str]:
    priv = ec.generate_private_key(ec.SECP256R1())
    spki = priv.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return priv, spki, hashlib.sha256(spki).hexdigest()


def _status_token() -> str:
    return base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip("=")


def _sign(priv: ec.EllipticCurvePrivateKey, message: str) -> str:
    raw = priv.sign(message.encode(), ec.ECDSA(hashes.SHA256()))
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


async def _csrf(client: httpx.AsyncClient, seeded_user: dict) -> dict[str, str]:
    r = await client.post(
        "/api/v1/auth/login",
        json={"username": seeded_user["username"], "password": seeded_user["password"]},
    )
    assert r.status_code == 200, r.text
    return {"X-CSRF-Token": r.json()["data"]["csrf_token"]}


async def test_pairing_lifecycle(client: httpx.AsyncClient, seeded_user: dict) -> None:
    csrf = await _csrf(client, seeded_user)
    started = await client.post("/api/v1/devices/pairing/start", headers=csrf)
    assert started.status_code == 200, started.text
    pair_code = started.json()["data"]["pair_code"]

    priv, spki, thumb = _device_key()
    token = _status_token()
    attempt = str(uuid.uuid4())
    body = {
        "pair_code": pair_code,
        "public_key": base64.b64encode(spki).decode(),
        "status_token": token,
        "client_attempt_id": attempt,
        "platform": "android",
        "model": "test",
    }
    first = await client.post("/api/v1/mobile/pair/complete", json=body)
    assert first.status_code == 200, first.text
    pairing_id = first.json()["data"]["pairing_id"]
    assert first.json()["data"]["state"] == "pending"

    # idempotent: the same attempt returns the same pairing, no second device
    again = await client.post("/api/v1/mobile/pair/complete", json=body)
    assert again.status_code == 200
    assert again.json()["data"]["pairing_id"] == pairing_id

    # a DIFFERENT status token for the same attempt is refused, never replaced
    swapped = await client.post(
        "/api/v1/mobile/pair/complete", json={**body, "status_token": _status_token()}
    )
    assert swapped.status_code == 400
    assert swapped.json()["error"]["code"] == "E-MOB-008"

    # signed status poll
    nonce_r = await client.post(
        "/api/v1/auth/mobile/nonce",
        json={"purpose": "pair_status", "key_thumbprint": thumb, "context_id": pairing_id},
    )
    assert nonce_r.status_code == 200, nonce_r.text
    nonce = nonce_r.json()["data"]["nonce"]
    message = f"pair_status|{nonce}|{pairing_id}|{thumb}"
    status = await client.get(
        f"/api/v1/mobile/pair/status?pairing_id={pairing_id}",
        headers={
            "X-Pair-Status-Token": token,
            "X-Device-Key": thumb,
            "X-Nonce": nonce,
            "X-Signature": _sign(priv, message),
        },
    )
    assert status.status_code == 200, status.text
    assert status.json()["data"]["state"] == "pending"

    pending = await client.get("/api/v1/devices/pairing/pending", headers=csrf)
    item = next(i for i in pending.json()["data"]["items"] if i["pairing_id"] == pairing_id)
    assert len(item["verification_code"]) == 6 and item["verification_code"].isdigit()

    approved = await client.post(f"/api/v1/devices/pairing/{pairing_id}/approve", headers=csrf)
    assert approved.status_code == 200, approved.text
    assert approved.json()["data"]["state"] == "approved"

    devices = await client.get("/api/v1/devices", headers=csrf)
    device = next(d for d in devices.json()["data"]["items"] if d["key_thumbprint"] == thumb)
    assert device["state"] == "approved" and device["approved_at"] is not None

    revoked = await client.post(f"/api/v1/devices/{device['device_id']}/revoke", headers=csrf)
    assert revoked.status_code == 200 and revoked.json()["data"]["revoked"] == 1
    devices = await client.get("/api/v1/devices", headers=csrf)
    device = next(d for d in devices.json()["data"]["items"] if d["key_thumbprint"] == thumb)
    assert device["state"] == "revoked"


async def test_bad_signature_and_bad_code_are_refused(
    client: httpx.AsyncClient, seeded_user: dict
) -> None:
    csrf = await _csrf(client, seeded_user)
    started = await client.post("/api/v1/devices/pairing/start", headers=csrf)
    pair_code = started.json()["data"]["pair_code"]

    bad = await client.post(
        "/api/v1/mobile/pair/complete",
        json={
            "pair_code": "AAAAAAAAAAAAAAAAAAAAAAAA",
            "public_key": base64.b64encode(_device_key()[1]).decode(),
            "status_token": _status_token(),
            "client_attempt_id": str(uuid.uuid4()),
        },
    )
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "E-MOB-008"

    priv, spki, thumb = _device_key()
    token = _status_token()
    created = await client.post(
        "/api/v1/mobile/pair/complete",
        json={
            "pair_code": pair_code,
            "public_key": base64.b64encode(spki).decode(),
            "status_token": token,
            "client_attempt_id": str(uuid.uuid4()),
        },
    )
    pairing_id = created.json()["data"]["pairing_id"]
    nonce = (
        await client.post(
            "/api/v1/auth/mobile/nonce",
            json={"purpose": "pair_status", "key_thumbprint": thumb, "context_id": pairing_id},
        )
    ).json()["data"]["nonce"]
    forged = await client.get(
        f"/api/v1/mobile/pair/status?pairing_id={pairing_id}",
        headers={
            "X-Pair-Status-Token": token,
            "X-Device-Key": thumb,
            "X-Nonce": nonce,
            "X-Signature": _sign(priv, "pair_status|wrong|message"),
        },
    )
    assert forged.status_code == 401
    assert forged.json()["error"]["code"] == "E-MOB-002"


async def test_pairing_routes_reject_extra_fields(
    client: httpx.AsyncClient, seeded_user: dict
) -> None:
    csrf = await _csrf(client, seeded_user)
    started = await client.post("/api/v1/devices/pairing/start", headers=csrf)
    pair_code = started.json()["data"]["pair_code"]
    r = await client.post(
        "/api/v1/mobile/pair/complete",
        json={
            "pair_code": pair_code,
            "public_key": base64.b64encode(_device_key()[1]).decode(),
            "status_token": _status_token(),
            "client_attempt_id": str(uuid.uuid4()),
            "branch_id": str(uuid.uuid4()),
        },
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "E-VAL-001"


def _self_signed_root(tmp_path: pathlib.Path) -> pathlib.Path:
    """A throwaway P-256 root, so the QR path is exercised with a real PEM."""
    import datetime as dt

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "PharmaOS Test Root")])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=1))
        .not_valid_after(now + dt.timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    path = pathlib.Path(tmp_path) / "root.pem"
    path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return path


async def test_start_pairing_says_why_there_is_no_qr(
    client: httpx.AsyncClient, seeded_user: dict
) -> None:
    """With no gateway provisioned the desktop must get `qr_ready: false`, not a
    QR pointing at nothing (plan §5.2: the QR carries the root the phone pins)."""
    csrf = await _csrf(client, seeded_user)
    r = await client.post("/api/v1/devices/pairing/start", headers=csrf)
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["qr_ready"] is False
    assert data["qr"] is None
    assert data["pair_code"]  # the manual code path still works


async def test_start_pairing_builds_the_qr_payload_when_configured(
    client: httpx.AsyncClient, seeded_user: dict, tmp_path, monkeypatch
) -> None:
    from cryptography import x509

    from pharmaos_api.config import get_settings

    root = _self_signed_root(tmp_path)
    settings = get_settings()
    monkeypatch.setattr(settings, "mobile_gateway_url", "https://192.168.1.10:8443/")
    monkeypatch.setattr(settings, "mobile_root_cert_path", root)

    csrf = await _csrf(client, seeded_user)
    r = await client.post("/api/v1/devices/pairing/start", headers=csrf)
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["qr_ready"] is True
    qr = data["qr"]
    # the exact key set the desktop UI reads — a rename here must break this test
    assert set(qr) == {"base_url", "root_pem", "spki_sha256", "pair_code"}
    assert qr["pair_code"] == data["pair_code"]
    assert qr["base_url"] == "https://192.168.1.10:8443"  # trailing slash dropped
    assert "BEGIN CERTIFICATE" in qr["root_pem"]
    expected = hashlib.sha256(
        x509.load_pem_x509_certificate(qr["root_pem"].encode())
        .public_key()
        .public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    ).hexdigest()
    assert qr["spki_sha256"] == expected


async def test_pending_list_carries_every_field_the_desktop_shows(
    client: httpx.AsyncClient, seeded_user: dict
) -> None:
    """The approval screen reads these keys and the 6-digit code; pin them."""
    csrf = await _csrf(client, seeded_user)
    pair_code = (await client.post("/api/v1/devices/pairing/start", headers=csrf)).json()["data"][
        "pair_code"
    ]
    priv, spki, thumb = _device_key()
    token = _status_token()
    body = {
        "pair_code": pair_code,
        "public_key": base64.b64encode(spki).decode(),
        "status_token": token,
        "client_attempt_id": str(uuid.uuid4()),
        "platform": "android",
        "model": "Pixel test",
    }
    pairing_id = (await client.post("/api/v1/mobile/pair/complete", json=body)).json()["data"][
        "pairing_id"
    ]
    items = (await client.get("/api/v1/devices/pairing/pending", headers=csrf)).json()["data"][
        "items"
    ]
    mine = next(i for i in items if i["pairing_id"] == pairing_id)
    assert set(mine) == {
        "pairing_id",
        "key_thumbprint",
        "platform",
        "model",
        "created_at",
        "expires_at",
        "verification_code",
    }
    assert mine["key_thumbprint"] == thumb
    assert mine["model"] == "Pixel test"
    assert len(mine["verification_code"]) == 6 and mine["verification_code"].isdigit()
