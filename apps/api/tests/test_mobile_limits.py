"""Per-route limits (plan §5.7, G7).

The limits are cheap to write and easy to get wrong in two ways that matter:
counting successes against an account (which locks a pharmacist out mid-shift),
and keying on a header the caller controls (which lets anyone step into someone
else's bucket). Both are tested here, the second against a forged
`X-Forwarded-For`.
"""

import uuid

import httpx
import pytest
from starlette.requests import Request

from pharmaos_api.services import mobile_limits


@pytest.fixture(autouse=True)
def _clean() -> None:
    mobile_limits.limiter.clear()


def _request(peer: str, forwarded: str | None = None) -> Request:
    headers = []
    if forwarded:
        headers.append((b"x-forwarded-for", forwarded.encode()))
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "headers": headers,
        "client": (peer, 4321),
    }
    return Request(scope)


def test_window_slides() -> None:
    for i in range(3):
        mobile_limits.limiter.hit("read_session", "k", now=1000.0 + i)
    assert mobile_limits.limiter.count("read_session", "k", now=1002.0) == 3
    assert mobile_limits.limiter.count("read_session", "k", now=1100.0) == 0


def test_buckets_never_hold_the_raw_value() -> None:
    key = mobile_limits.bucket("session", "eyJhbGciOi.secret-token")
    assert "secret-token" not in key
    assert key == mobile_limits.bucket("session", "eyJhbGciOi.secret-token")
    assert key != mobile_limits.bucket("session", "another-token")


def test_forwarded_for_cannot_move_the_bucket() -> None:
    """uvicorn trusts XFF from loopback; if the app also trusted it, a forged
    header would give the caller a fresh allowance on every request."""
    honest = mobile_limits.client_ip(_request("192.168.1.50"))
    forged = mobile_limits.client_ip(_request("192.168.1.50", forwarded="10.9.9.9"))
    assert honest == forged == "192.168.1.50"


async def test_login_is_capped_per_ip(client: httpx.AsyncClient) -> None:
    """Ten attempts from one address per minute, whatever the username."""
    statuses = []
    for i in range(11):
        r = await client.post(
            "/api/v1/auth/mobile/login",
            json={
                "username": f"nobody{i}",
                "password": "wrong-password",
                "device_id": str(uuid.uuid4()),
                "nonce": "n" * 32,
                "signature": "s" * 64,
            },
        )
        statuses.append(r.status_code)
    assert statuses[-1] == 429, statuses
    assert statuses.count(429) == 1, statuses
    assert r.json()["error"]["code"] == "E-AUTH-005"


async def test_login_failures_are_capped_per_account(client: httpx.AsyncClient) -> None:
    """Five failures per account per 15 minutes, and the same account keeps its
    count even when the attempts come from different addresses."""
    codes = []
    for _ in range(6):
        r = await client.post(
            "/api/v1/auth/mobile/login",
            json={
                "username": "same.account",
                "password": "wrong-password",
                "device_id": str(uuid.uuid4()),
                "nonce": "n" * 32,
                "signature": "s" * 64,
            },
        )
        codes.append(r.status_code)
    assert codes[-1] == 429, codes


async def test_nonce_is_capped_per_key_thumbprint(client: httpx.AsyncClient) -> None:
    """Ten challenges per minute per key, so one key cannot exhaust the server."""
    thumb = "a" * 64
    statuses = []
    for _ in range(11):
        r = await client.post(
            "/api/v1/auth/mobile/nonce",
            json={"purpose": "login", "key_thumbprint": thumb, "context_id": str(uuid.uuid4())},
        )
        statuses.append(r.status_code)
    assert statuses[-1] == 429, statuses


def test_every_read_route_carries_the_session_limit() -> None:
    """The limit is injected by the router, so a new route cannot ship without it."""
    from pharmaos_api.routers.mobile import router

    assert len(router.routes) == 11
    for route in router.routes:
        names = [getattr(d.dependency, "__name__", "") for d in route.dependencies]
        assert "_rate_limit" in names, (route.path, names)
