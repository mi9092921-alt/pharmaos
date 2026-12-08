"""Mobile session surface: login, refresh, logout (plan §5.1, §5.5).

Every route declares its own `auth_mode`; none of them accepts a cookie, and
`logout` deliberately works without `mobile.access` so a device whose role lost
the permission can still end its session.
"""

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.db import get_session
from pharmaos_api.errors import success_envelope
from pharmaos_api.services import mobile_auth, mobile_limits

router = APIRouter(tags=["mobile-auth"])


class _Login(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=200)
    device_id: uuid.UUID
    nonce: str = Field(min_length=20, max_length=100)
    signature: str = Field(min_length=40, max_length=200)
    app_version: str | None = Field(default=None, max_length=30)


class _Refresh(BaseModel):
    model_config = ConfigDict(extra="forbid")

    refresh_token: str = Field(min_length=40, max_length=4000)
    device_id: uuid.UUID
    nonce: str = Field(min_length=20, max_length=100)
    signature: str = Field(min_length=40, max_length=200)
    app_version: str | None = Field(default=None, max_length=30)


class _Logout(BaseModel):
    model_config = ConfigDict(extra="forbid")

    refresh_token: str = Field(min_length=40, max_length=4000)
    device_id: uuid.UUID


@router.post("/api/v1/auth/mobile/login")
async def mobile_login(
    body: _Login, request: Request, session: AsyncSession = Depends(get_session)
) -> JSONResponse:
    # §5.7: 10/min per IP, and 5 failures per 15 min per account. Only failures
    # count against the account, so a busy shift cannot lock a pharmacist out.
    ip = mobile_limits.client_ip(request)
    mobile_limits.enforce("login_ip", ip)
    account = mobile_limits.bucket("login", body.username.lower())
    # Peek: only failures consume this window, so a good password still works
    # after four typos.
    mobile_limits.enforce_peek("login_account_fail", account)
    try:
        access, refresh, dsid = await mobile_auth.login(
            session,
            username=body.username,
            password=body.password,
            device_id=body.device_id,
            nonce=body.nonce,
            signature=body.signature,
            app_version=body.app_version,
        )
    except Exception:
        mobile_limits.record("login_account_fail", account)
        raise
    data: dict[str, Any] = {
        "access_token": access,
        "refresh_token": refresh,
        "token_type": "Bearer",  # noqa: S105 — scheme name, not a credential
        "dsid": dsid,
    }
    response = JSONResponse(success_envelope(data))
    response.headers["Cache-Control"] = "no-store"
    return response


@router.post("/api/v1/auth/mobile/refresh")
async def mobile_refresh(
    body: _Refresh, session: AsyncSession = Depends(get_session)
) -> JSONResponse:
    # §5.7: 30/min per session. The token itself is the session key; it is hashed
    # before it is used as a bucket, never kept.
    mobile_limits.enforce("refresh_token", mobile_limits.bucket("refresh", body.refresh_token))
    access, refresh = await mobile_auth.refresh(
        session,
        refresh_token=body.refresh_token,
        device_id=body.device_id,
        nonce=body.nonce,
        signature=body.signature,
        app_version=body.app_version,
    )
    response = JSONResponse(
        success_envelope({"access_token": access, "refresh_token": refresh, "token_type": "Bearer"})
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@router.post("/api/v1/auth/mobile/logout")
async def mobile_logout(
    body: _Logout, session: AsyncSession = Depends(get_session)
) -> JSONResponse:
    mobile_limits.enforce("logout_thumb", mobile_limits.bucket("logout", str(body.device_id)))
    await mobile_auth.logout(session, refresh_token=body.refresh_token, device_id=body.device_id)
    response = JSONResponse(success_envelope({"logged_out": True}))
    response.headers["Cache-Control"] = "no-store"
    return response


_MODE_BY_PATH = {
    "/api/v1/auth/mobile/login": "mobile_login",
    "/api/v1/auth/mobile/refresh": "mobile_refresh",
    "/api/v1/auth/mobile/logout": "mobile_logout",
}
for _route in router.routes:
    _route.auth_mode = _MODE_BY_PATH.get(  # type: ignore[attr-defined]
        getattr(_route, "path", ""), "mobile_preauth"
    )
