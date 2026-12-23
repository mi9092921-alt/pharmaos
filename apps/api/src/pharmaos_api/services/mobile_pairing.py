"""Device pairing + device administration (plan Rev 5.9 §5.2, §5.3).

Two proofs make a device trusted: the device key (ECDSA P-256, public half
stored as SPKI DER) and a human decision on the desktop. Nothing secret is
stored — pairing codes, status tokens and nonces are hashed, and the audit
trail records outcomes, never tokens.
"""

import base64
import datetime as dt
import hashlib
import secrets
import uuid
from pathlib import Path
from typing import Any

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.config import get_settings
from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.services import mobile_limits

PAIR_CODE_TTL = dt.timedelta(minutes=5)
STATUS_TOKEN_TTL = dt.timedelta(minutes=30)
NONCE_TTL = dt.timedelta(seconds=120)
NONCE_MAX_USES = 40  # pair_status polls every 3s inside its 120s window
_STATUS_TOKEN_RE = __import__("re").compile(r"^[A-Za-z0-9_-]{43}$")


def sha256_hex(value: bytes | str) -> str:
    data = value.encode("utf-8") if isinstance(value, str) else value
    return hashlib.sha256(data).hexdigest()


def thumbprint_of(spki_der: bytes) -> str:
    return sha256_hex(spki_der)


def verification_code(pairing_id: uuid.UUID, thumbprint: str) -> str:
    """The 6-digit code the desktop shows and the phone must match (SAS).

    Derived, not stored: both sides can compute it from the pairing id and the
    key thumbprint, so no extra secret exists to leak.
    """
    digest = hashlib.sha256(f"{pairing_id}:{thumbprint}".encode()).hexdigest()
    return f"{int(digest[:8], 16) % 1_000_000:06d}"


def _public_key(spki_der: bytes) -> Any:
    try:
        key = serialization.load_der_public_key(spki_der)
    except Exception:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422) from None
    if not isinstance(key, ec.EllipticCurvePublicKey):
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422)
    if not isinstance(key.curve, ec.SECP256R1):
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422)
    return key


def verify_signature(spki_der: bytes, message: str, signature_b64: str) -> bool:
    try:
        raw = base64.urlsafe_b64decode(signature_b64 + "=" * (-len(signature_b64) % 4))
        _public_key(spki_der).verify(raw, message.encode("utf-8"), ec.ECDSA(hashes.SHA256()))
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False


async def audit(
    session: AsyncSession,
    event_type: str,
    *,
    result: str = "ok",
    actor_user_id: uuid.UUID | None = None,
    device_id: uuid.UUID | None = None,
    pairing_id: uuid.UUID | None = None,
    detail: dict[str, Any] | None = None,
) -> None:
    """Write an audit row. `detail` must never carry a token, nonce or signature."""
    await session.execute(
        text(
            "INSERT INTO mobile_audit_events (event_type, actor_user_id, device_id, "
            "pairing_id, result, detail) VALUES (:e, :a, :d, :p, :r, CAST(:j AS jsonb))"
        ).bindparams(
            e=event_type,
            a=actor_user_id,
            d=device_id,
            p=pairing_id,
            r=result,
            j=__import__("json").dumps(detail or {}),
        )
    )


def pairing_qr_context() -> dict[str, Any] | None:
    """What the desktop QR must carry, or None when the gateway is not provisioned.

    The phone pins the root it is given and refuses any other chain (§5.2), so the
    root travels in the QR together with its SPKI fingerprint. Nothing here is a
    secret — a root certificate is public by design — and the fingerprint is what
    lets the phone reject a swapped root before it dials.
    """
    s = get_settings()
    if not s.mobile_gateway_url or s.mobile_root_cert_path is None:
        return None
    path = Path(s.mobile_root_cert_path)
    if not path.is_file():
        return None
    try:
        pem = path.read_text(encoding="utf-8")
        cert = x509.load_pem_x509_certificate(pem.encode("utf-8"))
    except (OSError, ValueError):
        return None
    spki = cert.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return {
        "base_url": s.mobile_gateway_url.rstrip("/"),
        "root_pem": pem,
        "spki_sha256": hashlib.sha256(spki).hexdigest(),
    }


