"""Mobile read surface (R1) — plan Rev 5.9 §6.2. ELEVEN read-only routes.

Every route declares `mobile_access` (Bearer only, no cookie) and the domain
permission of the data it returns. No route here writes anything.
"""

import uuid
from typing import Any

from fastapi import APIRouter, Body, Depends, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.db import get_session
from pharmaos_api.deps import (
    get_current_user,
    require_mobile_access,
    require_permission,
)
from pharmaos_api.errors import ApiError, ErrorCode, success_envelope
from pharmaos_api.models import User
from pharmaos_api.services import mobile_limits, mobile_read


class MobileRouter(APIRouter):
    """Every route registered here declares `mobile_access` (plan §5.1).

    The declaration lives on the ROUTE, not in a dependency: the app-level
    branch guard resolves identity before route dependencies run, so a
    dependency-based declaration would be shadowed by it.
    """

    def add_api_route(self, *args: Any, **kwargs: Any) -> None:
        # §5.7: 60 requests/min per session on every read route, barcode included.
        # Applied here rather than per route so a new route cannot be added
        # without it.
        deps = list(kwargs.get("dependencies") or [])
        deps.append(Depends(_rate_limit))
        kwargs["dependencies"] = deps
        super().add_api_route(*args, **kwargs)
        # The route object is the only place the parser can read this before the
        # app-level guard resolves identity.
        self.routes[-1].auth_mode = "mobile_access"  # type: ignore[attr-defined]


def _rate_limit(request: Request) -> None:
    """Per-session window. The Bearer token is hashed, never kept as a key."""
    token = request.headers.get("authorization", "")
    mobile_limits.enforce("read_session", mobile_limits.bucket("session", token))


router = MobileRouter(prefix="/api/v1/mobile", tags=["mobile"])

_ACCESS = Depends(require_mobile_access())


def _no_store(data: Any) -> JSONResponse:
    return JSONResponse(content=success_envelope(data), headers={"Cache-Control": "no-store"})


async def _branch(session: AsyncSession, user: User, branch_id: uuid.UUID | None) -> uuid.UUID:
    return await mobile_read.resolve_branch(session, user, branch_id)


@router.get("/dashboard", dependencies=[_ACCESS])
async def dashboard(
    request: Request,
    branch_id: uuid.UUID | None = Query(default=None),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> JSONResponse:
    b = await _branch(session, user, branch_id)
    return _no_store(await mobile_read.dashboard(session, user, b))


@router.get("/overview", dependencies=[_ACCESS])
async def overview(
    request: Request,
    branch_id: uuid.UUID | None = Query(default=None),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> JSONResponse:
    b = await _branch(session, user, branch_id)
    return _no_store(await mobile_read.overview(session, b))


@router.get("/alerts", dependencies=[_ACCESS, Depends(require_permission("alerts.view"))])
async def alerts(
    request: Request,
    branch_id: uuid.UUID | None = Query(default=None),
    status: str | None = Query(default=None),
    severity: str | None = Query(default=None),
    limit: int | None = Query(default=None),
    skip: int | None = Query(default=None),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> JSONResponse:
    lim, sk = mobile_read.paging(limit, skip)
    b = await _branch(session, user, branch_id)
    return _no_store(
        await mobile_read.alerts(
            session, user, b, status=status, severity=severity, limit=lim, skip=sk
        )
    )


@router.get("/alerts/summary", dependencies=[_ACCESS, Depends(require_permission("alerts.view"))])
async def alerts_summary(
    request: Request,
    branch_id: uuid.UUID | None = Query(default=None),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> JSONResponse:
    b = await _branch(session, user, branch_id)
    return _no_store(await mobile_read.alerts_summary(session, b))


@router.get(
    "/expiry",
    dependencies=[_ACCESS, Depends(require_permission("inventory.view"))],
)
async def expiry(
    request: Request,
    branch_id: uuid.UUID | None = Query(default=None),
    bucket: str | None = Query(default=None),
    days: int | None = Query(default=None),
    limit: int | None = Query(default=None),
    skip: int | None = Query(default=None),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> JSONResponse:
    lim, sk = mobile_read.paging(limit, skip, skip_max=mobile_read.SKIP_MAX_EXPIRY)
    b = await _branch(session, user, branch_id)
    return _no_store(
        await mobile_read.expiry(session, b, bucket=bucket, days=days, limit=lim, skip=sk)
    )


@router.get(
    "/inventory",
    dependencies=[_ACCESS, Depends(require_permission("inventory.view"))],
)
async def inventory(
    request: Request,
    branch_id: uuid.UUID | None = Query(default=None),
    status: str | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int | None = Query(default=None),
    skip: int | None = Query(default=None),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> JSONResponse:
    lim, sk = mobile_read.paging(limit, skip)
    b = await _branch(session, user, branch_id)
    return _no_store(
        await mobile_read.inventory(session, user, b, status=status, q=q, limit=lim, skip=sk)
    )


@router.get(
    "/shortages",
    dependencies=[_ACCESS, Depends(require_permission("inventory.view"))],
)
async def shortages(
    request: Request,
    branch_id: uuid.UUID | None = Query(default=None),
    severity: str | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int | None = Query(default=None),
    skip: int | None = Query(default=None),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> JSONResponse:
    lim, sk = mobile_read.paging(limit, skip)
    b = await _branch(session, user, branch_id)
    return _no_store(
        await mobile_read.shortages(session, b, severity=severity, q=q, limit=lim, skip=sk)
    )


@router.get(
    "/shortages/{shortage_id}/substitutes",
    dependencies=[_ACCESS, Depends(require_permission("inventory.view"))],
)
async def substitutes(
    request: Request,
    shortage_id: uuid.UUID,
    branch_id: uuid.UUID | None = Query(default=None),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> JSONResponse:
    b = await _branch(session, user, branch_id)
    return _no_store(await mobile_read.substitutes(session, b, shortage_id))


@router.get(
    "/notifications",
    dependencies=[_ACCESS, Depends(require_permission("notifications.view"))],
)
async def notifications(
    request: Request,
    branch_id: uuid.UUID | None = Query(default=None),
    limit: int | None = Query(default=None),
    skip: int | None = Query(default=None),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> JSONResponse:
    lim, sk = mobile_read.paging(limit, skip)
    b = await _branch(session, user, branch_id)
    return _no_store(await mobile_read.notifications(session, user, b, limit=lim, skip=sk))


@router.get(
    "/notifications/unread-count",
    dependencies=[_ACCESS, Depends(require_permission("notifications.view"))],
)
async def unread_count(
    request: Request,
    branch_id: uuid.UUID | None = Query(default=None),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> JSONResponse:
    b = await _branch(session, user, branch_id)
    return _no_store(await mobile_read.unread_count(session, user, b))


@router.post(
    "/barcode/lookup",
    dependencies=[_ACCESS, Depends(require_permission("inventory.view"))],
)
async def barcode_lookup(
    request: Request,
    payload: dict[str, Any] = Body(...),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> JSONResponse:
    extra = set(payload) - {"barcode", "branch_id"}
    if extra:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422)
    code = payload.get("barcode")
    if not isinstance(code, str) or not code.strip() or len(code) > 128:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422)
    raw_branch = payload.get("branch_id")
    branch_id = None
    if raw_branch is not None:
        try:
            branch_id = uuid.UUID(str(raw_branch))
        except ValueError:
            raise ApiError(ErrorCode.VALIDATION_FAILED, 422) from None
    b = await _branch(session, user, branch_id)
    return _no_store(await mobile_read.barcode_lookup(session, user, b, code.strip()))
