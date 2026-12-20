"""Signed licence revocation notices — the offline revocation mechanism.

The gap this closes: nothing could stop a licence the owner refunded or a device
the customer walked away from. Every offline device keeps running until its
signed `valid_until`, and there is no server to ask.

Why a signed file and not a phone-home check: the pharmacy's contract is
offline-first (CLAUDE.md — the till must sell with no internet). A network check
either never arrives (offline device) or refuses a sale when the connection is
down (unacceptable), so the check has to be a fact the device can hold. The
owner SIGNS a small notice and sends it through the channel a licence file
already travels (WhatsApp, email, USB); the device verifies it with the SAME
baked vendor key that verifies a licence, records it, and refuses that
license_id from then on.

What the mechanism actually guarantees (declared residual — say this out loud
to the owner, it is not a DRM story):

  * it stops the device at the next evaluation — the moment the notice is
    applied, and on every boot afterwards;
  * it refuses a re-activation of the SAME license_id, so the customer cannot
    undo it by re-importing the file they already have;
  * it is mirrored outside the database (pgdata/.license-revocations), so
    restoring an older backup does not un-revoke — same reasoning as the
    high-water mark in licensing/highwater.py;
  * it does NOT reach a device that never receives the notice, and an operator
    with admin access can erase the local evidence (or reinstall) and keep
    running. The paid term is the ceiling on every offline revocation; the
    notice turns "keeps running for the rest of the term" into "stops when the
    file is applied". That failure mode was chosen over a hard network check
    because a till that stops selling when the internet is down is worse than a
    refund that takes one extra message to enforce.

The container is the licence container's twin — {"format","kid","payload",
"signature"} where the Ed25519 signature covers ONLY the canonical payload bytes
— so the pharmacy cannot forge a revocation of its own licence, and nobody can
revoke a licence they cannot sign for.
"""

import base64
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from pharmaos_api.errors import ErrorCode
from pharmaos_api.licensing.canonical import (
    DuplicateKeyError,
    canonical_json_bytes,
    iso_z,
    loads_strict,
)
from pharmaos_api.licensing.errors import LicensingError
from pharmaos_api.licensing.payload import HWID_PATTERN, LICENSE_ID_PATTERN

logger = logging.getLogger(__name__)

REVOCATION_FORMAT = "pharmaos-revocation-v1"
MAX_NOTICE_BYTES = 8 * 1024
NOTICE_KEYS = frozenset({"format", "kid", "payload", "signature"})
REVOCATION_REASONS = ("refund", "chargeback", "fraud", "terminated", "other")
DURABLE_FILE = ".license-revocations"

_E_INVALID = ErrorCode.LICENSE_INVALID_SIGNATURE


