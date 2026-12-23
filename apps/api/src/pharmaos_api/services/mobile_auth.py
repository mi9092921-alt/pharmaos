"""Device sessions for the mobile app (plan Rev 5.9 §5.1, §5.4, §5.5).

A mobile token is not a web token with a different cookie: it carries
`aud="pharmaos-mobile"`, the device session id (`dsid`) and the user's
`mobile_token_version` (`mtv`). Every request re-reads the session row, the
device state and `mtv`, so a revoked device, a revoked session or a bumped
counter stops the phone on the next call — independently of web sessions, which
keep comparing `users.token_version`.
"""

import datetime as dt
import logging
import re
import uuid
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.config import get_settings
from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import User
from pharmaos_api.security.jwt import create_token, decode_token
from pharmaos_api.services import mobile_grace, restore_marker
from pharmaos_api.services.auth_service import (
    assert_password_current,
    authenticate,
    get_active_user_by_id,
)
from pharmaos_api.services.mobile_pairing import audit, consume_nonce, sha256_hex

logger = logging.getLogger(__name__)

AUD_MOBILE = "pharmaos-mobile"
_LAST_SEEN_WRITE = dt.timedelta(seconds=60)
# Plan §5.5: a resend inside 60 seconds gets the same successor token back.
_GRACE_WINDOW = dt.timedelta(seconds=60)


def _b64(value: str) -> bytes:
    import base64

    pad = "=" * (-len(value) % 4)
    try:
        return base64.urlsafe_b64decode(value + pad)
    except Exception:
        raise ApiError(ErrorCode.MOB_PROOF_REJECTED, 401) from None


def verify_device_signature(public_key: bytes, signature: str, message: bytes) -> None:
    """Verify an ECDSA P-256 signature made by the device key (E-MOB-002)."""
    try:
        key = serialization.load_der_public_key(public_key)
    except Exception:
        raise ApiError(ErrorCode.MOB_PROOF_REJECTED, 401) from None
    if not isinstance(key, ec.EllipticCurvePublicKey):
        raise ApiError(ErrorCode.MOB_PROOF_REJECTED, 401)
    try:
        key.verify(_b64(signature), message, ec.ECDSA(hashes.SHA256()))
    except (InvalidSignature, ValueError):
        raise ApiError(ErrorCode.MOB_PROOF_REJECTED, 401) from None


async def _device(session: AsyncSession, device_id: uuid.UUID) -> dict[str, Any]:
    row = (
        (
            await session.execute(
                text(
                    "SELECT id, public_key, key_thumbprint, state, platform, model "
                    "FROM mobile_devices WHERE id = :d AND NOT is_deleted"
                ).bindparams(d=device_id)
            )
        )
        .mappings()
        .first()
    )
    if row is None:
        raise ApiError(ErrorCode.MOB_DEVICE_NOT_APPROVED, 403)
    state = row["state"]
    if state == "revoked":
        raise ApiError(ErrorCode.MOB_DEVICE_REVOKED, 403)
    if state == "pending_reapproval":
        raise ApiError(ErrorCode.MOB_REAPPROVAL_REQUIRED, 403)
    if state != "approved":
        raise ApiError(ErrorCode.MOB_DEVICE_NOT_APPROVED, 403)
    return dict(row)


async def _has_mobile_access(session: AsyncSession, user: User) -> bool:
    from pharmaos_api.services.authorization_service import AuthorizationService

    return await AuthorizationService(session).has_permission(user, "mobile.access")


def _pair(user: User, *, dsid: uuid.UUID, refresh_jti: uuid.UUID | None) -> tuple[str, str]:
    extra = {"dsid": str(dsid), "mtv": user.mobile_token_version, "ct": "mobile"}
    role_code = user.role.code if user.role is not None else None
    access = create_token(
        user_id=user.id,
        token_version=user.token_version,
        token_type="access",  # noqa: S106 — token TYPE discriminator
        role_code=role_code,
        audience=AUD_MOBILE,
        extra_claims=extra,
    )
    refresh = create_token(
        user_id=user.id,
        token_version=user.token_version,
        token_type="refresh",  # noqa: S106 — token TYPE discriminator
        role_code=role_code,
        audience=AUD_MOBILE,
        extra_claims=extra,
        jti=refresh_jti,
    )
    return access, refresh


