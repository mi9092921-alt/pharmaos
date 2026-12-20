"""The app's own PKI (plan §4.5, D18-B) — the anchor the phones pin.

What this proves without a Windows host or a device:
  * the root is a CA and its key is written 0600;
  * a leaf issued for a LAN IP chains to that root, carries the IP as a SAN,
    has serverAuth EKU and lives about 90 days (D18-B), not a year;
  * `status` reports what the desktop shows, and `caddyfile` exposes only the
    mobile surface with our own leaf.
"""

import datetime as dt
import json
import stat

import pytest
from cryptography import x509
from cryptography.x509.oid import ExtendedKeyUsageOID

from pharmaos_api.services import pki_service


def test_init_creates_a_ca_and_keeps_the_key_private(tmp_path) -> None:
    info = pki_service.init_root(tmp_path)
    root = x509.load_pem_x509_certificate((tmp_path / "root.crt").read_bytes())
    assert root.extensions.get_extension_for_class(x509.BasicConstraints).value.ca is True
    assert pki_service.ROOT_CN in root.subject.rfc4514_string()
    mode = stat.S_IMODE((tmp_path / "root.key").stat().st_mode)
    assert mode == 0o600, oct(mode)
    assert info["spki_sha256"] == pki_service.spki_sha256(root)


def test_init_refuses_to_overwrite_a_root(tmp_path) -> None:
    pki_service.init_root(tmp_path)
    with pytest.raises(pki_service.PkiError, match="already exists"):
        pki_service.init_root(tmp_path)


def test_leaf_chains_to_the_root_and_carries_the_lan_address(tmp_path) -> None:
    pki_service.init_root(tmp_path)
    info = pki_service.issue_leaf(tmp_path, hosts=["192.168.1.10", "pharmaos.local"])
    root = x509.load_pem_x509_certificate((tmp_path / "root.crt").read_bytes())
    leaf = x509.load_pem_x509_certificate((tmp_path / "gateway.crt").read_bytes())

    # signature actually verifies against the root's key
    root.public_key().verify(
        leaf.signature,
        leaf.tbs_certificate_bytes,
        ec_ecdsa(leaf),
    )
    assert leaf.issuer == root.subject

    san = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert "192.168.1.10" in [str(n.value) for n in san]
    assert "pharmaos.local" in [str(n.value) for n in san]
    eku = leaf.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    assert ExtendedKeyUsageOID.SERVER_AUTH in eku

    days = (leaf.not_valid_after_utc - dt.datetime.now(dt.UTC)).days
    assert 85 <= days <= 91, days  # D18-B: a quarter, not a year
    assert info["gateway_url"] == "https://192.168.1.10:8443"
    # the chain file is leaf-then-root, which is what Caddy wants
    chain = (tmp_path / "gateway-chain.crt").read_text()
    assert chain.index("BEGIN CERTIFICATE") < chain.rindex("BEGIN CERTIFICATE")


def ec_ecdsa(cert: x509.Certificate):
    from cryptography.hazmat.primitives.asymmetric import ec

    return ec.ECDSA(cert.signature_hash_algorithm)


def test_issue_leaf_needs_a_root_first(tmp_path) -> None:
    with pytest.raises(pki_service.PkiError, match="pki init"):
        pki_service.issue_leaf(tmp_path, hosts=["192.168.1.10"])


def test_status_reports_expiry_and_hosts(tmp_path) -> None:
    pki_service.init_root(tmp_path)
    pki_service.issue_leaf(tmp_path, hosts=["192.168.1.10"])
    out = pki_service.status(tmp_path)
    assert out["root"]["is_ca"] is True
    assert out["root"]["days_left"] > 3000
    assert out["leaf"]["hosts"] == ["192.168.1.10"]
    assert 85 <= out["leaf"]["days_left"] <= 91


def test_caddyfile_exposes_only_the_mobile_surface(tmp_path) -> None:
    pki_service.init_root(tmp_path)
    pki_service.issue_leaf(tmp_path, hosts=["192.168.1.10"])
    conf = pki_service.caddyfile(tmp_path)
    assert ":8443" in conf
    assert "reverse_proxy 127.0.0.1:8000" in conf
    assert "/api/v1/mobile/*" in conf
    assert "/api/v1/auth/mobile/*" in conf
    assert "/api/v1/health" in conf
    assert 'respond "Not found" 404' in conf
    # the admin surface must not be reachable through the gateway
    assert "/api/v1/users" not in conf
    assert "/api/v1/settings" not in conf
    assert str(tmp_path / "gateway-chain.crt") in conf


def test_cli_init_issue_and_status(tmp_path, capsys) -> None:
    """The operator path: three commands, JSON out, no traceback on misuse."""
    from pharmaos_api.cli import main

    assert main(["pki", "init", "--dir", str(tmp_path)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["spki_sha256"]

    assert main(["pki", "issue-leaf", "--dir", str(tmp_path), "--host", "10.0.0.5"]) == 0
    leaf = json.loads(capsys.readouterr().out)
    assert leaf["gateway_url"] == "https://10.0.0.5:8443"

    assert main(["pki", "status", "--dir", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out)["leaf"]["hosts"] == ["10.0.0.5"]

    assert main(["pki", "caddyfile", "--dir", str(tmp_path)]) == 0
    assert ":8443" in capsys.readouterr().out

    # a second init is a clean refusal, not a stack trace
    assert main(["pki", "init", "--dir", str(tmp_path)]) == 1
    assert "already exists" in capsys.readouterr().err
