"""Desktop device administration (plan §5.2): pairing, approval, listing, revoke.

Every route needs a desktop session, `settings.edit` and CSRF on mutations — a
device becomes trusted only through a human decision made here.
"""

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.db import get_session
from pharmaos_api.deps import get_current_user, require_permission
from pharmaos_api.errors import ApiError, ErrorCode, success_envelope
from pharmaos_api.models import User
from pharmaos_api.security.csrf import enforce_csrf
from pharmaos_api.services import mobile_pairing

router = APIRouter(prefix="/api/v1/devices", tags=["devices"])

_EDIT = Depends(require_permission("settings.edit"))


def _no_store(data: Any) -> JSONResponse:
    return JSONResponse(content=success_envelope(data), headers={"Cache-Control": "no-store"})


@router.post("/pairing/start", dependencies=[_EDIT])
async def pairing_start(
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> JSONResponse:
    enforce_csrf(request)
    return _no_store(await mobile_pairing.start_pairing(session, user.id))


@router.get("/pairing/pending", dependencies=[_EDIT])
async def pairing_pending(
    user: User = Depends(get_current_user), session: AsyncSession = Depends(get_session)
) -> JSONResponse:
    return _no_store({"items": await mobile_pairing.pending_requests(session)})


@router.post("/pairing/{pairing_id}/approve", dependencies=[_EDIT])
async def pairing_approve(
    pairing_id: uuid.UUID,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> JSONResponse:
    enforce_csrf(request)
    return _no_store(
        await mobile_pairing.decide(session, pairing_id=pairing_id, actor_id=user.id, approve=True)
    )


@router.post("/pairing/{pairing_id}/reject", dependencies=[_EDIT])
async def pairing_reject(
    pairing_id: uuid.UUID,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> JSONResponse:
    enforce_csrf(request)
    return _no_store(
        await mobile_pairing.decide(session, pairing_id=pairing_id, actor_id=user.id, approve=False)
    )


@router.post("/{device_id}/reapprove/start", dependencies=[_EDIT])
async def reapprove_start(
    device_id: uuid.UUID,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> JSONResponse:
    """Mint the six digits the manager reads out after a backup restore (§5.4)."""
    enforce_csrf(request)
    return _no_store(
        await mobile_pairing.start_reapproval(session, device_id=device_id, actor_id=user.id)
    )


@router.get("", dependencies=[_EDIT])
async def list_devices(
    user: User = Depends(get_current_user), session: AsyncSession = Depends(get_session)
) -> JSONResponse:
    return _no_store({"items": await mobile_pairing.list_devices(session)})


@router.post("/{device_id}/revoke", dependencies=[_EDIT])
async def revoke_device(
    device_id: uuid.UUID,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> JSONResponse:
    enforce_csrf(request)
    count = await mobile_pairing.revoke_device(session, device_id=device_id, actor_id=user.id)
    if count == 0:
        raise ApiError(ErrorCode.NOT_FOUND, 404)
    return _no_store({"revoked": count})


@router.post("/revoke-all", dependencies=[_EDIT])
async def revoke_all(
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> JSONResponse:
    enforce_csrf(request)
    count = await mobile_pairing.revoke_device(
        session, device_id=user.id, actor_id=user.id, all_devices=True
    )
    return _no_store({"revoked": count})