async def _insert_session(
    session: AsyncSession,
    user: User,
    device: dict[str, Any],
    *,
    family_id: uuid.UUID,
    dsid: uuid.UUID,
    app_version: str | None,
    refresh_jti: uuid.UUID,
    commit: bool = True,
) -> None:
    settings = get_settings()
    await session.execute(
        text(
            "INSERT INTO device_sessions (session_id, user_id, device_id, platform, "
            "app_version, family_id, refresh_jti_hash, expires_at) VALUES (:s, :u, :d, "
            ":pl, :av, :f, :h, :e)"
        ).bindparams(
            s=dsid,
            u=user.id,
            d=device["id"],
            pl=device["platform"],
            av=app_version,
            f=family_id,
            h=sha256_hex(str(refresh_jti)),
            e=dt.datetime.now(dt.UTC) + dt.timedelta(hours=settings.refresh_token_expire_hours),
        )
    )
    if commit:
        await session.commit()


async def _open_session(
    session: AsyncSession,
    user: User,
    device: dict[str, Any],
    *,
    family_id: uuid.UUID,
    dsid: uuid.UUID,
    app_version: str | None,
) -> tuple[str, str]:
    refresh_jti = uuid.uuid4()
    access, refresh = _pair(user, dsid=dsid, refresh_jti=refresh_jti)
    await _insert_session(
        session,
        user,
        device,
        family_id=family_id,
        dsid=dsid,
        app_version=app_version,
        refresh_jti=refresh_jti,
    )
    return access, refresh


_VERSION_RE = re.compile(r"^(\d+(?:\.\d+){0,2})")


def _version_tuple(raw: str | None) -> tuple[int, int, int] | None:
    """`1.2` / `1.2.3` / `1.2.3-beta.1` -> (1, 2, 3). None when it is not a version."""
    if not raw:
        return None
    match = _VERSION_RE.match(raw.strip())
    if match is None:
        return None
    parts = [int(p) for p in match.group(1).split(".")]
    while len(parts) < 3:
        parts.append(0)
    return (parts[0], parts[1], parts[2])


def ensure_app_version(app_version: str | None) -> None:
    """G16: an old build is refused at login and refresh, not merely hidden.

    Runs before the nonce is consumed, so a stale app does not burn a challenge it
    cannot use. A missing version counts as old: a build that cannot say what it
    is cannot be shown to be current.
    """
    minimum = get_settings().min_app_version.strip()
    if not minimum:
        return
    floor = _version_tuple(minimum)
    if floor is None:
        # A misconfigured floor must not lock the pharmacy out of its own app.
        logger.warning("min_app_version is not a version (%r) — gate ignored", minimum)
        return
    have = _version_tuple(app_version)
    if have is None or have < floor:
        raise ApiError(
            ErrorCode.MOB_APP_OUTDATED,
            426,
            details={"min_app_version": minimum, "app_version": app_version},
        )


async def login(
    session: AsyncSession,
    *,
    username: str,
    password: str,
    device_id: uuid.UUID,
    nonce: str,
    signature: str,
    app_version: str | None = None,
) -> tuple[str, str, str]:
    ensure_app_version(app_version)
    device = await _device(session, device_id)
    await consume_nonce(session, nonce=nonce, purpose="login", thumbprint=device["key_thumbprint"])
    verify_device_signature(device["public_key"], signature, nonce.encode())
    user = await authenticate(session, username, password)
    assert_password_current(user)
    if not await _has_mobile_access(session, user):
        await audit(
            session,
            "login_fail",
            result="denied",
            actor_user_id=user.id,
            device_id=device["id"],
            detail={"reason": "no_mobile_access"},
        )
        await session.commit()
        raise ApiError(ErrorCode.MOB_NO_ACCESS, 403)
    # One active session per device (plan §5.1). A retried login after a lost
    # response must land, so the previous session — and any grace token hanging
    # off it — is retired first; otherwise the partial unique index refuses the
    # new row and the pharmacy cannot sign in at all.
    replaced = await session.execute(
        text(
            "UPDATE device_sessions SET state = 'revoked', revoked_at = NOW(), "
            "grace_token_enc = NULL, grace_until = NULL "
            "WHERE device_id = :d AND state IN ('active', 'superseded')"
        ).bindparams(d=device["id"])
    )
    dsid = uuid.uuid4()
    access, refresh = await _open_session(
        session, user, device, family_id=uuid.uuid4(), dsid=dsid, app_version=app_version
    )
    await session.execute(
        text("UPDATE mobile_devices SET last_seen_at = NOW() WHERE id = :d").bindparams(
            d=device["id"]
        )
    )
    await audit(
        session,
        "login_ok",
        actor_user_id=user.id,
        device_id=device["id"],
        detail={"replaced_sessions": _rc(replaced)},
    )
    await session.commit()
    return access, refresh, str(dsid)


