"""G16: an old build is refused at login and refresh, not merely hidden (§7.4).

The gate is only useful if it runs before anything expensive happens, so the
first test is ordering rather than behaviour: the check comes before the nonce is
consumed, or a stale app burns a challenge it cannot use and then fails for the
wrong reason.
"""

import pathlib

import pytest

from pharmaos_api.config import get_settings
from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.services import mobile_auth

MOBILE_AUTH = (
    pathlib.Path(__file__).resolve().parents[1]
    / "src"
    / "pharmaos_api"
    / "services"
    / "mobile_auth.py"
)


@pytest.fixture
def min_version(monkeypatch: pytest.MonkeyPatch):
    """Set the floor without touching the process environment."""

    def _set(value: str) -> None:
        settings = get_settings()
        monkeypatch.setattr(settings, "min_app_version", value, raising=False)

    return _set


def test_version_parsing() -> None:
    assert mobile_auth._version_tuple("1.2.3") == (1, 2, 3)
    assert mobile_auth._version_tuple("1.2") == (1, 2, 0)
    assert mobile_auth._version_tuple("7") == (7, 0, 0)
    assert mobile_auth._version_tuple("1.2.3-beta.4") == (1, 2, 3)
    assert mobile_auth._version_tuple(" 1.2.3 ") == (1, 2, 3)
    assert mobile_auth._version_tuple("v1.2.3") is None
    assert mobile_auth._version_tuple("") is None
    assert mobile_auth._version_tuple(None) is None


def test_no_floor_means_no_gate(min_version) -> None:
    min_version("")
    mobile_auth.ensure_app_version("0.0.1")
    mobile_auth.ensure_app_version(None)


def test_old_build_is_refused_with_426(min_version) -> None:
    min_version("1.2.0")
    with pytest.raises(ApiError) as err:
        mobile_auth.ensure_app_version("1.1.9")
    assert err.value.code == ErrorCode.MOB_APP_OUTDATED
    assert err.value.http_status == 426
    assert err.value.details == {"min_app_version": "1.2.0", "app_version": "1.1.9"}


def test_current_and_newer_builds_pass(min_version) -> None:
    min_version("1.2.0")
    mobile_auth.ensure_app_version("1.2.0")
    mobile_auth.ensure_app_version("1.2")
    mobile_auth.ensure_app_version("1.3.0")


def test_silent_build_is_treated_as_old(min_version) -> None:
    """A build that cannot say what it is cannot be shown to be current."""
    min_version("1.0.0")
    with pytest.raises(ApiError) as err:
        mobile_auth.ensure_app_version(None)
    assert err.value.code == ErrorCode.MOB_APP_OUTDATED


def test_broken_floor_does_not_lock_the_pharmacy_out(min_version) -> None:
    min_version("not-a-version")
    mobile_auth.ensure_app_version("0.0.1")


def test_gate_runs_at_login_and_refresh_before_the_nonce() -> None:
    source = MOBILE_AUTH.read_text(encoding="utf-8")
    login = source[source.index("async def login(") : source.index("async def refresh(")]
    assert login.index("ensure_app_version(app_version)") < login.index("consume_nonce(")
    refresh = source[source.index("async def refresh(") :]
    assert refresh.index("ensure_app_version(app_version)") < refresh.index("consume_nonce(")
