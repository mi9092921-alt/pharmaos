"""Security headers, login rate limiting, the licence gate, till printer context.

Rate limit: login 5/minute per client IP (in-memory sliding window — the local
pharmacy device serves a single POS; the cloud deployment fronts this with its
own gateway limits).
"""

import contextlib
import json
import logging
import re
import time
from collections import deque
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from pharmaos_api import printer_context
from pharmaos_api.config import get_settings
from pharmaos_api.db import get_session_factory
from pharmaos_api.errors import ApiError, ErrorCode, error_envelope
from pharmaos_api.licensing import runtime
from pharmaos_api.maintenance_state import is_active
from pharmaos_api.security import client_identity
from pharmaos_api.security.client_identity import login_bucket_key
from pharmaos_api.services import till_printer_service

logger = logging.getLogger(__name__)

_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": "default-src 'self'",
}

_MAX_LICENSE_BYTES = 64 * 1024  # 64 KiB (P4 §6)


class MaintenanceGateMiddleware(BaseHTTPMiddleware):
    """Fail closed while an in-process backup/restore owns the device."""

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if is_active() and request.url.path.rstrip("/") not in (
            "/api/v1/health",
            "/api/v1/health/ready",
        ):
            return JSONResponse(
                status_code=503,
                content=error_envelope(
                    ErrorCode.MAINTENANCE_ACTIVE,
                    "The system is temporarily unavailable for maintenance.",
                ),
                headers={"Retry-After": "5"},
            )
        return await call_next(request)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        for header, value in _SECURITY_HEADERS.items():
            response.headers[header] = value
        # HSTS is cloud-only (local device runs on localhost HTTP by design).
        if get_settings().cookie_secure:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response


class LoginRateLimitMiddleware(BaseHTTPMiddleware):
    """Sliding-window limiter for sensitive endpoints (login, license activation)."""

    def __init__(self, app: ASGIApp, window_seconds: int = 60) -> None:
        super().__init__(app)
        self._window = window_seconds
        self._hits: dict[str, deque[float]] = {}

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        path = request.url.path.rstrip("/")
        if request.method == "POST" and path in (
            "/api/v1/auth/login",
            "/api/v1/license/activate",
            "/api/v1/license/revocation",
        ):
            limit = get_settings().login_rate_limit_per_minute
            # Behind the till gateway every till arrives from 127.0.0.1, so the
            # socket peer alone would put them in one bucket: one till's bad
            # sign-ins would lock out the rest. The resolver trusts a
            # gateway-stamped address only from loopback with the secret.
            bucket_key = login_bucket_key(request)
            now = time.monotonic()
            bucket = self._hits.setdefault(bucket_key, deque())
            while bucket and now - bucket[0] > self._window:
                bucket.popleft()
            if len(bucket) >= limit:
                msg = (
                    "Too many login attempts."
                    if path == "/api/v1/auth/login"
                    else "Too many license activation attempts."
                )
                return JSONResponse(
                    status_code=429,
                    content=error_envelope(ErrorCode.RATE_LIMITED, msg),
                )
            bucket.append(now)
        return await call_next(request)


# READ_ONLY_CONTROL_PLANE_POSTS (plan §6.5). Read-only means the pharmacy keeps
# looking things up; it does not mean the staff lose the ability to sign in. So
# the control plane stays reachable in READ_ONLY: web session login/refresh/
# logout (a pre-existing gap: they were blocked), the whole mobile session
# (login/refresh/logout/nonce), barcode lookup, and both device re-approval
# paths — a restore parks every phone in `pending_reapproval`, and leaving that
# repair behind an expired licence would strand the whole pharmacy's phones at
# the exact moment they need fixing. New pairing stays blocked: no new device
# enters in READ_ONLY.
_READ_ONLY_CONTROL_PLANE_POSTS = frozenset(
    {
        ("POST", "/api/v1/auth/login"),
        ("POST", "/api/v1/auth/refresh"),
        ("POST", "/api/v1/auth/logout"),
        ("POST", "/api/v1/auth/change-password"),
        ("POST", "/api/v1/auth/mobile/login"),
        ("POST", "/api/v1/auth/mobile/refresh"),
        ("POST", "/api/v1/auth/mobile/logout"),
        ("POST", "/api/v1/auth/mobile/nonce"),
        ("POST", "/api/v1/mobile/barcode/lookup"),
        ("POST", "/api/v1/mobile/device/reapprove"),
    }
)
_REAPPROVE_START = re.compile(r"^/api/v1/devices/[0-9a-fA-F-]{36}/reapprove/start$")


def _read_only_control_plane(method: str, path: str) -> bool:
    """Is this the control plane that must keep working past licence expiry?

    Checked in the READ_ONLY branch and the dynamic-expiry branch only. In
    UNLICENSED/TAMPER/KEY_LOST/CLOCK_ERROR the gate still refuses everything
    before the handler (plan §6.5), because a restore that brings back a broken
    licence state is repaired through the licence path, not through re-approval.
    """
    if (method, path) in _READ_ONLY_CONTROL_PLANE_POSTS:
        return True
    return method == "POST" and _REAPPROVE_START.match(path) is not None


