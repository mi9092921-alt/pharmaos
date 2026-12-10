"""The multi-till gateway (opt-in): the same TLS edge, a wider surface.

What this proves without a LAN or a second machine:
  * the gateway refuses to be generated without an allowlist (fail-closed), and
    without a leaf there is nothing to serve;
  * the generated config proxies the WEB APP only for allowed addresses, keeps
    the API on loopback (health aside) and publishes no admin route;
  * the settings refuse a LAN till session without Secure cookies.

Design: docs/multi-till-lan-design-ar.md.
"""

import pytest

from pharmaos_api.config import ConfigError, Settings
from pharmaos_api.services import pki_service


def _leaf(tmp_path):
    pki_service.init_root(tmp_path)
    pki_service.issue_leaf(tmp_path, hosts=["192.168.1.10"])
    return tmp_path


def test_till_gateway_refuses_an_empty_allowlist(tmp_path) -> None:
    with pytest.raises(pki_service.PkiError, match="no allowed addresses"):
        pki_service.till_caddyfile(_leaf(tmp_path), allowed_cidrs=[])


def test_till_gateway_refuses_blank_allowlist_entries(tmp_path) -> None:
    with pytest.raises(pki_service.PkiError, match="no allowed addresses"):
        pki_service.till_caddyfile(_leaf(tmp_path), allowed_cidrs=["", "   "])


def test_till_gateway_needs_a_leaf(tmp_path) -> None:
    pki_service.init_root(tmp_path)
    with pytest.raises(pki_service.PkiError, match="pki issue-leaf"):
        pki_service.till_caddyfile(tmp_path, allowed_cidrs=["192.168.1.0/24"])


def test_till_gateway_proxies_the_web_app_only_for_allowed_tills(tmp_path) -> None:
    conf = pki_service.till_caddyfile(
        _leaf(tmp_path),
        allowed_cidrs=["192.168.1.0/24", " 192.168.1.44 "],
        gateway_token="gw-token-for-tests",
    )
    # the allowlist is the access model, trimmed and in order
    assert "@tills remote_ip 192.168.1.0/24 192.168.1.44" in conf
    # the LAN speaks to the web server, never to the API
    assert "reverse_proxy 127.0.0.1:3000" in conf
    assert conf.count("reverse_proxy 127.0.0.1:8000") == 2  # health + health/ready
    assert "header_up X-PharmaOS-Till-Client {http.request.remote.host}" in conf
    # the proof that the address came through this gateway, not a client header
    assert "header_up X-PharmaOS-Gateway-Token gw-token-for-tests" in conf
    assert "header_up X-Forwarded-Proto https" in conf
    # anything off the allowlist falls through to the same 404 the mobile edge uses
    assert 'respond "Not found" 404' in conf
    # no admin surface published by the edge
    assert "/api/v1/users" not in conf
    assert "/api/v1/settings" not in conf
    assert str(tmp_path / "gateway-chain.crt") in conf


def test_till_gateway_requires_secure_cookies() -> None:
    with pytest.raises(ConfigError, match="COOKIE_SECURE"):
        Settings(
            pharmaos_env="production",
            till_gateway_enabled=True,
            cookie_secure=False,
            database_url="postgresql://u:p@127.0.0.1:5432/db",
        )


def test_till_gateway_is_off_by_default() -> None:
    settings = Settings(
        pharmaos_env="development",
        cookie_secure=False,
        database_url="postgresql://u:p@127.0.0.1:5432/db",
    )
    assert settings.till_gateway_enabled is False
    assert settings.till_allowed_cidrs == ""


def test_till_gateway_refuses_to_be_written_without_the_gateway_secret(tmp_path) -> None:
    """Without the secret the API would ignore every client address the
    gateway sends, so the file is refused rather than written useless."""
    with pytest.raises(pki_service.PkiError, match="gateway secret"):
        pki_service.till_caddyfile(_leaf(tmp_path), allowed_cidrs=["192.168.1.0/24"])


def test_the_two_gateways_default_to_different_ports(tmp_path) -> None:
    base = _leaf(tmp_path)
    mobile = pki_service.caddyfile(base)
    till = pki_service.till_caddyfile(
        base, allowed_cidrs=["192.168.1.0/24"], gateway_token="gw-token-for-tests"
    )
    assert ":8443 {" in mobile
    assert ":9443 {" in till


def test_enabling_the_till_gateway_on_the_mobile_port_is_refused() -> None:
    with pytest.raises(ConfigError, match="same address"):
        Settings(
            pharmaos_env="production",
            cookie_secure=True,
            database_url="postgresql://u:p@127.0.0.1:5432/db",
            till_gateway_enabled=True,
            till_gateway_listen=":8443",
        )


def test_the_till_gateway_defaults_away_from_the_mobile_port() -> None:
    settings = Settings(
        pharmaos_env="production",
        cookie_secure=True,
        database_url="postgresql://u:p@127.0.0.1:5432/db",
        till_gateway_enabled=True,
    )
    assert settings.till_gateway_listen == ":9443"
    assert settings.mobile_gateway_listen == ":8443"


def test_the_same_port_on_two_different_hosts_is_allowed() -> None:
    settings = Settings(
        pharmaos_env="production",
        cookie_secure=True,
        database_url="postgresql://u:p@127.0.0.1:5432/db",
        till_gateway_enabled=True,
        till_gateway_listen="127.0.0.1:8443",
        mobile_gateway_listen="192.168.1.10:8443",
    )
    assert settings.till_gateway_listen == "127.0.0.1:8443"
