"""A keystore failure at boot is reported as DIAGNOSTIC_DEVICE_KEYSTORE (fail closed),
not the generic license-evaluation diagnostic."""

import pytest

from pharmaos_api import main
from pharmaos_api.licensing import runtime
from pharmaos_api.security.keystore import KeystoreUnavailableError


async def test_keystore_failure_gets_keystore_diagnostic(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _boom(*_a: object, **_k: object) -> None:
        raise KeystoreUnavailableError("keystore read failed for DB_PASSWORD")

    monkeypatch.setattr("pharmaos_api.licensing.state.evaluate_license", _boom)
    monkeypatch.setattr("pharmaos_api.licensing.vendor_key.vendor_public_key", lambda: object())
    monkeypatch.setattr("pharmaos_api.licensing.hwid.compute_hwid", lambda: "PHAR-TEST-1")
    captured: list[runtime.LicenseRuntimeState] = []
    monkeypatch.setattr(runtime, "set_state", captured.append)
    await main._boot_license_evaluation()
    assert captured, "boot must publish a state"
    assert captured[-1].status == runtime.STATUS_ERROR
    assert captured[-1].diagnostic == runtime.DIAGNOSTIC_DEVICE_KEYSTORE
    assert captured[-1].hwid == "PHAR-TEST-1"