async def start_pairing(session: AsyncSession, user_id: uuid.UUID) -> dict[str, Any]:
    """Desktop: mint a 128-bit pairing code. One live request per user."""
    await session.execute(
        text(
            "UPDATE mobile_pairing_requests SET state = 'expired' "
            "WHERE created_by_user_id = :u AND state = 'pending' AND consumed_at IS NULL"
        ),
        {"u": user_id},
    )
    code = base64.b32encode(secrets.token_bytes(16)).decode("ascii").rstrip("=")
    expires_at = dt.datetime.now(dt.UTC) + PAIR_CODE_TTL
    await session.execute(
        text(
            "INSERT INTO mobile_pairing_requests (created_by_user_id, pair_code_hash, "
            "device_public_key, key_thumbprint, state, expires_at) VALUES "
            "(:u, :h, ''::bytea, 'pending', 'pending', :e)"
        ).bindparams(u=user_id, h=sha256_hex(code), e=expires_at)
    )
    await audit(session, "pair_start", actor_user_id=user_id)
    await session.commit()
    context = pairing_qr_context()
    # One JSON object for the phone to parse: where to connect, the code, and the
    # root it must pin. The code belongs in the QR — typing it is the fallback.
    qr = {**context, "pair_code": code} if context is not None else None
    return {
        "pair_code": code,
        "expires_at": expires_at.isoformat(),
        "qr": qr,
        # The desktop must say why there is no QR instead of showing a broken one.
        "qr_ready": qr is not None,
    }


