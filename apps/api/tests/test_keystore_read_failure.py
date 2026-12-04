"""A failed keyring READ in production is an error, never 'secret missing'."""

import pytest
from keyring.errors import KeyringError

from pharmaos_api.security import keystore


class _ProdSettings:
    is_production = True


def _boom(name: str) -> str | None:
    raise KeyringError("backend locked")


def test_production_read_failure_raises_not_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(keystore, "_keyring_read", _boom)
    monkeypatch.setattr(keystore, "get_settings", lambda: _ProdSettings())
    with pytest.raises(keystore.KeystoreUnavailableError):
        keystore.get_secret("ENCRYPTION_KEY")
    with pytest.raises(keystore.KeystoreUnavailableError):
        keystore.get_clock_hmac_key()


def test_production_absent_secret_is_still_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(keystore, "_keyring_read", lambda name: None)
    monkeypatch.setattr(keystore, "get_settings", lambda: _ProdSettings())
    assert keystore.get_secret("ENCRYPTION_KEY") is None