class LicenseGateMiddleware:
    """Pure ASGI gate enforcing device license state (P4 §4 + §6).

    Lookup rule: accesses `runtime.get_state()` fresh on every request via
    module-attribute (never captures reference at init).
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        method = scope.get("method", "GET").upper()
        raw_path = scope.get("path", "")
        path = raw_path.rstrip("/") if raw_path != "/" else raw_path

        # 1. Always allowed methods
        if method in ("OPTIONS", "HEAD"):
            await self.app(scope, receive, send)
            return

        # 2. Always allowed health check
        if path in ("/api/v1/health", "/api/v1/health/ready"):
            await self.app(scope, receive, send)
            return

        # 2b. License recovery allowlist (P4 §4/§6) — runs BEFORE any locked-state
        # branch so a tamper/key_lost/clock_error/error device can still inspect
        # its HWID (GET /license/status) and heal with a new file
        # (POST /license/activate). Every other path stays fail-closed below.
        # The 64 KiB cap still applies to /activate (enforced in step 8 via
        # _activate_with_limit); status/activate never bypass it.
        if (
            (path == "/api/v1/license/status" and method == "GET")
            or (path == "/api/v1/license/activate" and method == "POST")
            or (path == "/api/v1/license/revocation" and method == "POST")
        ):
            if path == "/api/v1/license/activate":
                await self._activate_with_limit(scope, receive, send)
                return
            # A signed revocation notice shares this allowlist on purpose: it is
            # vendor-signed (so it cannot be forged by the device owner) and it
            # only ever REMOVES capability, and a locked device is exactly when
            # applying it matters.
            await self.app(scope, receive, send)
            return

        # 3. Read runtime state (fail-closed if None)
        state = runtime.get_state()
        if state is None:
            await self._send_json(
                send,
                503,
                error_envelope(
                    ErrorCode.LICENSE_STATE_ERROR,
                    "License state is temporarily unavailable — retrying.",
                ),
            )
            return

        status = state.status

        # 4. Locked states (423/503)
        if status == runtime.STATUS_TAMPER:
            await self._send_json(
                send,
                423,
                error_envelope(
                    ErrorCode.LICENSE_TAMPER_DETECTED,
                    "License integrity check failed — contact support.",
                ),
            )
            return

        if status == runtime.STATUS_KEY_LOST:
            await self._send_json(
                send,
                423,
                error_envelope(
                    ErrorCode.LICENSE_KEY_LOST,
                    "License key is missing from this device — restore it or contact support.",
                ),
            )
            return

        if status == runtime.STATUS_CLOCK_ERROR:
            await self._send_json(
                send,
                423,
                error_envelope(
                    ErrorCode.LICENSE_TAMPER_DETECTED,
                    "System clock error detected — check system date/time.",
                ),
            )
            return

        if status == runtime.STATUS_ERROR:
            if state.diagnostic == runtime.DIAGNOSTIC_DEVICE_KEYSTORE:
                await self._send_json(
                    send,
                    503,
                    error_envelope(
                        ErrorCode.LICENSE_KEYSTORE_UNAVAILABLE,
                        (
                            "Device security keys are unavailable — restore the device "
                            "keys before activating."
                        ),
                    ),
                )
                return
            await self._send_json(
                send,
                503,
                error_envelope(
                    ErrorCode.LICENSE_STATE_ERROR,
                    "License state is temporarily unavailable — retrying.",
                ),
            )
            return

        # 5. Unlicensed state
        if status == runtime.STATUS_UNLICENSED:
            if (path == "/api/v1/license/status" and method == "GET") or (
                path == "/api/v1/license/activate" and method == "POST"
            ):
                pass
            else:
                await self._send_json(
                    send,
                    403,
                    error_envelope(
                        ErrorCode.LICENSE_REQUIRED,
                        "License activation required.",
                    ),
                )
                return

        # 6. Read-only state (expired past grace)
        elif status == runtime.STATUS_READ_ONLY:
            if (
                method in ("POST", "PUT", "PATCH", "DELETE")
                and not (path == "/api/v1/license/activate" and method == "POST")
                and not _read_only_control_plane(method, path)
            ):
                await self._send_json(
                    send,
                    403,
                    error_envelope(
                        ErrorCode.LICENSE_READ_ONLY,
                        "License expired — the system is in read-only mode.",
                    ),
                )
                return

        # 6b. Revoked state (the owner withdrew this licence — refund, abandoned
        # install). Enforced exactly like READ_ONLY: the pharmacy keeps reading
        # and exporting its own data, and only a NEW licence file (a different
        # license_id) clears it. Never a hard lock: revoking a licence must not
        # hold a pharmacy's own records hostage.
        elif status == runtime.STATUS_REVOKED:
            if (
                method in ("POST", "PUT", "PATCH", "DELETE")
                and not (path == "/api/v1/license/activate" and method == "POST")
                and not _read_only_control_plane(method, path)
            ):
                await self._send_json(
                    send,
                    403,
                    error_envelope(
                        ErrorCode.LICENSE_REVOKED,
                        "This licence was revoked — the system is in read-only mode.",
                    ),
                )
                return

        # 7. Active / Grace (or dynamically expired between periodic runs)
        elif status in (runtime.STATUS_ACTIVE, runtime.STATUS_GRACE):
            if state.valid_until is not None:
                now_utc = datetime.now(UTC)
                eff_now = runtime.effective_now(now_utc, state.high_water_utc)
                if (
                    state.grace_until is not None
                    and eff_now >= state.grace_until
                    and method in ("POST", "PUT", "PATCH", "DELETE")
                    and not (path == "/api/v1/license/activate" and method == "POST")
                    and not _read_only_control_plane(method, path)
                ):
                    await self._send_json(
                        send,
                        403,
                        error_envelope(
                            ErrorCode.LICENSE_READ_ONLY,
                            "License expired — the system is in read-only mode.",
                        ),
                    )
                    return
        else:
            # Any unhandled blocking state fails closed
            await self._send_json(
                send,
                403,
                error_envelope(
                    ErrorCode.LICENSE_REQUIRED,
                    "License activation required.",
                ),
            )
            return

        # 8. Enforce 64 KiB payload limit on license activate
        if path == "/api/v1/license/activate" and method == "POST":
            await self._activate_with_limit(scope, receive, send)
            return

        await self.app(scope, receive, send)

    async def _activate_with_limit(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Forward POST /license/activate with the 64 KiB cap enforced.

        Shared by the step-2b recovery allowlist (pre-lock) and the normal
        step-8 path so healing from a locked state can never bypass the cap.
        """
        content_length: int | None = None
        for name, val in scope.get("headers", []):
            if name.lower() == b"content-length":
                with contextlib.suppress(ValueError):
                    content_length = int(val.decode("latin1"))
                break

        if content_length is not None and content_length > _MAX_LICENSE_BYTES:
            await self._send_json(
                send,
                413,
                error_envelope(
                    ErrorCode.VALIDATION_FAILED,
                    "License file exceeds maximum size (64 KiB).",
                ),
            )
            return

        total_bytes = 0

        async def limited_receive() -> Message:
            nonlocal total_bytes
            msg = await receive()
            if msg["type"] == "http.request":
                body_chunk = msg.get("body", b"")
                total_bytes += len(body_chunk)
                if total_bytes > _MAX_LICENSE_BYTES:
                    raise ApiError(
                        ErrorCode.VALIDATION_FAILED,
                        413,
                        "License file exceeds maximum size (64 KiB).",
                    )
            return msg

        try:
            await self.app(scope, limited_receive, send)
        except ApiError as exc:
            await self._send_json(
                send,
                exc.http_status,
                error_envelope(exc.code, exc.message, exc.details),
            )

    async def _send_json(self, send: Send, status_code: int, data: dict[str, Any]) -> None:
        body = json.dumps(data).encode("utf-8")
        headers = [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode("ascii")),
        ]
        await send(
            {
                "type": "http.response.start",
                "status": status_code,
                "headers": headers,
            }
        )
        await send(
            {
                "type": "http.response.body",
                "body": body,
            }
        )