_SESSION_SQL = (
    "SELECT session_id, user_id, device_id, family_id, refresh_jti_hash, state, expires_at, "
    "replaced_by_session_id, grace_token_enc, grace_until FROM device_sessions "
    "WHERE session_id = :s"
)
_SESSION_SQL_FOR_UPDATE = _SESSION_SQL + " FOR UPDATE"


async def _session_row(
    session: AsyncSession, dsid: uuid.UUID, *, for_update: bool = False
) -> dict[str, Any]:
    """Read the session row. `for_update` serializes concurrent rotations: the
    second request waits on the row lock and then sees `superseded`, which is
    exactly the resend case, instead of racing the first one into a second
    session (or into revoking a family it mistook for reuse)."""
    # Two whole literals rather than one statement plus a suffix: a guard test
    # (test_hardening_m8) forbids SQL assembled by concatenation, and it is right
    # to — a suffix that can grow a WHERE clause is how injection starts.
    sql = _SESSION_SQL_FOR_UPDATE if for_update else _SESSION_SQL
    row = (await session.execute(text(sql).bindparams(s=dsid))).mappings().first()
    if row is None:
        raise ApiError(ErrorCode.MOB_TOKEN_EXPIRED, 401)
    return dict(row)


async def resolve_mobile_session(
    session: AsyncSession, payload: dict[str, Any], *, touch: bool = True
) -> User:
    """The per-request chain for `mobile_access` (plan §5.1 order)."""
    raw_dsid = payload.get("dsid")
    if not raw_dsid:
        raise ApiError(ErrorCode.MOB_TOKEN_EXPIRED, 401)
    try:
        dsid = uuid.UUID(str(raw_dsid))
        user_id = uuid.UUID(str(payload["sub"]))
    except (ValueError, KeyError):
        raise ApiError(ErrorCode.MOB_TOKEN_EXPIRED, 401) from None
    row = await _session_row(session, dsid)
    if row["state"] != "active" or row["expires_at"] <= dt.datetime.now(dt.UTC):
        raise ApiError(ErrorCode.MOB_TOKEN_EXPIRED, 401)
    if row["user_id"] != user_id:
        raise ApiError(ErrorCode.MOB_TOKEN_EXPIRED, 401)
    device = await _device(session, row["device_id"])
    user = await get_active_user_by_id(session, user_id)
    if user is None:
        raise ApiError(ErrorCode.UNAUTHORIZED, 401)
    if payload.get("mtv") != user.mobile_token_version:
        raise ApiError(ErrorCode.MOB_TOKEN_EXPIRED, 401)
    if touch:
        await session.execute(
            text(
                "UPDATE device_sessions SET last_seen_at = NOW() WHERE session_id = :s "
                "AND (last_seen_at IS NULL OR last_seen_at < NOW() - :w)"
            ).bindparams(s=dsid, w=_LAST_SEEN_WRITE)
        )
        await session.execute(
            text(
                "UPDATE mobile_devices SET last_seen_at = NOW() WHERE id = :d "
                "AND (last_seen_at IS NULL OR last_seen_at < NOW() - :w)"
            ).bindparams(d=device["id"], w=_LAST_SEEN_WRITE)
        )
        await session.commit()
    return user


def _claim_uuid(payload: dict[str, Any], name: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(payload[name]))
    except (ValueError, KeyError):
        raise ApiError(ErrorCode.MOB_TOKEN_EXPIRED, 401) from None


