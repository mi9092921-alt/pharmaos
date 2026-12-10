"""The app's own PKI: one P-256 root the phones pin, and a short-lived leaf for
the LAN gateway (plan §4.5, §5.2, D18-B).

Why it lives here rather than in the installer: the phone pins the ROOT at
pairing time and refuses any other chain, so the root must exist before the
first QR can be drawn, and the leaf must be re-issuable on demand when the
gateway address changes. Both are operations on files the operator owns, so they
are CLI commands with JSON output, not a background service.

Key handling: P-256, written 0600 next to the certificates, never printed. The
root key is only read by `issue-leaf`; the leaf key is only read by the gateway.
"""

import datetime as dt
import json
import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

ROOT_CN = "PharmaOS Root CA"
ROOT_DAYS = 3650  # the anchor the phones pin: long-lived, offline, under SYSTEM
LEAF_DAYS = 90  # D18-B: a stolen leaf expires in a quarter, not in a year


class PkiError(RuntimeError):
    """A PKI operation failed in a way the operator must see, not a stack trace."""


@dataclass(frozen=True)
class PkiPaths:
    base: Path

    @property
    def root_key(self) -> Path:
        return self.base / "root.key"

    @property
    def root_cert(self) -> Path:
        return self.base / "root.crt"

    @property
    def leaf_key(self) -> Path:
        return self.base / "gateway.key"

    @property
    def leaf_cert(self) -> Path:
        return self.base / "gateway.crt"

    @property
    def leaf_chain(self) -> Path:
        return self.base / "gateway-chain.crt"


def paths(base: Path | str) -> PkiPaths:
    return PkiPaths(Path(base))


def _write_private(path: Path, data: bytes) -> None:
    path.write_bytes(data)
    os.chmod(path, 0o600)


def _key_pem(key: ec.EllipticCurvePrivateKey) -> bytes:
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )


def _cert_pem(cert: x509.Certificate) -> bytes:
    return cert.public_bytes(serialization.Encoding.PEM)


def init_root(base: Path | str, *, force: bool = False, days: int = ROOT_DAYS) -> dict[str, Any]:
    """Create the root key + self-signed CA certificate. Refuses to overwrite."""
    p = paths(base)
    p.base.mkdir(parents=True, exist_ok=True)
    if (p.root_cert.exists() or p.root_key.exists()) and not force:
        raise PkiError(f"a root already exists in {p.base} (pass --force to replace it)")
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name(
        [
            x509.NameAttribute(NameOID.COMMON_NAME, ROOT_CN),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "PharmaOS"),
        ]
    )
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=days))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=False,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(key, hashes.SHA256())
    )
    _write_private(p.root_key, _key_pem(key))
    p.root_cert.write_bytes(_cert_pem(cert))
    return {
        "root_cert": str(p.root_cert),
        "root_key": str(p.root_key),
        "not_after": cert.not_valid_after_utc.isoformat(),
        "spki_sha256": spki_sha256(cert),
    }


def spki_sha256(cert: x509.Certificate) -> str:
    import hashlib

    spki = cert.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return hashlib.sha256(spki).hexdigest()


