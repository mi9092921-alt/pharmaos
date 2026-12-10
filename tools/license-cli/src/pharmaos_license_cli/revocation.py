"""Revocation notices — the vendor-side half (twin of
pharmaos_api.licensing.revocation, same closed contract).

A revocation notice is what the owner sends when a licence is refunded, charged
back, or the install is abandoned. The device is offline, so the notice travels
the same way a licence file does (WhatsApp, email, USB) and is verified with the
same issuer key — nothing else can switch a licence off.

What it can and cannot do, said plainly (the owner has to know this to sell it):
the device stops when the notice is applied and refuses that license_id from then
on, including a re-import of the file the customer already has. It cannot reach a
device nobody applies it on, and a customer who wipes the device can run the paid
term out. The term is the ceiling; the notice turns "runs to the end of the term"
into "stops now".
"""

import base64
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from pharmaos_license_cli.canonical import canonical_json_bytes, iso_z
from pharmaos_license_cli.payload import HWID_PATTERN, LICENSE_ID_PATTERN

REVOCATION_FORMAT = "pharmaos-revocation-v1"
REVOCATION_REASONS = ("refund", "chargeback", "fraud", "terminated", "other")


class RevocationPayloadV1(BaseModel):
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


def sign_revocation_notice(payload: RevocationPayloadV1, *, private_key: Any, kid: str) -> bytes:
    """The notice file bytes — the signature covers ONLY the canonical payload."""
    canonical = canonical_json_bytes(payload.to_canonical_dict())
    signature = private_key.sign(canonical)
    document = {
        "format": REVOCATION_FORMAT,
        "kid": kid,
        "payload": payload.to_canonical_dict(),
        "signature": base64.b64encode(signature).decode("ascii"),
    }
    return canonical_json_bytes(document)