async def complete_pairing(
    session: AsyncSession,
    *,
    pair_code: str,
    public_key_b64: str,
    status_token: str,
    client_attempt_id: uuid.UUID,
    platform: str | None,
    model: str | None,
) -> dict[str, Any]:
    """Phone: register the device as `pending` against a live pairing code.

    Idempotent on (pair_code_hash, key_thumbprint, status_token_hash,
    client_attempt_id): a lost response returns the same pairing_id, and a
    DIFFERENT status token for the same request is refused (E-MOB-008), never
    silently replaced.
    """
    if not _STATUS_TOKEN_RE.match(status_token):
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422)
    try:
        spki = base64.b64decode(public_key_b64, validate=True)
    except (ValueError, TypeError):
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422) from None
    _public_key(spki)  # rejects non-P-256 / malformed keys early
    thumbprint = thumbprint_of(spki)
    code_hash = sha256_hex(pair_code)
    token_hash = sha256_hex(status_token)

    existing = (
        (
            await session.execute(
                text(
                    "SELECT id, status_token_hash, state FROM mobile_pairing_requests "
                    "WHERE pair_code_hash = :c AND key_thumbprint = :t "
                    "AND client_attempt_id = :a LIMIT 1"
                ),
                {"c": code_hash, "t": thumbprint, "a": client_attempt_id},
            )
        )
        .mappings()
        .one_or_none()
    )
    if existing is not None:
        if existing["status_token_hash"] != token_hash:
            raise ApiError(ErrorCode.MOB_PAIRING_INVALID, 400)
        return {"pairing_id": str(existing["id"]), "state": existing["state"]}

    row = (
        await session.execute(
            text(
                "UPDATE mobile_pairing_requests SET device_public_key = :pk, "
                "key_thumbprint = :t, platform = :pl, model = :mo, "
                "status_token_hash = :st, status_token_expires_at = :se, "
                "client_attempt_id = :a, consumed_at = NOW() "
                "WHERE pair_code_hash = :c AND state = 'pending' "
                "AND consumed_at IS NULL AND expires_at > NOW() "
                "RETURNING id"
            ).bindparams(
                pk=spki,
                t=thumbprint,
                pl=platform,
                mo=model,
                st=token_hash,
                se=dt.datetime.now(dt.UTC) + STATUS_TOKEN_TTL,
                a=client_attempt_id,
                c=code_hash,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        await audit(session, "pair_complete", result="denied", detail={"reason": "invalid_code"})
        await session.commit()
        raise ApiError(ErrorCode.MOB_PAIRING_INVALID, 400)

    # One live row per device key: retire a revoked or never-approved one.
    await session.execute(
        text(
            "UPDATE mobile_devices SET is_deleted = TRUE "
            "WHERE key_thumbprint = :t AND NOT is_deleted AND state IN ('revoked', 'pending')"
        ),
        {"t": thumbprint},
    )
    still_live = (
        await session.execute(
            text("SELECT 1 FROM mobile_devices WHERE key_thumbprint = :t AND NOT is_deleted"),
            {"t": thumbprint},
        )
    ).first()
    if still_live is not None:
        await session.rollback()
        raise ApiError(ErrorCode.MOB_PAIRING_INVALID, 400)
    # Its older requests can no longer be approved, so stop offering them.
    await session.execute(
        text(
            "UPDATE mobile_pairing_requests SET state = 'expired' "
            "WHERE state = 'pending' AND key_thumbprint = :t AND id <> :p"
        ),
        {"t": thumbprint, "p": row},
    )
    device_id = (
        await session.execute(
            text(
                "INSERT INTO mobile_devices (public_key, key_thumbprint, state, platform, model) "
                "VALUES (:pk, :t, 'pending', :pl, :mo) RETURNING id"
            ).bindparams(pk=spki, t=thumbprint, pl=platform, mo=model)
        )
    ).scalar_one()
    await session.execute(
        text("UPDATE mobile_pairing_requests SET device_id = :d WHERE id = :p"),
        {"d": device_id, "p": row},
    )
    await audit(session, "pair_complete", pairing_id=row, device_id=device_id)
    await session.commit()
    return {"pairing_id": str(row), "state": "pending"}


async def pair_status(
    session: AsyncSession,
    *,
    pairing_id: uuid.UUID,
    status_token: str,
    thumbprint: str,
    nonce: str,
    signature: str,
) -> dict[str, Any]:
    """Phone: poll the request state. Signed by the device key; no secrets returned."""
    nonce_row = (
        (
            await session.execute(
                text(
                    "SELECT nonce_hash, purpose, context_id, expires_at, uses, max_uses "
                    "FROM auth_nonces WHERE nonce_hash = :h"
                ),
                {"h": sha256_hex(nonce)},
            )
        )
        .mappings()
        .one_or_none()
    )
    if (
        nonce_row is None
        or nonce_row["purpose"] != "pair_status"
        or nonce_row["context_id"] != str(pairing_id)
        or nonce_row["expires_at"] < dt.datetime.now(dt.UTC)
        or nonce_row["uses"] >= nonce_row["max_uses"]
    ):
        raise ApiError(ErrorCode.MOB_PROOF_REJECTED, 401)

    request = (
        (
            await session.execute(
                text(
                    "SELECT id, state, key_thumbprint, device_public_key, status_token_hash, "
                    "status_token_expires_at FROM mobile_pairing_requests WHERE id = :p"
                ),
                {"p": pairing_id},
            )
        )
        .mappings()
        .one_or_none()
    )
    if request is None or request["status_token_hash"] != sha256_hex(status_token):
        raise ApiError(ErrorCode.MOB_PAIRING_INVALID, 400)
    if request["key_thumbprint"] != thumbprint:
        raise ApiError(ErrorCode.MOB_PROOF_REJECTED, 401)

    message = f"pair_status|{nonce}|{pairing_id}|{thumbprint}"
    if not verify_signature(bytes(request["device_public_key"]), message, signature):
        raise ApiError(ErrorCode.MOB_PROOF_REJECTED, 401)

    await session.execute(
        text("UPDATE auth_nonces SET uses = uses + 1 WHERE nonce_hash = :h"),
        {"h": sha256_hex(nonce)},
    )
    await session.commit()
    expires = request["status_token_expires_at"]
    state = request["state"]
    if expires is not None and expires < dt.datetime.now(dt.UTC) and state == "pending":
        state = "expired"
    return {"pairing_id": str(pairing_id), "state": state}


async def issue_nonce(
    session: AsyncSession, *, purpose: str, thumbprint: str, context_id: str
) -> str:
    nonce = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")
    uses = NONCE_MAX_USES if purpose == "pair_status" else 1
    await session.execute(
        text(
            "INSERT INTO auth_nonces (nonce_hash, key_thumbprint, purpose, context_id, "
            "expires_at, max_uses) VALUES (:h, :t, :p, :c, :e, :m)"
        ).bindparams(
            h=sha256_hex(nonce),
            t=thumbprint,
            p=purpose,
            c=context_id,
            e=dt.datetime.now(dt.UTC) + NONCE_TTL,
            m=uses,
        )
    )
    await session.commit()
    return nonce


async def pending_requests(session: AsyncSession) -> list[dict[str, Any]]:
    rows = (
        (
            await session.execute(
                text(
                    "SELECT id, key_thumbprint, platform, model, created_at, expires_at "
                    "FROM mobile_pairing_requests WHERE state = 'pending' "
                    "AND consumed_at IS NOT NULL AND expires_at > NOW() "
                    "ORDER BY created_at, id"
                )
            )
        )
        .mappings()
        .all()
    )
    return [
        {
            "pairing_id": str(r["id"]),
            "key_thumbprint": r["key_thumbprint"],
            "platform": r["platform"],
            "model": r["model"],
            "created_at": r["created_at"].isoformat(),
            "expires_at": r["expires_at"].isoformat(),
            "verification_code": verification_code(r["id"], r["key_thumbprint"]),
        }
        for r in rows
    ]


async def decide(
    session: AsyncSession, *, pairing_id: uuid.UUID, actor_id: uuid.UUID, approve: bool
) -> dict[str, Any]:
    request = (
        (
            await session.execute(
                text(
                    "SELECT r.id, r.state, r.device_id FROM mobile_pairing_requests r "
                    "JOIN mobile_devices d ON d.id = r.device_id "
                    "WHERE r.id = :p AND r.consumed_at IS NOT NULL AND r.expires_at > NOW() "
                    "AND d.state = 'pending' AND NOT d.is_deleted FOR UPDATE"
                ),
                {"p": pairing_id},
            )
        )
        .mappings()
        .one_or_none()
    )
    if request is None or request["state"] != "pending":
        raise ApiError(ErrorCode.MOB_PAIRING_INVALID, 400)
    new_state = "approved" if approve else "rejected"
    await session.execute(
        text(
            "UPDATE mobile_pairing_requests SET state = :s, decided_by = :a, decided_at = NOW() "
            "WHERE id = :p"
        ),
        {"s": new_state, "a": actor_id, "p": pairing_id},
    )
    if request["device_id"] is not None:
        # Two explicit statements: one bind parameter used both as a value and in
        # a CASE comparison makes asyncpg deduce two types for it.
        if approve:
            await session.execute(
                text(
                    "UPDATE mobile_devices SET state = 'approved', approved_by = :a, "
                    "approved_at = NOW() WHERE id = :d"
                ),
                {"a": actor_id, "d": request["device_id"]},
            )
        else:
            await session.execute(
                text(
                    "UPDATE mobile_devices SET state = 'revoked', revoked_at = NOW() "
                    "WHERE id = :d"
                ),
                {"d": request["device_id"]},
            )
    await audit(
        session,
        "pair_approve" if approve else "pair_reject",
        actor_user_id=actor_id,
        device_id=request["device_id"],
        pairing_id=pairing_id,
    )
    await session.commit()
    return {"pairing_id": str(pairing_id), "state": new_state}


async def list_devices(session: AsyncSession) -> list[dict[str, Any]]:
    rows = (
        (
            await session.execute(
                text(
                    "SELECT d.id, d.label, d.platform, d.model, d.key_thumbprint, d.state, "
                    "d.approved_at, d.last_seen_at, d.revoked_at, u.username AS approved_by "
                    "FROM mobile_devices d LEFT JOIN users u ON u.id = d.approved_by "
                    "WHERE NOT d.is_deleted ORDER BY d.created_at DESC, d.id"
                )
            )
        )
        .mappings()
        .all()
    )
    return [
        {
            "device_id": str(r["id"]),
            "label": r["label"],
            "platform": r["platform"],
            "model": r["model"],
            "key_thumbprint": r["key_thumbprint"],
            "state": r["state"],
            "approved_at": r["approved_at"].isoformat() if r["approved_at"] else None,
            "approved_by": r["approved_by"],
            "last_seen_at": r["last_seen_at"].isoformat() if r["last_seen_at"] else None,
            "revoked_at": r["revoked_at"].isoformat() if r["revoked_at"] else None,
        }
        for r in rows
    ]


async def revoke_device(
    session: AsyncSession, *, device_id: uuid.UUID, actor_id: uuid.UUID, all_devices: bool = False
) -> int:
    """Revoke one device (or every device) and cut its live sessions immediately."""
    # Two fixed statements, never one built by concatenation: the SQL text must
    # be a constant a reviewer can read (tests/test_hardening_m8.py).
    if all_devices:
        statement = text(
            "UPDATE mobile_devices SET state = 'revoked', revoked_at = NOW() "
            "WHERE state <> 'revoked' AND NOT is_deleted RETURNING id"
        )
        revoked = (await session.execute(statement)).scalars().all()
    else:
        statement = text(
            "UPDATE mobile_devices SET state = 'revoked', revoked_at = NOW() "
            "WHERE state <> 'revoked' AND NOT is_deleted AND id = :d RETURNING id"
        )
        revoked = (await session.execute(statement, {"d": device_id})).scalars().all()
    if revoked:
        await session.execute(
            text(
                "UPDATE device_sessions SET state = 'revoked', revoked_at = NOW() "
                "WHERE device_id = ANY(:ids) AND state <> 'revoked'"
            ),
            {"ids": list(revoked)},
        )
    await audit(
        session,
        "device_revoke_all" if all_devices else "device_revoke",
        actor_user_id=actor_id,
        device_id=None if all_devices else device_id,
        detail={"revoked": len(revoked)},
    )
    await session.commit()
    return len(revoked)


# --- Re-approval after a backup restore (plan §5.4, §5.7, M1) -----------------
#
# A restore brings back `mobile_devices.state` as it was when the backup was
# taken, so a device revoked after that date would silently come back approved.
# `post_restore_review` therefore parks every device in `pending_reapproval`.
# Getting out of that state is a two-sided decision, never automatic:
#   desktop `reapprove/start` -> a 6-digit code the manager reads out
#   phone   `device/reapprove` -> device signature + that code
# The code is stored hashed, single-use, and expires in ten minutes.

REAPPROVE_TTL = dt.timedelta(minutes=10)


def _six_digit_code() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


async def start_reapproval(
    session: AsyncSession, *, device_id: uuid.UUID, actor_id: uuid.UUID
) -> dict[str, Any]:
    """Desktop: mint the code the phone must echo back. One live code per device."""
    device = (
        (
            await session.execute(
                text("SELECT id, state FROM mobile_devices WHERE id = :d AND NOT is_deleted"),
                {"d": device_id},
            )
        )
        .mappings()
        .one_or_none()
    )
    if device is None:
        raise ApiError(ErrorCode.NOT_FOUND, 404)
    if device["state"] == "revoked":
        raise ApiError(ErrorCode.MOB_DEVICE_REVOKED, 403)
    if device["state"] != "pending_reapproval":
        raise ApiError(ErrorCode.MOB_DEVICE_NOT_APPROVED, 403)
    code = _six_digit_code()
    expires_at = dt.datetime.now(dt.UTC) + REAPPROVE_TTL
    await session.execute(
        text(
            "UPDATE mobile_devices SET reapprove_code_hash = :h, reapprove_expires_at = :e "
            "WHERE id = :d"
        ),
        {"h": sha256_hex(code), "e": expires_at, "d": device_id},
    )
    await audit(
        session,
        "device_reapprove",
        actor_user_id=actor_id,
        device_id=device_id,
        detail={"step": "code_issued"},
    )
    await session.commit()
    return {"device_id": str(device_id), "code": code, "expires_at": expires_at.isoformat()}


async def confirm_reapproval(
    session: AsyncSession, *, device_id: uuid.UUID, code: str, nonce: str, signature: str
) -> dict[str, Any]:
    """Phone: prove the key and the code the manager read out."""
    device = (
        (
            await session.execute(
                text(
                    "SELECT id, public_key, key_thumbprint, state, reapprove_code_hash, "
                    "reapprove_expires_at FROM mobile_devices WHERE id = :d AND NOT is_deleted"
                ),
                {"d": device_id},
            )
        )
        .mappings()
        .one_or_none()
    )
    if device is None:
        raise ApiError(ErrorCode.MOB_DEVICE_NOT_APPROVED, 403)
    if device["state"] == "revoked":
        raise ApiError(ErrorCode.MOB_DEVICE_REVOKED, 403)
    if device["state"] != "pending_reapproval":
        raise ApiError(ErrorCode.MOB_DEVICE_NOT_APPROVED, 403)
    await consume_nonce(
        session, nonce=nonce, purpose="reapprove", thumbprint=device["key_thumbprint"]
    )
    if not verify_signature(device["public_key"], nonce, signature):
        raise ApiError(ErrorCode.MOB_PROOF_REJECTED, 401)
    stored = device["reapprove_code_hash"]
    expires_at = device["reapprove_expires_at"]
    if (
        stored is None
        or expires_at is None
        or expires_at <= dt.datetime.now(dt.UTC)
        or sha256_hex(code) != stored
    ):
        await audit(
            session,
            "device_reapprove",
            result="denied",
            device_id=device_id,
            detail={"step": "confirm", "reason": "code"},
        )
        # Burn the CODE after five wrong guesses, whatever digits were guessed.
        key = mobile_limits.bucket("reapprove_code", str(device_id), stored or "")
        if stored is not None and mobile_limits.code_attempts("reapprove_code", key) >= 5:
            await session.execute(
                text("UPDATE mobile_devices SET reapprove_code_hash = NULL WHERE id = :d"),
                {"d": device_id},
            )
        await session.commit()
        raise ApiError(ErrorCode.MOB_REAPPROVAL_CODE_INVALID, 400)
    await session.execute(
        text(
            "UPDATE mobile_devices SET state = 'approved', approved_at = NOW(), "
            "reapprove_code_hash = NULL, reapprove_expires_at = NULL WHERE id = :d"
        ),
        {"d": device_id},
    )
    await audit(session, "device_reapprove", device_id=device_id, detail={"step": "confirmed"})
    await session.commit()
    return {"device_id": str(device_id), "state": "approved"}


async def consume_nonce(
    session: AsyncSession, *, nonce: str, purpose: str, thumbprint: str
) -> None:
    """Single-use proof: the nonce must exist, be unexpired, unused and bound to
    this device key. Consumed here so a replayed request cannot reuse it."""
    row = (
        (
            await session.execute(
                text(
                    "UPDATE auth_nonces SET uses = uses + 1, consumed_at = NOW() "
                    "WHERE nonce_hash = :h AND purpose = :p AND key_thumbprint = :t "
                    "AND expires_at > NOW() AND uses < max_uses "
                    "RETURNING nonce_hash"
                ).bindparams(h=sha256_hex(nonce), p=purpose, t=thumbprint)
            )
        )
        .scalars()
        .first()
    )
    if row is None:
        raise ApiError(ErrorCode.MOB_PROOF_REJECTED, 401)