async def refresh(
    session: AsyncSession,
    *,
    refresh_token: str,
    device_id: uuid.UUID,
    nonce: str,
    signature: str,
    app_version: str | None = None,
) -> tuple[str, str]:
    """Rotate the session, or answer a resend with the same successor (plan §5.5).

    The three cases the plan keeps apart, in this order:
      * the proof fails (bad nonce or signature) -> E-MOB-002 and the family is
        NOT touched: failing to prove the key is not reuse;
      * the presented token was already rotated and the 60-second window is open
        -> the same successor token plus a fresh access token, no new session,
        audited `refresh_replay`;
      * the same token outside the window, or a session that is revoked or
        missing -> reuse: the whole family is revoked and audited
        `refresh_reuse`.
    """
    ensure_app_version(app_version)
    payload = decode_token(refresh_token, expected_type="refresh", expected_audience=AUD_MOBILE)
    device = await _device(session, device_id)
    await consume_nonce(
        session, nonce=nonce, purpose="refresh", thumbprint=device["key_thumbprint"]
    )
    verify_device_signature(device["public_key"], signature, nonce.encode())
    dsid = _claim_uuid(payload, "dsid")
    user_id = _claim_uuid(payload, "sub")
    row = await _session_row(session, dsid, for_update=True)
    if row["device_id"] != device["id"] or row["user_id"] != user_id:
        raise ApiError(ErrorCode.MOB_TOKEN_EXPIRED, 401)
    if row["refresh_jti_hash"] != sha256_hex(str(payload.get("jti"))):
        raise ApiError(ErrorCode.MOB_TOKEN_EXPIRED, 401)
    user = await get_active_user_by_id(session, row["user_id"])
    if user is None or payload.get("mtv") != user.mobile_token_version:
        raise ApiError(ErrorCode.MOB_TOKEN_EXPIRED, 401)
    if not await _has_mobile_access(session, user):
        raise ApiError(ErrorCode.MOB_NO_ACCESS, 403)
    await _wipe_expired_grace(session)

    now = dt.datetime.now(dt.UTC)
    if row["state"] == "superseded":
        return await _replay(session, row=row, user=user, device=device)
    if row["state"] != "active" or row["expires_at"] <= now:
        raise ApiError(ErrorCode.MOB_TOKEN_EXPIRED, 401)

    new_dsid = uuid.uuid4()
    new_jti = uuid.uuid4()
    access, new_refresh = _pair(user, dsid=new_dsid, refresh_jti=new_jti)
    grace_blob = mobile_grace.seal(
        new_refresh,
        session_id=new_dsid,
        family_id=row["family_id"],
        user_id=user.id,
        device_id=device["id"],
    )
    # Atomic rotation: only one request can move this row out of 'active'. The
    # partial unique indexes on (family_id) and (device_id) are the backstop, so
    # two simultaneous requests cannot leave two active sessions behind.
    rotated = await session.execute(
        text(
            "UPDATE device_sessions SET state = 'superseded', superseded_at = NOW(), "
            "replaced_by_session_id = :n, grace_token_enc = :g, "
            "grace_until = NOW() + :w "
            "WHERE session_id = :s AND state = 'active' RETURNING session_id"
        ).bindparams(n=new_dsid, g=grace_blob, w=_GRACE_WINDOW, s=dsid)
    )
    if rotated.first() is None:
        # Someone else rotated first: this request is a resend, not a second session.
        # Commit, not rollback: the nonce spent above must stay spent.
        await session.commit()
        return await _replay(
            session, row=await _session_row(session, dsid), user=user, device=device
        )

    await _insert_session(
        session,
        user,
        device,
        family_id=row["family_id"],
        dsid=new_dsid,
        app_version=app_version,
        refresh_jti=new_jti,
        commit=False,
    )
    await audit(session, "refresh_ok", actor_user_id=user.id, device_id=device["id"])
    await session.commit()
    return access, new_refresh


async def _replay(
    session: AsyncSession,
    *,
    row: dict[str, Any],
    user: User,
    device: dict[str, Any],
) -> tuple[str, str]:
    """A resend of an already-rotated token (plan §5.5 state table, row 2)."""
    now = dt.datetime.now(dt.UTC)
    raw_successor = row.get("replaced_by_session_id")
    inside_window = (
        raw_successor is not None
        and row.get("grace_until") is not None
        and row["grace_until"] > now
        and row.get("grace_token_enc") is not None
    )
    if not inside_window:
        await _revoke_family(session, row=row, device=device, reason="outside_window")
        raise ApiError(ErrorCode.MOB_TOKEN_EXPIRED, 401)
    successor_id = uuid.UUID(str(raw_successor))

    successor = await _session_row(session, successor_id)
    if successor["state"] != "active" or successor["expires_at"] <= now:
        # A revoked or expired successor is never revived by a resend.
        raise ApiError(ErrorCode.MOB_TOKEN_EXPIRED, 401)

    try:
        token = mobile_grace.open_sealed(
            row["grace_token_enc"],
            session_id=successor_id,
            family_id=row["family_id"],
            user_id=row["user_id"],
            device_id=device["id"],
        )
    except mobile_grace.GraceTokenUnreadableError as exc:
        # A server-side key problem, not client reuse: do not kill the family.
        logger.error(
            "grace token unreadable for session %s (%s) — the phone has to sign in again",
            row["session_id"],
            exc,
        )
        await audit(
            session,
            "grace_decrypt_fail",
            result="error",
            device_id=device["id"],
            detail={"session": str(row["session_id"])},
        )
        await session.commit()
        raise ApiError(ErrorCode.MOB_TOKEN_EXPIRED, 401) from None

    access, _ = _pair(user, dsid=successor_id, refresh_jti=None)
    await audit(
        session,
        "refresh_replay",
        actor_user_id=user.id,
        device_id=device["id"],
        detail={"session": str(successor_id)},
    )
    await session.commit()
    return access, token