def issue_leaf(base: Path | str, *, hosts: list[str], days: int = LEAF_DAYS) -> dict[str, Any]:
    """Issue the gateway leaf for `hosts` (IPs and/or DNS names), signed by the root."""
    if not hosts:
        raise PkiError("at least one host (LAN IP or DNS name) is required")
    p = paths(base)
    if not p.root_cert.is_file() or not p.root_key.is_file():
        raise PkiError(f"no root in {p.base}: run `pki init` first")
    root_key = serialization.load_pem_private_key(p.root_key.read_bytes(), password=None)
    root_cert = x509.load_pem_x509_certificate(p.root_cert.read_bytes())
    if not isinstance(root_key, ec.EllipticCurvePrivateKey):
        raise PkiError("the root key is not an EC key")

    san: list[x509.GeneralName] = []
    cn = hosts[0]
    for host in hosts:
        try:
            import ipaddress

            san.append(x509.IPAddress(ipaddress.ip_address(host)))
        except ValueError:
            san.append(x509.DNSName(host))

    key = ec.generate_private_key(ec.SECP256R1())
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(
            x509.Name(
                [
                    x509.NameAttribute(NameOID.COMMON_NAME, cn),
                    x509.NameAttribute(NameOID.ORGANIZATION_NAME, "PharmaOS"),
                ]
            )
        )
        .issuer_name(root_cert.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=days))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.SubjectAlternativeName(san), critical=False)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=False,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(root_key.public_key()),
            critical=False,
        )
        .sign(root_key, hashes.SHA256())
    )
    _write_private(p.leaf_key, _key_pem(key))
    p.leaf_cert.write_bytes(_cert_pem(cert))
    # Caddy wants the leaf first and the root after it in one file.
    p.leaf_chain.write_bytes(_cert_pem(cert) + _cert_pem(root_cert))
    return {
        "leaf_cert": str(p.leaf_cert),
        "leaf_key": str(p.leaf_key),
        "chain": str(p.leaf_chain),
        "hosts": hosts,
        "not_after": cert.not_valid_after_utc.isoformat(),
        "days": days,
        "gateway_url": f"https://{cn}:8443",
    }


def status(base: Path | str) -> dict[str, Any]:
    """What the desktop and the operator need to know, without reading files by hand."""
    p = paths(base)
    out: dict[str, Any] = {"dir": str(p.base), "root": None, "leaf": None}
    if p.root_cert.is_file():
        root = x509.load_pem_x509_certificate(p.root_cert.read_bytes())
        out["root"] = {
            "subject": root.subject.rfc4514_string(),
            "not_after": root.not_valid_after_utc.isoformat(),
            "days_left": (root.not_valid_after_utc - dt.datetime.now(dt.UTC)).days,
            "spki_sha256": spki_sha256(root),
            "is_ca": root.extensions.get_extension_for_class(x509.BasicConstraints).value.ca,
        }
    if p.leaf_cert.is_file():
        leaf = x509.load_pem_x509_certificate(p.leaf_cert.read_bytes())
        try:
            san = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
            hosts = [str(n.value) for n in san]
        except x509.ExtensionNotFound:
            hosts = []
        out["leaf"] = {
            "subject": leaf.subject.rfc4514_string(),
            "hosts": hosts,
            "not_after": leaf.not_valid_after_utc.isoformat(),
            "days_left": (leaf.not_valid_after_utc - dt.datetime.now(dt.UTC)).days,
        }
    return out


def caddyfile(base: Path | str, *, listen: str = ":8443", upstream: str = "127.0.0.1:8000") -> str:
    """The gateway config: TLS with our own leaf, and ONLY the mobile surface.

    The admin surface stays on 127.0.0.1:8000 where the desktop already is; the
    LAN never sees a settings, finance or user route (plan §4.3).
    """
    p = paths(base)
    if not p.leaf_chain.is_file():
        raise PkiError(f"no leaf in {p.base}: run `pki issue-leaf` first")
    return f"""# Generated by `pharmaos-api pki caddyfile` — PharmaOS mobile gateway (plan §4.3).
# TLS is our own leaf; the phone trusts only the PharmaOS root it was paired with.
{{
\tauto_https off
\tadmin off
}}

{listen} {{
\ttls {p.leaf_chain} {p.leaf_key}

\t# Health for the installer's gate check. Readiness too: the installer needs
\t# to tell "up" from "usable", and both answer with status only.
\thandle /api/v1/health {{
\t\treverse_proxy {upstream}
\t}}
\thandle /api/v1/health/ready {{
\t\treverse_proxy {upstream}
\t}}

\t# Mobile read routes + the mobile auth surface + pairing.
\thandle /api/v1/mobile/* {{
\t\treverse_proxy {upstream}
\t}}
\thandle /api/v1/auth/mobile/* {{
\t\treverse_proxy {upstream}
\t}}

\t# Everything else (settings, users, finance, reports) is not on the LAN.
\thandle {{
\t\trespond "Not found" 404
\t}}
}}
"""


