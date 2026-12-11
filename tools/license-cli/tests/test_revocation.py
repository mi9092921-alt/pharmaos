"""The vendor half of revocation: sign a notice, and prove the API accepts it.

The two halves are separate packages on purpose (the CLI is the owner's machine,
the API is the pharmacy's), so the contract is proven the way the licence
contract already is: a file the CLI produced must verify through the API's
parser, byte for byte.
"""

import base64
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from pharmaos_license_cli.canonical import canonical_json_bytes
from pharmaos_license_cli.cli import main
from pharmaos_license_cli.keys import save_key_file
from pharmaos_license_cli.ledger import append_entry, read_entries
from pharmaos_license_cli.revocation import REVOCATION_FORMAT

api_revocation = pytest.importorskip(
    "pharmaos_api.licensing.revocation", reason="cross-vectors need the API package installed"
)

PASSPHRASE = b"correct horse battery staple"
KID = "testkid01"
HWID = "PHAR-AAAA-BBBB-CCCC-DDDD"


@pytest.fixture
def vendor(tmp_path: Path) -> tuple[Path, Path, Ed25519PrivateKey]:
    """An issuer key file (as `init` writes it) and an empty ledger."""
    key_file = tmp_path / "license-signing.key"
    seed = os.urandom(32)
    save_key_file(key_file, kid=KID, private_seed=seed, passphrase=PASSPHRASE)
    ledger = tmp_path / "ledger.jsonl"
    return key_file, ledger, Ed25519PrivateKey.from_private_bytes(seed)


def _issue_entry(ledger: Path, license_id: str = "LIC-2026-000042") -> None:
    now = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    append_entry(
        ledger,
        {
            "license_id": license_id,
            "customer": "صيدلية الاختبار",
            "hwid": HWID,
            "kind": "subscription",
            "issued_at": now,
            "valid_until": now,
            "features": [],
            "file": f"{license_id}.license",
            "kid": KID,
            "created_at": now,
        },
    )


def _revoke(key_file: Path, ledger: Path, out: Path, *extra: str) -> int:
    return main(
        [
            "--key-file",
            str(key_file),
            "--ledger",
            str(ledger),
            "revoke",
            "--license-id",
            "LIC-2026-000042",
            "--reason",
            "refund",
            "--out",
            str(out),
            *extra,
        ]
    )


def test_a_signed_notice_verifies_through_the_api_parser(vendor, monkeypatch) -> None:
    key_file, ledger, private_key = vendor
    _issue_entry(ledger)
    out = ledger.parent / "revoke.json"
    monkeypatch.setattr("pharmaos_license_cli.cli.keys_mod.prompt_passphrase", lambda confirm: PASSPHRASE)

    assert _revoke(key_file, ledger, out) == 0
    raw = out.read_bytes()

    notice = api_revocation.parse_revocation_notice(
        raw,
        public_key=private_key.public_key(),
        accepted_kids=frozenset({KID}),
    )
    assert notice.payload.license_id == "LIC-2026-000042"
    assert notice.payload.reason == "refund"
    assert notice.payload.hwid == HWID  # taken from the ledger, not typed
    assert notice.kid == KID

    # and the file is the canonical container the API signs
    import json

    document = json.loads(raw)
    assert document["format"] == REVOCATION_FORMAT
    assert len(base64.b64decode(document["signature"])) == 64


def test_an_unknown_licence_id_is_refused_unless_forced(vendor, monkeypatch) -> None:
    key_file, ledger, _ = vendor
    out = ledger.parent / "revoke.json"
    monkeypatch.setattr("pharmaos_license_cli.cli.keys_mod.prompt_passphrase", lambda confirm: PASSPHRASE)

    assert _revoke(key_file, ledger, out) == 1  # nothing issued under that id
    assert not out.exists()

    assert _revoke(key_file, ledger, out, "--force", "--hwid", HWID) == 0
    assert out.exists()


def test_verify_accepts_a_revocation_notice(vendor, monkeypatch, capsys) -> None:
    key_file, ledger, _ = vendor
    _issue_entry(ledger)
    out = ledger.parent / "revoke.json"
    monkeypatch.setattr("pharmaos_license_cli.cli.keys_mod.prompt_passphrase", lambda confirm: PASSPHRASE)
    assert _revoke(key_file, ledger, out) == 0
    capsys.readouterr()

    code = main(
        ["--key-file", str(key_file), "--ledger", str(ledger), "verify", "--file", str(out)]
    )
    printed = capsys.readouterr().out
    assert code == 0
    assert "revocation notice valid" in printed and "LIC-2026-000042" in printed

    # a notice edited after signing fails the same gate
    document = out.read_bytes().decode("utf-8").replace('"refund"', '"fraud"')
    out.write_text(document, encoding="utf-8")
    assert (
        main(["--key-file", str(key_file), "--ledger", str(ledger), "verify", "--file", str(out)])
        == 1
    )


def test_the_ledger_still_reads_back(vendor, monkeypatch) -> None:
    """Revoking does not corrupt the owner's CRM file."""
    key_file, ledger, _ = vendor
    _issue_entry(ledger)
    monkeypatch.setattr("pharmaos_license_cli.cli.keys_mod.prompt_passphrase", lambda confirm: PASSPHRASE)
    assert _revoke(key_file, ledger, ledger.parent / "revoke.json") == 0
    assert [entry["license_id"] for entry in read_entries(ledger)] == ["LIC-2026-000042"]
    assert canonical_json_bytes({"a": 1}) == b'{"a":1}'
