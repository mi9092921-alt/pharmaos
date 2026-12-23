"""FastAPI dependencies: current user + permission enforcement.

CLAUDE.md mandates a permission check on EVERY endpoint:
    _: None = Depends(require_permission("inventory.view"))
Backend checks are authoritative — frontend guards are UX only.
"""

import uuid
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.config import get_settings
from pharmaos_api.db import get_session
from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import User
from pharmaos_api.security.jwt import decode_token
from pharmaos_api.services.auth_service import get_active_user_by_id

if TYPE_CHECKING:
    from pharmaos_api.services.authorization_service import Capability

# Auth modes that must NOT accept the browser cookie (plan §5.1): a mobile
# request is authenticated by its Bearer token alone, so a stale web cookie in
# the same client can never decide who the mobile caller is.
MOBILE_AUTH_MODES = frozenset({"mobile_access"})

#: Modes that run before any session exists (plan §5.1). They declare
#: `preauth_scope`: no get_current_user, no branch scope.
PREAUTH_MODES = frozenset(
    {
        "mobile_login",
        "mobile_refresh",
        "mobile_logout",
        "mobile_nonce",
        "mobile_pair_complete",
        "mobile_pair_status",
        "mobile_device_proof",
    }
)
MOBILE_AUDIENCE = "pharmaos-mobile"


def declare_auth_mode(mode: str) -> Callable[..., Awaitable[None]]:
    """Route-level declaration of how the route authenticates (plan §5.1).

    Kept for routes whose mode is set at request time. Routes registered on a
    mode-declaring router (see `routers.mobile.MobileRouter`) carry the mode on
    the route object instead — that is what the shared parser reads, because the
    app-level branch guard runs BEFORE any route dependency.
    """

    async def _declare(request: Request) -> None:
        request.state.auth_mode = mode

    return _declare


def route_auth_mode(request: Request) -> str | None:
    """The auth mode declared on the matched route (None = the web default)."""
    route = request.scope.get("route")
    return getattr(route, "auth_mode", None)


def _extract_access_token(request: Request) -> str:
    """Access token from the httpOnly cookie (browser/Electron) or Bearer header (services).

    Mobile modes are Bearer-only: the cookie is ignored, not merely outranked.
    """
    bearer = request.headers.get("Authorization", "")
    mode = route_auth_mode(request) or getattr(request.state, "auth_mode", None)
    if mode in MOBILE_AUTH_MODES:
        if bearer.startswith("Bearer "):
            return bearer.removeprefix("Bearer ")
        raise ApiError(ErrorCode.UNAUTHORIZED, 401)
    token = request.cookies.get(get_settings().access_cookie_name)
    if token:
        return token
    if bearer.startswith("Bearer "):
        return bearer.removeprefix("Bearer ")
    raise ApiError(ErrorCode.UNAUTHORIZED, 401)


#: The only routes a user holding a temporary password may call.
_PASSWORD_CHANGE_ALLOWED = frozenset(
    {"/api/v1/auth/me", "/api/v1/auth/logout", "/api/v1/auth/change-password"}
)


async def get_current_user(request: Request, session: AsyncSession = Depends(get_session)) -> User:
    """The one parser (plan §5.1): mode-aware, cached per mode only.

    For a `mobile_access` route the order is Bearer -> audience -> dsid (session
    exists, active, unexpired) -> device approved with its thumbprint -> mtv ->
    active user. `mobile.access` itself is enforced by require_mobile_access on
    the route, so a role without it gets E-MOB-005 rather than a generic denial.
    """
    from pharmaos_api.services import mobile_auth  # local: mobile_auth imports deps

    mode = route_auth_mode(request) or getattr(request.state, "auth_mode", None)
    cached = getattr(request.state, "current_user", None)
    if cached is not None and getattr(request.state, "current_user_mode", mode) == mode:
        return cached  # type: ignore[no-any-return]
    if mode in MOBILE_AUTH_MODES:
        payload = decode_token(
            _extract_access_token(request),
            expected_type="access",
            expected_audience=MOBILE_AUDIENCE,
        )
        mobile_user = await mobile_auth.resolve_mobile_session(session, payload)
    else:
        payload = decode_token(_extract_access_token(request), expected_type="access")
        if payload.get("aud") is not None:
            # A mobile token must never authorize a web route (plan §5.1, G5).
            # ANY audience is refused, not just an exact "pharmaos-mobile": an
            # equality check let "pharmaos-mobile ", "PHARMAOS-MOBILE",
            # "pharmaos-mobile-x" and a list-valued aud through as web bearers.
            # The web pair carries no aud claim at all, so a token that has one
            # was minted for another surface.
            raise ApiError(ErrorCode.UNAUTHORIZED, 401)
        web_user = await get_active_user_by_id(session, uuid.UUID(payload["sub"]))
        if web_user is None or payload.get("token_version") != web_user.token_version:
            raise ApiError(ErrorCode.UNAUTHORIZED, 401)
        if web_user.password_change_required and request.url.path not in _PASSWORD_CHANGE_ALLOWED:
            raise ApiError(ErrorCode.PASSWORD_CHANGE_REQUIRED, 403)
        mobile_user = web_user
    request.state.current_user = mobile_user
    request.state.current_user_mode = mode
    return mobile_user