def till_caddyfile(
    base: Path | str,
    *,
    listen: str = ":9443",
    web_upstream: str = "127.0.0.1:3000",
    api_upstream: str = "127.0.0.1:8000",
    allowed_cidrs: Sequence[str] = (),
    gateway_token: str = "",
) -> str:
    """The multi-till gateway: same TLS terminator, a wider surface.

    Unlike the mobile gateway this one proxies the WEB APP, because a second
    till runs in a browser. The API still listens on 127.0.0.1 only
    (CLAUDE.md): the web server reaches it over its own loopback proxy, so the
    LAN never speaks to the API directly and no admin route is published here.

    ``allowed_cidrs`` is the whole access model of this phase: an address that
    is not on it falls through to the same 404 the mobile gateway gives the
    admin surface. Revoking a till means removing its address and reloading
    Caddy. An empty allowlist is refused rather than written, because a
    gateway that lets everyone in is exactly what must not ship by accident.

    Every proxied request carries the client address Caddy saw and the gateway
    secret. That is what lets the API tell one till from another, since they all
    arrive from 127.0.0.1. The API ignores both headers unless the peer is
    loopback and the secret matches, so the token is not access control: it is
    the proof that the request really came through this gateway. Caddy's
    `header_up` replaces any value the client sent, so a forged token cannot
    ride along next to ours.

    The token ends up in the generated file, so keep that file readable only by
    the service account (0600). Rotating it means re-running this command with
    the new secret and reloading Caddy.
    """
    p = paths(base)
    if not p.leaf_chain.is_file():
        raise PkiError(f"no leaf in {p.base}: run `pki issue-leaf` first")
    allow = [c.strip() for c in allowed_cidrs if c.strip()]
    if not allow:
        raise PkiError(
            "refusing to write a till gateway with no allowed addresses: pass at "
            "least one --allow CIDR/IP (an empty allowlist would expose the counter "
            "surface to every device on the LAN)"
        )
    token = gateway_token.strip()
    if not token:
        raise PkiError(
            "refusing to write a till gateway without the gateway secret: the API "
            "would ignore every client address it sends (see "
            "security/client_identity.py). Pass the value from the keystore "
            "(TILL_GATEWAY_TOKEN)."
        )
    matcher = " ".join(allow)
    return f"""# Generated by `pharmaos-api pki till-caddyfile` — PharmaOS multi-till gateway.
# Opt-in: docs/multi-till-lan-design-ar.md. TLS is our own leaf; the API stays
# on loopback and is only reached through the local web server.
{{
\tauto_https off
\tadmin off
}}

{listen} {{
\ttls {p.leaf_chain} {p.leaf_key}

\t# Only registered tills get past the edge. Anything else is a 404.
\t@tills remote_ip {matcher}

\t# Health stays open for the installer's gate check (status only).
\thandle /api/v1/health {{
\t\treverse_proxy {api_upstream}
\t}}
\thandle /api/v1/health/ready {{
\t\treverse_proxy {api_upstream}
\t}}

\thandle @tills {{
\t\treverse_proxy {web_upstream} {{
\t\t\t# The web server forwards /api/v1 to the loopback API itself, so this
\t\t\t# header is the only record of which till a request came from.
\t\t\theader_up X-PharmaOS-Till-Client {{http.request.remote.host}}
\t\t\t# The proof that the address above came from this gateway. header_up
\t\t\t# replaces whatever the client sent, so a forged token cannot ride
\t\t\t# along next to ours.
\t\t\theader_up X-PharmaOS-Gateway-Token {token}
\t\t\theader_up X-Forwarded-Proto https
\t\t}}
\t}}

\thandle {{
\t\trespond "Not found" 404
\t}}
}}
"""


def dumps(data: Any) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False)