class RevocationPayloadV1(BaseModel):
    """Strict notice payload. Extra fields are rejected — the signed surface is
    exactly this closed set, like the licence payload."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1]
    license_id: str = Field(pattern=LICENSE_ID_PATTERN)
    hwid: str = Field(pattern=HWID_PATTERN)
    revoked_at: datetime
    reason: Literal["refund", "chargeback", "fraud", "terminated", "other"]
    note: str = Field(default="", max_length=200)

    @field_validator("revoked_at")
    @classmethod
    def _must_be_utc_instant(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("revoked_at must be a timezone-aware UTC instant")
        return value.astimezone(UTC)

    def to_canonical_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "license_id": self.license_id,
            "hwid": self.hwid,
            "revoked_at": iso_z(self.revoked_at),
            "reason": self.reason,
            "note": self.note,
        }


@dataclass(frozen=True, slots=True)
class RevocationNotice:
    payload: RevocationPayloadV1
    kid: str
    signature: bytes


def parse_revocation_notice(
    raw: bytes, *, public_key: Ed25519PublicKey, accepted_kids: frozenset[str]
) -> RevocationNotice:
    """Strict container verification — the licence parser's contract, applied to
    a notice. Fail-closed: every deviation is E-LIC-003 with a distinct reason."""
    if len(raw) > MAX_NOTICE_BYTES:
        raise LicensingError(_E_INVALID, "file_too_large")
    try:
        document = loads_strict(raw)
    except DuplicateKeyError as exc:
        raise LicensingError(_E_INVALID, "duplicate_keys") from exc
    except ValueError as exc:
        raise LicensingError(_E_INVALID, "malformed_json") from exc
    if not isinstance(document, dict):
        raise LicensingError(_E_INVALID, "schema_mismatch")

    keys = set(document)
    if keys - NOTICE_KEYS:
        raise LicensingError(_E_INVALID, "unknown_fields")
    if NOTICE_KEYS - keys:
        raise LicensingError(_E_INVALID, "schema_mismatch")
    if document["format"] != REVOCATION_FORMAT:
        raise LicensingError(_E_INVALID, "schema_mismatch")

    kid = document["kid"]
    if not isinstance(kid, str) or not kid.isascii() or not (1 <= len(kid) <= 16):
        raise LicensingError(_E_INVALID, "schema_mismatch")
    if kid not in accepted_kids:
        raise LicensingError(_E_INVALID, "schema_mismatch")

    signature_b64 = document["signature"]
    if not isinstance(signature_b64, str):
        raise LicensingError(_E_INVALID, "bad_signature")
    try:
        signature = base64.b64decode(signature_b64, validate=True)
    except Exception as exc:  # binascii.Error subclasses ValueError; kept broad-deliberate
        raise LicensingError(_E_INVALID, "bad_signature") from exc
    if len(signature) != 64:
        raise LicensingError(_E_INVALID, "bad_signature")

    payload_document = document["payload"]
    if not isinstance(payload_document, dict):
        raise LicensingError(_E_INVALID, "schema_mismatch")
    try:
        payload = RevocationPayloadV1.model_validate(payload_document)
    except ValidationError as exc:
        reason = (
            "unknown_fields"
            if any(error["type"] == "extra_forbidden" for error in exc.errors())
            else "schema_mismatch"
        )
        raise LicensingError(_E_INVALID, reason) from exc

    try:
        public_key.verify(signature, canonical_json_bytes(payload.to_canonical_dict()))
    except InvalidSignature as exc:
        raise LicensingError(_E_INVALID, "bad_signature") from exc
    return RevocationNotice(payload=payload, kid=kid, signature=signature)


def sign_revocation_notice(payload: RevocationPayloadV1, *, private_key: Any, kid: str) -> bytes:
    """Build the signed notice (owner/CLI/test-side helper — shares the exact
    canonical bytes with the verifier)."""
    if not isinstance(private_key, Ed25519PrivateKey):
        raise TypeError("private_key must be an Ed25519PrivateKey")
    canonical = canonical_json_bytes(payload.to_canonical_dict())
    signature = private_key.sign(canonical)
    document = {
        "format": REVOCATION_FORMAT,
        "kid": kid,
        "payload": payload.to_canonical_dict(),
        "signature": base64.b64encode(signature).decode("ascii"),
    }
    return canonical_json_bytes(document)


# ---------------------------------------------------------------------------
# Storage: the database row is the working copy, the pgdata file is the durable
# fact that survives a restore.
# ---------------------------------------------------------------------------


def _pgdata_dir() -> Path:
    """Same directory as the high-water mirror: outside the restored database."""
    from pharmaos_api.config import default_data_dir

    return default_data_dir() / "pgdata"


def durable_path(pgdata_dir: Path) -> Path:
    return pgdata_dir / DURABLE_FILE


def read_durable(pgdata_dir: Path | None = None) -> dict[str, dict[str, Any]]:
    """Every revocation recorded on this device, keyed by license_id.

    A line that does not parse is skipped: the file is a mirror, the database is
    the working copy, and a torn write must not brick licensing. Nothing here is
    trusted for authenticity — it only ever REMOVES capability, and the only way
    to add a line is a notice signed by the vendor key.
    """
    target = durable_path(pgdata_dir if pgdata_dir is not None else _pgdata_dir())
    try:
        raw = target.read_text(encoding="utf-8")
    except OSError:
        return {}
    entries: dict[str, dict[str, Any]] = {}
    for line in raw.splitlines():
        candidate = line.strip()
        if not candidate:
            continue
        try:
            record = loads_strict(candidate)
        except (DuplicateKeyError, ValueError):
            logger.warning("licensing: skipping an unreadable revocation line")
            continue
        if not isinstance(record, dict):
            continue
        license_id = record.get("license_id")
        if isinstance(license_id, str) and license_id:
            entries[license_id] = record
    return entries


def _append_durable(payload: RevocationPayloadV1, pgdata_dir: Path | None = None) -> None:
    """Add the notice to the durable mirror (idempotent, append-only)."""
    directory = pgdata_dir if pgdata_dir is not None else _pgdata_dir()
    existing = read_durable(directory)
    if payload.license_id in existing:
        return
    target = durable_path(directory)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as handle:
            handle.write(
                canonical_json_bytes(
                    {
                        "license_id": payload.license_id,
                        "hwid": payload.hwid,
                        "revoked_at": iso_z(payload.revoked_at),
                        "reason": payload.reason,
                    }
                ).decode("utf-8")
                + "\n"
            )
    except OSError:
        # The database row still holds the revocation; the mirror is a safety
        # net, and a failed write must not fail the import.
        logger.warning("licensing: could not write the durable revocation mirror")


async def revoked_license_ids(session: AsyncSession) -> set[str]:
    """License ids this device refuses (database side)."""
    rows = await session.execute(
        text("SELECT license_id FROM license_revocations WHERE NOT is_deleted")
    )
    return {str(row[0]) for row in rows}


async def is_revoked(
    session: AsyncSession, license_id: str | None, *, pgdata_dir: Path | None = None
) -> bool:
    """Revoked in the database OR in the durable mirror (a restore can drop the
    row, not the file)."""
    if not license_id:
        return False
    if license_id in read_durable(pgdata_dir):
        return True
    return license_id in await revoked_license_ids(session)


async def record_revocation(
    session_factory: async_sessionmaker[AsyncSession],
    notice: RevocationNotice,
    *,
    machine_hwid: str,
) -> bool:
    """Apply a verified notice. Returns True when it was new.

    Refuses a notice minted for a different device (E-LIC-004): a mis-sent file
    must not lock the wrong pharmacy. The notice's hwid is accepted when it
    matches the licence installed here or this machine — the two can differ on a
    device whose hardware fingerprint moved after the licence was issued.
    """
    payload = notice.payload
    async with session_factory() as session:
        row = (
            await session.execute(text("SELECT license_id, hwid FROM license_state LIMIT 1"))
        ).first()
        installed_id = str(row[0]) if row is not None and row[0] else None
        installed_hwid = str(row[1]) if row is not None and row[1] else None
        if payload.hwid not in {installed_hwid, machine_hwid}:
            raise LicensingError(ErrorCode.LICENSE_DEVICE_MISMATCH, "revocation_for_another_device")
        if installed_id is not None and payload.license_id != installed_id:
            # Not this device's licence: record it (harmless, and it may arrive
            # before the licence does) but do not pretend it applies here.
            logger.info("licensing: revocation recorded for another license_id")
        inserted = (
            (
                await session.execute(
                    text("""
                    INSERT INTO license_revocations
                        (license_id, hwid, revoked_at, reason, note, kid)
                    VALUES
                        (:license_id, :hwid, :revoked_at, :reason, :note, :kid)
                    ON CONFLICT (license_id) WHERE NOT is_deleted DO NOTHING
                    RETURNING id
                    """),
                    {
                        "license_id": payload.license_id,
                        "hwid": payload.hwid,
                        "revoked_at": payload.revoked_at,
                        "reason": payload.reason,
                        "note": payload.note or None,
                        "kid": notice.kid,
                    },
                )
            ).first()
            is not None
        )
        await session.commit()
    # Only after the commit: the durable file follows committed state, so a
    # failed import leaves neither half behind.
    _append_durable(payload)
    return inserted
