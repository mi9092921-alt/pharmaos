"""Who the API thinks is calling, behind the till gateway.

DB-free: no Postgres, no Caddy, no LAN. Every test drives the resolver, the
login limiter or the audit fallback directly, because that is where the till
identity is decided.

Behind the gateway every till arrives from 127.0.0.1, so the peer alone cannot
say which till a request came from: login limiting would put them all in one
bucket and every audit row would say 127.0.0.1. Design and limits:
docs/multi-till-lan-design-ar.md.
"""

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from starlette.requests import Request
from starlette.testclient import TestClient

from pharmaos_api import middleware
from pharmaos_api.security import client_identity
from pharmaos_api.services import mobile_limits

SECRET = "gw-secret-for-tests"  # noqa: S105  (a test fixture, not a credential)


@pytest.fixture(autouse=True)
def gateway_secret(monkeypatch):
    monkeypatch.setattr(client_identity, "_gateway_token", lambda: SECRET)


def _request(peer: str = "127.0.0.1", **headers: str) -> Request:
    raw = [
        (key.replace("_", "-").lower().encode("latin-1"), value.encode("latin-1"))
        for key, value in headers.items()
    ]
    return Request(
        {
            "type": "http",
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/api/v1/auth/login",
            "raw_path": b"/api/v1/auth/login",
            "query_string": b"",
            "root_path": "",
            "headers": raw,
            "client": (peer, 50000),
            "server": ("127.0.0.1", 8000),
        }
    )


# --- the trust rule -------------------------------------------------------


def test_a_direct_client_keeps_its_own_address() -> None:
    """A LAN machine that connects to the API itself is not trusted, even when
    it sends a perfectly well-formed gateway header pair."""
    identity = client_identity.resolve(
        "192.168.1.50",
        {
            client_identity.GATEWAY_TOKEN_HEADER: SECRET,
            client_identity.TILL_CLIENT_HEADER: "192.168.1.99",
        },
    )
    assert identity.address == "192.168.1.50"
    assert identity.trusted is False


def test_the_gateway_address_is_used_when_the_secret_matches() -> None:
    identity = client_identity.resolve(
        "127.0.0.1",
        {
            client_identity.GATEWAY_TOKEN_HEADER: SECRET,
            client_identity.TILL_CLIENT_HEADER: "192.168.1.44",
        },
    )
    assert identity.address == "192.168.1.44"
    assert identity.trusted is True


def test_a_till_header_without_the_secret_is_ignored() -> None:
    """The exact case the header existed for and nothing checked."""
    identity = client_identity.resolve(
        "127.0.0.1", {client_identity.TILL_CLIENT_HEADER: "192.168.1.44"}
    )
    assert identity.address == "127.0.0.1"
    assert identity.trusted is False


def test_a_wrong_secret_is_ignored() -> None:
    identity = client_identity.resolve(
        "127.0.0.1",
        {
            client_identity.GATEWAY_TOKEN_HEADER: "not-the-secret",
            client_identity.TILL_CLIENT_HEADER: "192.168.1.44",
        },
    )
    assert identity.address == "127.0.0.1"
    assert identity.trusted is False


def test_a_missing_secret_fails_closed(monkeypatch) -> None:
    monkeypatch.setattr(client_identity, "_gateway_token", lambda: None)
    identity = client_identity.resolve(
        "127.0.0.1",
        {
            client_identity.GATEWAY_TOKEN_HEADER: "",
            client_identity.TILL_CLIENT_HEADER: "192.168.1.44",
        },
    )
    assert identity.address == "127.0.0.1"
    assert identity.trusted is False


def test_a_nonsense_client_address_is_ignored() -> None:
    for value in ("not-an-ip", "192.168.1.44, 10.0.0.1", "  "):
        identity = client_identity.resolve(
            "127.0.0.1",
            {
                client_identity.GATEWAY_TOKEN_HEADER: SECRET,
                client_identity.TILL_CLIENT_HEADER: value,
            },
        )
        assert identity.address == "127.0.0.1", value


def test_x_forwarded_for_is_never_used() -> None:
    identity = client_identity.resolve("127.0.0.1", {"x-forwarded-for": "10.9.8.7"})
    assert identity.address == "127.0.0.1"


def test_an_ipv6_loopback_peer_is_accepted() -> None:
    identity = client_identity.resolve(
        "::1",
        {
            client_identity.GATEWAY_TOKEN_HEADER: SECRET,
            client_identity.TILL_CLIENT_HEADER: "192.168.1.44",
        },
    )
    assert identity.address == "192.168.1.44"


