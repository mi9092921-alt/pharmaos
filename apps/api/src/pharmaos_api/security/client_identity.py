"""Who is actually calling, behind the till gateway.

The API binds 127.0.0.1 only; the LAN-facing process is Caddy (see
docs/multi-till-lan-design-ar.md). For every request it proxies, the socket peer
is 127.0.0.1, so the peer alone cannot tell one till from another: login
limiting would put every till in one bucket (one till's bad sign-ins locking out
the rest) and every audit row would say 127.0.0.1.

So the gateway stamps two headers:

    X-PharmaOS-Gateway-Token   the shared gateway secret (keystore)
    X-PharmaOS-Till-Client     the address Caddy actually saw

and this module is the ONE place that decides whether to believe them. Trust
requires BOTH: the socket peer is loopback AND the token equals the secret in
constant time. A LAN machine that connects directly and forges both headers is
not on loopback, so it keeps its own address; a forged header from loopback
without the secret is ignored too.

X-Forwarded-For is never read. uvicorn trusts it from loopback, which is exactly
the forgeable case here.

Nothing in the request path may key a limit or an audit row on
``request.client.host`` directly: use ``client_address`` (or ``login_bucket_key``
for the login limiter) so the gateway rule is applied in one place.
"""

from __future__ import annotations

import contextlib
import hmac
import ipaddress
from collections.abc import Iterator, Mapping
from contextvars import ContextVar
from dataclasses import dataclass

from fastapi import Request
from starlette.types import ASGIApp, Receive, Scope, Send

TILL_CLIENT_HEADER = "X-PharmaOS-Till-Client"
GATEWAY_TOKEN_HEADER = "X-PharmaOS-Gateway-Token"  # noqa: S105  (a header name)

_LOOPBACK_NAMES = frozenset({"localhost", "ip6-localhost"})


def _is_loopback(peer: str | None) -> bool:
    if not peer:
        return False
    if peer in _LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(peer).is_loopback
    except ValueError:
        return False


def _valid_address(value: str) -> str | None:
    """The header's address, if it is a real IP (never a hostname or a list)."""
    candidate = value.strip()
    if not candidate:
        return None
    try:
        ipaddress.ip_address(candidate)
    except ValueError:
        return None
    return candidate


@dataclass(frozen=True)
class ClientIdentity:
    """Where a request really came from, and whether we can prove it.

    ``address`` is the socket peer unless the gateway vouched for a client
    address. ``via_gateway`` says the gateway stamped a trusted address;
    ``trusted`` is that same fact, named for the decision callers make (key a
    limit, write an audit row).
    """

    address: str
    via_gateway: bool = False

    @property
    def trusted(self) -> bool:
        return self.via_gateway


def _gateway_token() -> str | None:
    """The configured gateway secret, read lazily so startup never depends on it."""
    from pharmaos_api.security import keystore  # local: keystore imports config

    try:
        return keystore.get_till_gateway_token()
    except Exception:  # a missing/broken keystore must not break every request
        return None


def _header(headers: Mapping[str, str], name: str) -> str:
    """Header values are case-insensitive (raw ASGI scopes carry them lowercased)."""
    value = headers.get(name)
    if value is not None:
        return value
    wanted = name.lower()
    for key, candidate in headers.items():
        if key.lower() == wanted:
            return candidate
    return ""


def resolve(peer: str | None, headers: Mapping[str, str]) -> ClientIdentity:
    """Decide the effective client for one request. Pure and testable."""
    fallback = ClientIdentity(address=peer or "unknown")
    if not _is_loopback(peer):
        return fallback
    secret = _gateway_token()
    presented = _header(headers, GATEWAY_TOKEN_HEADER)
    if not secret or not presented:
        return fallback
    if not hmac.compare_digest(presented, secret):
        return fallback
    address = _valid_address(_header(headers, TILL_CLIENT_HEADER))
    if address is None:
        return fallback
    return ClientIdentity(address=address, via_gateway=True)


def client_identity(request: Request) -> ClientIdentity:
    peer = request.client.host if request.client else None
    return resolve(peer, request.headers)


def client_address(request: Request) -> str:
    """The address to key a limit or an audit row on. Never X-Forwarded-For."""
    return client_identity(request).address


def login_bucket_key(request: Request) -> str:
    """One login bucket per (real client, endpoint)."""
    return f"{client_address(request)}:{request.url.path.rstrip('/')}"


_current: ContextVar[ClientIdentity | None] = ContextVar("pharmaos_client_identity", default=None)


@contextlib.contextmanager
def bind(identity: ClientIdentity) -> Iterator[None]:
    token = _current.set(identity)
    try:
        yield
    finally:
        _current.reset(token)


def current() -> ClientIdentity | None:
    return _current.get()


def effective_address() -> str | None:
    """The address for a record written inside a request, if there is one.

    Audit rows written from a background task (a scheduler, a CLI command) have
    no request, so they stay NULL rather than claiming 127.0.0.1.
    """
    identity = _current.get()
    if identity is None:
        return None
    return identity.address


class ClientIdentityMiddleware:
    """Pure-ASGI middleware: resolve once, expose for the whole request.

    Pure ASGI (not BaseHTTPMiddleware) so the context variable is set in the
    same task that runs the endpoint.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        peer = None
        client = scope.get("client")
        if client:
            peer = client[0]
        headers = {
            key.decode("latin-1"): value.decode("latin-1")
            for key, value in scope.get("headers") or []
        }
        identity = resolve(peer, headers)
        token = _current.set(identity)
        try:
            await self.app(scope, receive, send)
        finally:
            _current.reset(token)