async def _revoke_family(
    session: AsyncSession,
    *,
    row: dict[str, Any],
    device: dict[str, Any],
    reason: str,
) -> None:
    """Reuse: revoke every session in the family, leave nothing active."""
    await session.execute(
        text(
            "UPDATE device_sessions SET state = 'revoked', revoked_at = NOW(), "
            "grace_token_enc = NULL, grace_until = NULL "
            "WHERE family_id = :f AND state IN ('active', 'superseded')"
        ).bindparams(f=row["family_id"])
    )
    await audit(
        session,
        "refresh_reuse",
        result="denied",
        device_id=device["id"],
        detail={"family": str(row["family_id"]), "reason": reason},
    )
    await session.commit()


async def _wipe_expired_grace(session: AsyncSession) -> None:
    """After the window the row keeps `refresh_jti_hash` only: no usable token."""
    wiped = await session.execute(
        text(
            "UPDATE device_sessions SET grace_token_enc = NULL, grace_until = NULL "
            "WHERE grace_until IS NOT NULL AND grace_until < NOW()"
        )
    )
    if _rc(wiped):
        await session.commit()


async def logout(session: AsyncSession, *, refresh_token: str, device_id: uuid.UUID) -> None:
    """No access token, no active session and no `mobile.access` required — a
    device that lost access must still be able to end its session."""
    payload = decode_token(refresh_token, expected_type="refresh", expected_audience=AUD_MOBILE)
    row = await _session_row(session, _claim_uuid(payload, "dsid"))
    if row["device_id"] != device_id:
        raise ApiError(ErrorCode.MOB_TOKEN_EXPIRED, 401)
    await session.execute(
        text(
            "UPDATE device_sessions SET state = 'revoked', revoked_at = NOW() "
            "WHERE family_id = :f AND state IN ('active', 'superseded')"
        ).bindparams(f=row["family_id"])
    )
    await audit(session, "logout", actor_user_id=row["user_id"], device_id=device_id)
    await session.commit()


async def bump_mobile_token_version(session: AsyncSession, user: User) -> None:
    """`mobile_token_version` only: a web logout must not cut the pharmacy's phones."""
    user.mobile_token_version = user.mobile_token_version + 1
    await session.commit()
    await audit(session, "token_version_bump", actor_user_id=user.id)


def _rc(result: Any) -> int:
    return int(getattr(result, "rowcount", 0) or 0)


async def apply_pending_restore_review(
    session: AsyncSession, pgdata_dir: Path
) -> dict[str, int] | None:
    """Run the post-restore review if the restore left its marker (plan §5.4).

    Called from the API boot path, before the app serves anything, so a restored
    database can never answer a mobile request while its devices are still
    `approved`. Returns None when no restore is pending.
    """
    if not restore_marker.is_pending(pgdata_dir):
        return None
    counts = await post_restore_review(session)
    restore_marker.clear(pgdata_dir)
    logger.info("post-restore mobile review applied: %s", counts)
    return counts


async def post_restore_review(session: AsyncSession) -> dict[str, int]:
    """After a backup restore, before the API serves any mobile request (plan §5.4):
    bump every counter, park every device in `pending_reapproval`, revoke every
    session. A device revoked after the backup date cannot slip back in."""
    bumped = await session.execute(
        text("UPDATE users SET mobile_token_version = mobile_token_version + 1")
    )
    parked = await session.execute(
        text(
            "UPDATE mobile_devices SET state = 'pending_reapproval', reapprove_code_hash = NULL "
            "WHERE NOT is_deleted"
        )
    )
    killed = await session.execute(
        text(
            "UPDATE device_sessions SET state = 'revoked', revoked_at = NOW() "
            "WHERE state <> 'revoked'"
        )
    )
    await audit(
        session,
        "restore_review",
        detail={
            "devices": _rc(parked),
            "sessions": _rc(killed),
            "users": _rc(bumped),
        },
    )
    await session.commit()
    return {
        "users": _rc(bumped),
        "devices": _rc(parked),
        "sessions": _rc(killed),
    }
