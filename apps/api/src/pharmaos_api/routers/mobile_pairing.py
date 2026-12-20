"""Mobile pre-authentication surface: pairing + nonce (plan §5.2, §5.3).

These routes run BEFORE any session exists, so they declare `preauth_scope`:
no get_current_user, no branch check, and any extra body field is refused with
E-VAL-001 instead of being ignored.
"""

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.db import get_session
from pharmaos_api.errors import ApiError, ErrorCode, success_envelope
from pharmaos_api.services import mobile_limits, mobile_pairing

router = APIRouter(tags=["mobile-preauth"])


class _PairComplete(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pair_code: str = Field(min_length=8, max_length=64)
    public_key: str = Field(min_length=40, max_length=400)  # base64 SPKI DER
    status_token: str = Field(min_length=43, max_length=43)
    client_attempt_id: uuid.UUID
    platform: str | None = Field(default=None, max_length=20)
    model: str | None = Field(default=None, max_length=100)


class _NonceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    purpose: str = Field(pattern="^(login|refresh|pair_status|reapprove)$")
    key_thumbprint: str = Field(min_length=64, max_length=64)
    context_id: str = Field(min_length=1, max_length=64)


def _no_store(data: Any) -> JSONResponse:
    return JSONResponse(content=success_envelope(data), headers={"Cache-Control": "no-store"})


@router.post("/api/v1/mobile/pair/complete")
async def pair_complete(
    body: _PairComplete, request: Request, session: AsyncSession = Depends(get_session)
) -> JSONResponse:
    # §5.7: 20/min per IP, and five attempts per pairing code before it is burnt.
    # The IP limit is what stops guessing: a wrong guess matches no code at all.
    mobile_limits.enforce("pair_complete_ip", mobile_limits.client_ip(request))
    code_key = mobile_limits.bucket("pair_code", body.pair_code)
    if mobile_limits.code_is_burnt("pair_code", code_key):
        raise ApiError(ErrorCode.MOB_PAIRING_INVALID, 400)
    mobile_limits.code_attempts("pair_code", code_key)
    data = await mobile_pairing.complete_pairing(
        session,
        pair_code=body.pair_code,
        public_key_b64=body.public_key,
        status_token=body.status_token,
        client_attempt_id=body.client_attempt_id,
        platform=body.platform,
        model=body.model,
    )
    return _no_store(data)


@router.get("/api/v1/mobile/pair/status")
async def pair_status(
    request: Request,
    pairing_id: uuid.UUID = Query(...),
    session: AsyncSession = Depends(get_session),
) -> JSONResponse:
    token = request.headers.get("X-Pair-Status-Token", "")
    mobile_limits.enforce("pair_status_token", mobile_limits.bucket("pair_status", token))
    thumbprint = request.headers.get("X-Device-Key", "")
    nonce = request.headers.get("X-Nonce", "")
    signature = request.headers.get("X-Signature", "")
    if not (token and thumbprint and nonce and signature):
        raise ApiError(ErrorCode.MOB_PROOF_REJECTED, 401)
    data = await mobile_pairing.pair_status(
        session,
        pairing_id=pairing_id,
        status_token=token,
        thumbprint=thumbprint,
        nonce=nonce,
        signature=signature,
    )
    return _no_store(data)


@router.post("/api/v1/auth/mobile/nonce")
async def issue_nonce(
    body: _NonceRequest, request: Request, session: AsyncSession = Depends(get_session)
) -> JSONResponse:
    # §5.7: 20/min per IP and 10/min per key thumbprint — no username exists yet.
    mobile_limits.enforce("nonce_ip", mobile_limits.client_ip(request))
    mobile_limits.enforce("nonce_thumb", mobile_limits.bucket("nonce", body.key_thumbprint))
    nonce = await mobile_pairing.issue_nonce(
        session,
        purpose=body.purpose,
        thumbprint=body.key_thumbprint,
        context_id=body.context_id,
    )
    return _no_store({"nonce": nonce, "purpose": body.purpose})


class _ReapproveConfirm(BaseModel):
    model_config = ConfigDict(extra="forbid")

    device_id: uuid.UUID
    code: str = Field(min_length=6, max_length=6, pattern="^[0-9]{6}$")
    nonce: str = Field(min_length=20, max_length=100)
    signature: str = Field(min_length=40, max_length=200)


@router.post("/api/v1/mobile/device/reapprove")
async def device_reapprove(
    body: _ReapproveConfirm, request: Request, session: AsyncSession = Depends(get_session)
) -> JSONResponse:
    """Phone side of re-approval: device key + nonce purpose `reapprove` + the
    code the desktop showed. No session and no `mobile.access` — the device is
    parked precisely because its old session was revoked."""
    # §5.7: 10/min per device key, and five wrong digits burn the attempt; the
    # manager then mints a new code on the desktop (E-MOB-010).
    mobile_limits.enforce("reapprove_thumb", mobile_limits.bucket("reapprove", str(body.device_id)))
    code_key = mobile_limits.bucket("reapprove_code", str(body.device_id), body.code)
    if mobile_limits.code_is_burnt("reapprove_code", code_key):
        raise ApiError(ErrorCode.MOB_REAPPROVAL_CODE_INVALID, 400)
    mobile_limits.code_attempts("reapprove_code", code_key)
    return _no_store(
        await mobile_pairing.confirm_reapproval(
            session,
            device_id=body.device_id,
            code=body.code,
            nonce=body.nonce,
            signature=body.signature,
        )
    )


# Declared auth mode per route (plan §5.1). These run before any session, so
# they are NOT `mobile_access`; the declaration is what stops a cookie from ever
# deciding who they act for. FastAPI's decorators do not forward custom kwargs,
# so the declaration is attached to the registered route objects.
_MODE_BY_PATH = {
    "/api/v1/mobile/pair/complete": "mobile_pair_complete",
    "/api/v1/mobile/pair/status": "mobile_pair_status",
    "/api/v1/auth/mobile/nonce": "mobile_nonce",
    "/api/v1/mobile/device/reapprove": "mobile_device_proof",
}
for _route in router.routes:
    _route.auth_mode = _MODE_BY_PATH.get(  # type: ignore[attr-defined]
        getattr(_route, "path", ""), "mobile_preauth"
    )