# --- the limits that read it ---------------------------------------------


def test_the_login_bucket_separates_tills_behind_the_gateway() -> None:
    first = client_identity.login_bucket_key(
        _request(
            **{
                "x_pharmaos_gateway_token": SECRET,
                "x_pharmaos_till_client": "192.168.1.44",
            }
        )
    )
    second = client_identity.login_bucket_key(
        _request(
            **{
                "x_pharmaos_gateway_token": SECRET,
                "x_pharmaos_till_client": "192.168.1.45",
            }
        )
    )
    assert first != second
    assert first.endswith(":/api/v1/auth/login")


def test_the_login_bucket_is_one_bucket_without_the_gateway_secret(monkeypatch) -> None:
    monkeypatch.setattr(client_identity, "_gateway_token", lambda: None)
    first = client_identity.login_bucket_key(_request(**{"x_pharmaos_till_client": "192.168.1.44"}))
    second = client_identity.login_bucket_key(
        _request(**{"x_pharmaos_till_client": "192.168.1.45"})
    )
    assert first == second


def test_mobile_limits_uses_the_same_address() -> None:
    request = _request(
        **{
            "x_pharmaos_gateway_token": SECRET,
            "x_pharmaos_till_client": "192.168.1.44",
        }
    )
    assert mobile_limits.client_ip(request) == "192.168.1.44"


# --- what the audit row records ------------------------------------------


def test_audit_has_no_address_outside_a_request() -> None:
    """A scheduler or CLI write has no request: NULL, not 127.0.0.1."""
    assert client_identity.effective_address() is None


def test_the_middleware_binds_the_address_for_the_whole_request() -> None:
    app = FastAPI()

    @app.get("/whoami")
    def whoami() -> dict[str, str | None]:
        identity = client_identity.current()
        return {
            "address": client_identity.effective_address(),
            "trusted": str(bool(identity and identity.trusted)),
        }

    app.add_middleware(client_identity.ClientIdentityMiddleware)
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        behind = client.get(
            "/whoami",
            headers={
                client_identity.GATEWAY_TOKEN_HEADER: SECRET,
                client_identity.TILL_CLIENT_HEADER: "192.168.1.44",
            },
        ).json()
        direct = client.get("/whoami").json()
    assert behind == {"address": "192.168.1.44", "trusted": "True"}
    assert direct == {"address": "127.0.0.1", "trusted": "False"}


# --- the login limiter end to end ----------------------------------------


def _login_app() -> FastAPI:
    app = FastAPI()

    @app.post("/api/v1/auth/login")
    def login() -> dict[str, bool]:
        return {"ok": True}

    app.add_middleware(middleware.LoginRateLimitMiddleware)
    return app


def test_one_tills_bad_logins_do_not_lock_out_the_other(monkeypatch) -> None:
    """The reported defect: with two tills behind one gateway, exhausting the
    limit from till A must leave till B able to sign in."""
    monkeypatch.setattr(
        middleware, "get_settings", lambda: SimpleNamespace(login_rate_limit_per_minute=2)
    )
    till_a = {
        client_identity.GATEWAY_TOKEN_HEADER: SECRET,
        client_identity.TILL_CLIENT_HEADER: "192.168.1.44",
    }
    till_b = {
        client_identity.GATEWAY_TOKEN_HEADER: SECRET,
        client_identity.TILL_CLIENT_HEADER: "192.168.1.45",
    }
    with TestClient(_login_app(), client=("127.0.0.1", 50000)) as client:
        assert client.post("/api/v1/auth/login", headers=till_a).status_code == 200
        assert client.post("/api/v1/auth/login", headers=till_a).status_code == 200
        assert client.post("/api/v1/auth/login", headers=till_a).status_code == 429
        assert client.post("/api/v1/auth/login", headers=till_b).status_code == 200


def test_a_forged_till_header_still_shares_one_bucket(monkeypatch) -> None:
    """Fail closed: without the gateway secret the limiter is back to the peer,
    so a client cannot dodge the limit by inventing a till address."""
    monkeypatch.setattr(
        middleware, "get_settings", lambda: SimpleNamespace(login_rate_limit_per_minute=2)
    )
    monkeypatch.setattr(client_identity, "_gateway_token", lambda: None)
    with TestClient(_login_app(), client=("127.0.0.1", 50000)) as client:
        for till in ("192.168.1.44", "192.168.1.45", "192.168.1.46"):
            response = client.post(
                "/api/v1/auth/login",
                headers={client_identity.TILL_CLIENT_HEADER: till},
            )
            if till == "192.168.1.46":
                assert response.status_code == 429