async def user_has_permission(session: AsyncSession, user: User, permission_code: str) -> bool:
    """Programmatic twin of require_permission — for CONDITIONAL behavior the
    guard pattern can't express (e.g. the shortage list redacts customer PII
    for roles below inventory.edit). The central authorization service is the
    source of truth for role grants and individual overrides."""
    from pharmaos_api.services.authorization_service import AuthorizationService

    return await AuthorizationService(session).has_permission(user, permission_code)


def require_permission(permission_code: str) -> Callable[..., Awaitable[None]]:
    """Endpoint guard backed by the central authorization service."""

    async def _check(
        current_user: User = Depends(get_current_user),
        session: AsyncSession = Depends(get_session),
    ) -> None:
        if not await user_has_permission(session, current_user, permission_code):
            raise ApiError(ErrorCode.PERMISSION_DENIED, 403)

    return _check


def require_mobile_access() -> Callable[..., Awaitable[None]]:
    """Mobile gate (plan §5.6): the role must hold `mobile.access`.

    Its own code (E-MOB-005) because the app shows a different screen for "this
    account may not use the mobile app" than for "this screen is not yours".
    """

    async def _check(
        current_user: User = Depends(get_current_user),
        session: AsyncSession = Depends(get_session),
    ) -> None:
        if not await user_has_permission(session, current_user, "mobile.access"):
            raise ApiError(ErrorCode.MOB_NO_ACCESS, 403)

    return _check


def require_any_permission(*permission_codes: str) -> Callable[..., Awaitable[None]]:
    """Endpoint guard for ALTERNATIVE permissions (any one suffices) — e.g. the
    shortage create accepts inventory.edit (staff) OR sales.create (a cashier
    recording a customer request from the POS)."""

    async def _check(
        current_user: User = Depends(get_current_user),
        session: AsyncSession = Depends(get_session),
    ) -> None:
        from pharmaos_api.services.authorization_service import AuthorizationService

        if not await AuthorizationService(session).has_any_permission(
            current_user, permission_codes
        ):
            raise ApiError(ErrorCode.PERMISSION_DENIED, 403)

    return _check


def require_aliased_permission(*permission_codes: str) -> Callable[..., Awaitable[None]]:
    """Legacy and new code for one capability: either grants, a deny on either refuses."""

    async def _check(
        current_user: User = Depends(get_current_user),
        session: AsyncSession = Depends(get_session),
    ) -> None:
        from pharmaos_api.services.authorization_service import has_aliased_permission

        if not await has_aliased_permission(session, current_user, permission_codes):
            raise ApiError(ErrorCode.PERMISSION_DENIED, 403)

    return _check


def require_capability(capability: "Capability") -> Callable[..., Awaitable[None]]:
    """Endpoint guard for one entry of the IAM read/manage matrix."""

    async def _check(
        current_user: User = Depends(get_current_user),
        session: AsyncSession = Depends(get_session),
    ) -> None:
        from pharmaos_api.services.authorization_service import has_capability

        if not await has_capability(session, current_user, capability):
            raise ApiError(ErrorCode.PERMISSION_DENIED, 403)

    return _check


def require_all_permissions(*permission_codes: str) -> Callable[..., Awaitable[None]]:
    """Endpoint guard requiring every permission in the supplied set."""

    async def _check(
        current_user: User = Depends(get_current_user),
        session: AsyncSession = Depends(get_session),
    ) -> None:
        from pharmaos_api.services.authorization_service import AuthorizationService

        if not await AuthorizationService(session).has_all_permissions(
            current_user, permission_codes
        ):
            raise ApiError(ErrorCode.PERMISSION_DENIED, 403)

    return _check