# The two endpoints that actually talk to a printer (routers/pos.py). Matched by
# path on purpose: resolving a till costs one database read, and the POS surface
# is the hottest path in the product, so every other request keeps zero extra
# work instead of a cache to invalidate.
_PRINTING_PATH = re.compile(r"^/api/v1/pos/invoices/[0-9a-fA-F-]{36}/(print|receipt)/?$")


class TillPrinterMiddleware:
    """Bind the calling till's printer for the requests that print.

    Pure ASGI, and it must run INSIDE ClientIdentityMiddleware (which is added
    after it) so the address it keys on is the one the till gateway vouched for.
    A lookup failure falls back to the device .env printer rather than failing
    the request: a printer setting must never be the reason a sale cannot print.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http" or not _PRINTING_PATH.match(scope.get("path", "")):
            await self.app(scope, receive, send)
            return
        identity = client_identity.current()
        target = None
        if identity is not None:
            try:
                async with get_session_factory()() as session:
                    target = till_printer_service.target(
                        await till_printer_service.for_address(session, identity.address)
                    )
            except Exception:  # a settings read must never break a sale
                logger.exception("till printer lookup failed — using the device printer")
        if target is None:
            await self.app(scope, receive, send)
            return
        with printer_context.bind(target):
            await self.app(scope, receive, send)
