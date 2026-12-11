"""The till gateway's allowlist is the till registry, and a revocation lands.

What this proves without a LAN or a second machine:
  * the generated config admits the active tills and nobody else, and the file is
    0600;
  * taking a till out of service rewrites the config and reloads the gateway in
    the same request, so the revocation is enforcement, not a status badge;
  * every refusal (gateway off, no secret, no active till, an address the gateway
    cannot match, no installed reload helper) happens before anything is written,
    and a reload that fails restores the previous file and rolls the row back;
  * a reload that succeeds but a commit that fails puts the previous config back
    and restarts the gateway on it, so the edge and the registry still agree;
  * the next start reconciles a divergence a crash left behind;
  * turning LAN access off is the one supported way to serve nobody, it is
    audited, and it is reversible;
  * the documented `pharmaos-api pki till-caddyfile` command builds the file from
    the registry.

Design: docs/multi-till-lan-design-ar.md §6.
"""

import argparse
import json
import os
import stat
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.config import Settings
from pharmaos_api.db import get_session_factory
from pharmaos_api.models import Branch, Till
from pharmaos_api.security import keystore
from pharmaos_api.services import pki_service, till_gateway_service
from tests.test_printing_m9 import branch
from tests.test_till_printers import TILL_TWO, _admin_login, _till_two_headers

# pytest resolves fixtures by name, so a test signature may take `branch` as a
# parameter; naming it here keeps that from reading as a redefinition.
REEXPORTED_FIXTURES = (branch,)

TILL_ONE = "127.0.0.1"


# ---------------------------------------------------------------------------
# file reads the async tests do inline (a few bytes of config, never a hot path)
# ---------------------------------------------------------------------------


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _read_bytes(path: Path) -> bytes:
    return path.read_bytes()


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def _mtime(path: Path) -> int:
    return path.stat().st_mtime_ns


def _exists(path: Path) -> bool:
    return path.exists()


def _unlink(path: Path) -> None:
    path.unlink()


def _write(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")


def _reload_log(settings: Settings) -> Path:
    """Where the fake helper appends the argv it was called with."""
    return Path(str(till_gateway_service.helper_path(settings)) + ".log")


def _install_helper(settings: Settings, *, exit_code: int = 0) -> Path:
    """The installer's helper, as a script that logs its argv and exits as told.

    Deliberately at the path the API derives on its own (next to the Caddyfile):
    the test should not have to tell the service where its own helper lives.
    """
    helper = till_gateway_service.helper_path(settings)
    helper.parent.mkdir(parents=True, exist_ok=True)
    log = _reload_log(settings)
    token_log = Path(str(log) + ".token")
    _write(
        helper,
        "#!/bin/sh\n"
        f'printf "%s\\n" "$*" >> "{log}"\n'
        # what the API handed the helper in its environment, so a test can prove
        # the secret travels there and not through the config file
        f'printf "%s" "$PHARMAOS_GATEWAY_TOKEN" > "{token_log}"\n'
        f"exit {exit_code}\n",
    )
    helper.chmod(0o755)
    return helper


@pytest.fixture(autouse=True)
async def _clean_tills() -> AsyncIterator[None]:
    """tills is device configuration on a SHARED test database."""

    async def _clear() -> None:
        async with get_session_factory()() as session:
            await session.execute(text("UPDATE till_printers SET till_id = NULL"))
            await session.execute(text("DELETE FROM tills"))
            await session.execute(text("DELETE FROM till_printers"))
            await session.commit()

    await _clear()
    yield
    await _clear()


@pytest.fixture
def pki(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A root and a gateway leaf in a temp dir the generator can find."""
    base = tmp_path / "pki"
    pki_service.init_root(base)
    pki_service.issue_leaf(base, hosts=["192.168.1.10"])
    monkeypatch.setenv("PHARMAOS_PKI_DIR", str(base))
    return base


@pytest.fixture
def gateway(tmp_path: Path, pki: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    """A till gateway that is on, with a real secret and the installer's helper."""
    keystore.ensure_till_gateway_token()
    settings = Settings(
        pharmaos_env="test",
        cookie_secure=True,
        database_url=os.environ["TEST_DATABASE_URL"],
        till_gateway_enabled=True,
        till_caddyfile_path=tmp_path / "caddy" / "Caddyfile.tills",
        # explicit, because the default lives in the device data dir: a test that
        # installed a helper there would leave it on the machine it ran on
        till_caddy_helper=tmp_path / "till-gateway" / till_gateway_service.HELPER_NAME,
    )
    _install_helper(settings)
    monkeypatch.setattr(till_gateway_service, "get_settings", lambda: settings)
    return settings


@dataclass
class RecordingReloader:
    """A reloader that only records, so a test can see the reload happened."""

    calls: list[Path] = field(default_factory=list)
    error: str = ""

    def reload(self, caddyfile: Path) -> None:
        if self.error:
            raise till_gateway_service.TillGatewayError(self.error)
        self.calls.append(caddyfile)


async def _name_a_till(client: httpx.AsyncClient, csrf: str, branch_id: str, **extra: str) -> dict:
    created = await client.post(
        "/api/v1/tills",
        headers={"X-CSRF-Token": csrf, **extra},
        json={"branch_id": branch_id},
    )
    assert created.status_code == 200, created.text
    return created.json()["data"]


# ---------------------------------------------------------------------------
# the allowlist is the registry
# ---------------------------------------------------------------------------


async def test_the_config_admits_the_active_tills_and_nobody_else(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
) -> None:
    csrf = await _admin_login(client, seeded_user)
    await _name_a_till(client, csrf, str(branch.id))
    await _name_a_till(client, csrf, str(branch.id), **_till_two_headers())

    config = Path(gateway.till_caddyfile_path)  # type: ignore[arg-type]
    text_ = _read(config)
    assert f"@tills remote_ip {TILL_ONE} {TILL_TWO}" in text_
    assert "reverse_proxy 127.0.0.1:3000" in text_  # the LAN speaks to the web app only
    assert _mode(config) == 0o600
    # the secret the API needs to tell one till from another is NOT in the file:
    # the config names the variable and the helper supplies the value
    token = keystore.get_till_gateway_token()
    assert token and token not in text_
    assert "header_up X-PharmaOS-Gateway-Token {env.PHARMAOS_GATEWAY_TOKEN}" in text_


async def test_a_deactivated_till_leaves_the_generated_config(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
) -> None:
    """The point of the milestone: revoking a till revokes it at the edge.

    Deactivation used to flip a column and nothing else, so the address stayed
    admitted until somebody re-ran a command by hand.
    """
    csrf = await _admin_login(client, seeded_user)
    await _name_a_till(client, csrf, str(branch.id))
    second = await _name_a_till(client, csrf, str(branch.id), **_till_two_headers())
    config = Path(gateway.till_caddyfile_path)  # type: ignore[arg-type]
    assert TILL_TWO in _read(config)

    revoked = await client.patch(
        f"/api/v1/tills/{second['id']}",
        headers={"X-CSRF-Token": csrf},
        json={"is_active": False},
    )
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["data"]["is_active"] is False

    after = _read(config)
    assert TILL_TWO not in after
    assert TILL_ONE in after
    assert _mode(config) == 0o600

    # the audit says who was admitted at that moment, and that the edge took it
    rows = (
        await db_session.execute(
            text(
                "SELECT metadata FROM audit_logs WHERE action = 'till.gateway_applied' "
                "ORDER BY created_at DESC"
            )
        )
    ).scalars()
    latest = rows.first()
    assert latest is not None
    recorded = json.loads(latest) if isinstance(latest, str) else latest
    assert recorded["addresses"] == [TILL_ONE]
    assert recorded["reloaded"] is True


async def test_renaming_a_till_does_not_restart_the_gateway(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
) -> None:
    """A label change does not move the allowlist: restarting would drop every
    till's open connection for nothing."""
    csrf = await _admin_login(client, seeded_user)
    till = await _name_a_till(client, csrf, str(branch.id))
    config = Path(gateway.till_caddyfile_path)  # type: ignore[arg-type]
    before = _read(config)
    written_at = _mtime(config)

    renamed = await client.patch(
        f"/api/v1/tills/{till['id']}",
        headers={"X-CSRF-Token": csrf},
        json={"label": "كاشير الشباك"},
    )
    assert renamed.status_code == 200, renamed.text
    assert _read(config) == before
    assert _mtime(config) == written_at


# ---------------------------------------------------------------------------
# fail-closed refusals: nothing is written
# ---------------------------------------------------------------------------


async def test_an_empty_allowlist_refuses_and_leaves_the_file_alone(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
) -> None:
    """The last active till cannot be revoked into an empty gateway: a config with
    no till in it is not a gateway that admits everyone, it is one that serves
    nobody, and that is a settings decision, not a till edit."""
    csrf = await _admin_login(client, seeded_user)
    till = await _name_a_till(client, csrf, str(branch.id))
    config = Path(gateway.till_caddyfile_path)  # type: ignore[arg-type]
    before = _read(config)

    refused = await client.patch(
        f"/api/v1/tills/{till['id']}",
        headers={"X-CSRF-Token": csrf},
        json={"is_active": False},
    )
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "E-TIL-001"
    assert "no active till" in refused.json()["error"]["message"]
    assert _read(config) == before

    listed = await client.get("/api/v1/tills")
    assert [row["is_active"] for row in listed.json()["data"]["items"]] == [True]


async def test_a_gateway_that_does_not_reload_rolls_the_revocation_back(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
) -> None:
    """If the edge cannot be made to drop the till, the registry must not claim it
    did: the row goes back and the operator sees why."""
    csrf = await _admin_login(client, seeded_user)
    await _name_a_till(client, csrf, str(branch.id))
    second = await _name_a_till(client, csrf, str(branch.id), **_till_two_headers())
    config = Path(gateway.till_caddyfile_path)  # type: ignore[arg-type]
    before = _read(config)

    # the same gateway, but the helper now reports that the service did not come back
    _install_helper(gateway, exit_code=3)

    refused = await client.patch(
        f"/api/v1/tills/{second['id']}",
        headers={"X-CSRF-Token": csrf},
        json={"is_active": False},
    )
    assert refused.status_code == 503
    assert "exited 3" in refused.json()["error"]["message"]
    # the file the running gateway reads is the one it already had
    assert _read(config) == before

    listed = await client.get("/api/v1/tills")
    still_active = {
        row["client_address"]: row["is_active"] for row in listed.json()["data"]["items"]
    }
    assert still_active[TILL_TWO] is True


async def test_a_missing_reload_helper_refuses_before_writing(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No helper means the change cannot reach the edge, so it is refused now.

    The alternative, writing the file and hoping somebody reloads Caddy by hand, is
    a registry that says "revoked" next to an edge that still admits the counter.
    """
    csrf = await _admin_login(client, seeded_user)
    await _name_a_till(client, csrf, str(branch.id))
    config = Path(gateway.till_caddyfile_path)  # type: ignore[arg-type]
    before = _read(config)

    # the installer never ran on this device
    absent = gateway.model_copy(update={"till_caddy_helper": tmp_path / "nowhere" / "helper"})
    monkeypatch.setattr(till_gateway_service, "get_settings", lambda: absent)
    # a second till moves the allowlist, so this config would have to be reloaded
    await _seed_till(db_session, await _actor(db_session, seeded_user), branch.id, "10.0.0.9")

    with pytest.raises(till_gateway_service.TillGatewayError, match="not installed"):
        await till_gateway_service.sync(db_session)
    assert _read(config) == before  # nothing written


async def test_an_empty_registry_refuses_to_write(
    db_session: AsyncSession, gateway: Settings
) -> None:
    with pytest.raises(till_gateway_service.TillGatewayError, match="no active till") as raised:
        await till_gateway_service.apply(db_session)
    assert raised.value.status == 409
    assert not _exists(Path(gateway.till_caddyfile_path))  # type: ignore[arg-type]


async def test_a_missing_gateway_secret_refuses_to_write(
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without the secret the API ignores the address the gateway sends, so the
    file would be useless rather than fail-closed."""
    actor = await _actor(db_session, seeded_user)
    await _seed_till(db_session, actor, branch.id, TILL_TWO)
    monkeypatch.setattr(keystore, "get_till_gateway_token", lambda: None)

    with pytest.raises(till_gateway_service.TillGatewayError, match="no shared secret"):
        await till_gateway_service.apply(db_session)
    assert not _exists(Path(gateway.till_caddyfile_path))  # type: ignore[arg-type]


async def test_the_gateway_being_off_is_a_no_op_not_a_refusal(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A one-till install that never turned the gateway on keeps working."""
    off = Settings(
        pharmaos_env="test",
        cookie_secure=False,
        database_url=os.environ["TEST_DATABASE_URL"],
        till_caddyfile_path=tmp_path / "off" / "Caddyfile.tills",
    )
    monkeypatch.setattr(till_gateway_service, "get_settings", lambda: off)

    csrf = await _admin_login(client, seeded_user)
    till = await _name_a_till(client, csrf, str(branch.id))
    renamed = await client.patch(
        f"/api/v1/tills/{till['id']}",
        headers={"X-CSRF-Token": csrf},
        json={"label": "كاشير 1", "is_active": False},
    )
    assert renamed.status_code == 200, renamed.text
    assert not _exists(tmp_path / "off" / "Caddyfile.tills")


# ---------------------------------------------------------------------------
# the pieces, without a database
# ---------------------------------------------------------------------------


def test_a_till_is_one_address_never_a_range() -> None:
    with pytest.raises(till_gateway_service.TillGatewayError) as range_refused:
        till_gateway_service.till_address(Till(code="T9", client_address="192.168.1.0/24"))
    assert range_refused.value.status == 409
    with pytest.raises(till_gateway_service.TillGatewayError, match="hostname or a range"):
        till_gateway_service.till_address(Till(code="T9", client_address="till-two.local"))
    single = till_gateway_service.till_address(Till(code="T1", client_address="10.0.0.7"))
    assert single == "10.0.0.7"


def test_the_helper_has_its_own_folder_by_default(tmp_path: Path) -> None:
    """Next to the config would be a folder the app account can write, and a file it
    executes must not live there."""
    settings = Settings(
        pharmaos_env="test", till_caddyfile_path=tmp_path / "caddy" / "Caddyfile.tills"
    )
    assert till_gateway_service.helper_path(settings) == (
        till_gateway_service.default_data_dir() / "till-gateway" / till_gateway_service.HELPER_NAME
    )


def test_the_helper_is_called_with_a_fixed_argv_and_no_shell(tmp_path: Path) -> None:
    """The API never composes a command line: `<helper> reload <caddyfile>`.

    The config path is a device path the API just wrote, and it reaches the helper
    as one argv entry, so a directory with a space or a semicolon in it cannot turn
    into a second command.
    """
    settings = Settings(
        pharmaos_env="test",
        till_caddyfile_path=tmp_path / "caddy dir; rm -rf /" / "Caddyfile.tills",
        till_caddy_helper=tmp_path / "till-gateway" / till_gateway_service.HELPER_NAME,
    )
    helper = _install_helper(settings)
    config = Path(settings.till_caddyfile_path)  # type: ignore[arg-type]
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text("x", encoding="utf-8")

    till_gateway_service.HelperReloader(helper=helper).reload(config)

    assert _reload_log(settings).read_text(encoding="utf-8").splitlines() == [f"reload {config}"]


def test_a_helper_that_fails_is_reported(tmp_path: Path) -> None:
    settings = Settings(
        pharmaos_env="test",
        till_caddyfile_path=tmp_path / "Caddyfile.tills",
        till_caddy_helper=tmp_path / "till-gateway" / till_gateway_service.HELPER_NAME,
    )
    helper = _install_helper(settings, exit_code=4)
    config = Path(settings.till_caddyfile_path)  # type: ignore[arg-type]
    config.write_text("x", encoding="utf-8")
    with pytest.raises(till_gateway_service.TillGatewayError, match="exited 4"):
        till_gateway_service.HelperReloader(helper=helper).reload(config)


def test_a_helper_that_cannot_run_is_reported(tmp_path: Path) -> None:
    reloader = till_gateway_service.HelperReloader(helper=tmp_path / "no-such-helper")
    with pytest.raises(till_gateway_service.TillGatewayError, match="could not run"):
        reloader.reload(tmp_path / "Caddyfile.tills")


def test_a_helper_that_hangs_is_reported(tmp_path: Path) -> None:
    helper = tmp_path / "slow-helper"
    _write(helper, "#!/bin/sh\nexec sleep 30\n")
    helper.chmod(0o755)
    reloader = till_gateway_service.HelperReloader(helper=helper, timeout_seconds=0.2)
    with pytest.raises(till_gateway_service.TillGatewayError, match="did not finish"):
        reloader.reload(tmp_path / "Caddyfile.tills")


def test_the_file_is_written_private_and_with_no_leftovers(tmp_path: Path) -> None:
    target = tmp_path / "caddy" / "Caddyfile.tills"
    till_gateway_service.write_config(target, "hello\n")
    assert target.read_text(encoding="utf-8") == "hello\n"
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert [p.name for p in target.parent.iterdir()] == ["Caddyfile.tills"]


async def test_a_reload_that_fails_restores_the_previous_file(
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
) -> None:
    actor = await _actor(db_session, seeded_user)
    await _seed_till(db_session, actor, branch.id, TILL_TWO)
    target = Path(gateway.till_caddyfile_path)  # type: ignore[arg-type]

    good = RecordingReloader()
    await till_gateway_service.apply(db_session, reloader=good)
    assert good.calls == [target]
    before = _read_bytes(target)

    await _seed_till(db_session, actor, branch.id, "10.0.0.9")
    broken = RecordingReloader(error="the gateway would not take it")
    with pytest.raises(till_gateway_service.TillGatewayError, match="would not take it"):
        await till_gateway_service.apply(db_session, reloader=broken)
    assert _read_bytes(target) == before  # the file still says what the gateway serves


async def test_an_unchanged_allowlist_does_not_rewrite_or_reload(
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
) -> None:
    actor = await _actor(db_session, seeded_user)
    await _seed_till(db_session, actor, branch.id, TILL_TWO)
    reloader = RecordingReloader()
    first = await till_gateway_service.apply(db_session, reloader=reloader)
    second = await till_gateway_service.apply(db_session, reloader=reloader)
    assert first.applied is True
    assert second.applied is False
    assert second.reason == "the config is unchanged"
    assert len(reloader.calls) == 1


# ---------------------------------------------------------------------------
# the commit-failure window: reloaded, then the commit fails
# ---------------------------------------------------------------------------


class _CommitFails:
    """A session whose commit fails after the gateway already took the change."""

    def __init__(self) -> None:
        self.rolled_back = False

    async def commit(self) -> None:
        raise RuntimeError("simulated commit failure")

    async def rollback(self) -> None:
        self.rolled_back = True


async def test_a_failed_commit_puts_the_previous_config_back(
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
) -> None:
    """The window between the reload and the commit.

    The edge already admits the new allowlist and the registry row never lands.
    Left alone that is a till the database does not have and the gateway still
    serves, so the previous config goes back and the gateway is restarted on it.
    """
    from pharmaos_api.routers import tills as tills_router

    actor = await _actor(db_session, seeded_user)
    await _seed_till(db_session, actor, branch.id, TILL_TWO)
    await till_gateway_service.apply(db_session)  # the config the gateway serves now
    await db_session.commit()
    config = Path(gateway.till_caddyfile_path)  # type: ignore[arg-type]
    before = _read(config)
    reloads_before = _reload_log(gateway).read_text(encoding="utf-8").count("\n")

    await _seed_till(db_session, actor, branch.id, "10.0.0.9")
    state = await till_gateway_service.sync(db_session)
    assert state.applied is True
    assert state.reloaded is True
    assert "10.0.0.9" in _read(config)

    failing = _CommitFails()
    with pytest.raises(RuntimeError, match="simulated commit failure"):
        await tills_router._commit_till_change(failing, state)  # type: ignore[arg-type]

    assert failing.rolled_back is True
    # the file says what the gateway is serving again: the row that was rolled back
    assert _read(config) == before
    assert "10.0.0.9" not in _read(config)
    # and the gateway was restarted on it, not left on the config it had taken
    assert _reload_log(gateway).read_text(encoding="utf-8").count("\n") == reloads_before + 2


async def test_startup_reconciliation_heals_a_divergence(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
) -> None:
    """A crash in that window leaves the file one step ahead of the registry.

    Nothing else would ever put it back: the row is committed as it was, so no
    till edit is coming to rewrite the config. The next start has to.
    """
    csrf = await _admin_login(client, seeded_user)
    await _name_a_till(client, csrf, str(branch.id))
    config = Path(gateway.till_caddyfile_path)  # type: ignore[arg-type]
    honest = _read(config)
    _write(config, honest.replace(f"@tills remote_ip {TILL_ONE}", "@tills remote_ip 10.9.9.9"))
    reloads_before = _reload_log(gateway).read_text(encoding="utf-8").count("\n")

    result = await till_gateway_service.reconcile()

    assert result is not None
    assert result.applied is True
    assert _read(config) == honest
    assert "10.9.9.9" not in _read(config)
    assert _reload_log(gateway).read_text(encoding="utf-8").count("\n") == reloads_before + 1
    # and it is not a restart at every boot: the second look finds nothing to do
    again = await till_gateway_service.reconcile()
    assert again is not None and again.applied is False


# ---------------------------------------------------------------------------
# serving nobody: an administrative decision, not a side effect of an edit
# ---------------------------------------------------------------------------


async def test_lan_access_off_serves_nobody_and_is_reversible(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
) -> None:
    csrf = await _admin_login(client, seeded_user)
    await _name_a_till(client, csrf, str(branch.id))
    config = Path(gateway.till_caddyfile_path)  # type: ignore[arg-type]
    assert f"@tills remote_ip {TILL_ONE}" in _read(config)

    off = await client.post(
        "/api/v1/tills/lan-access",
        headers={"X-CSRF-Token": csrf},
        json={"enabled": False},
    )
    assert off.status_code == 200, off.text
    assert off.json()["data"] == {"enabled": False, "addresses": [], "reloaded": True}

    served_nobody = _read(config)
    # no matcher at all, so no address is admitted: not an empty list, which would
    # have been the same bug with a different shape
    assert "@tills" not in served_nobody
    assert "reverse_proxy 127.0.0.1:3000" not in served_nobody
    assert 'respond "Not found" 404' in served_nobody
    # the installer's gate check still works, and it is status only
    assert "handle /api/v1/health {" in served_nobody

    state = await client.get("/api/v1/tills/lan-access")
    assert state.json()["data"]["enabled"] is False

    recorded = (
        await db_session.execute(
            text(
                "SELECT metadata FROM audit_logs WHERE action = 'till.lan_access_changed' "
                "ORDER BY created_at DESC"
            )
        )
    ).scalars()
    latest = recorded.first()
    assert latest is not None
    audit = json.loads(latest) if isinstance(latest, str) else latest
    assert audit["enabled"] is False

    on = await client.post(
        "/api/v1/tills/lan-access",
        headers={"X-CSRF-Token": csrf},
        json={"enabled": True},
    )
    assert on.status_code == 200, on.text
    assert on.json()["data"]["addresses"] == [TILL_ONE]
    assert f"@tills remote_ip {TILL_ONE}" in _read(config)


async def test_lan_access_cannot_be_turned_back_on_with_no_active_till(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
) -> None:
    """While the edge serves nobody the registry may go empty; turning LAN access
    back on then would leave it admitting nobody by accident, so it is refused and
    the switch stays off."""
    csrf = await _admin_login(client, seeded_user)
    till = await _name_a_till(client, csrf, str(branch.id))
    turned_off = await client.post(
        "/api/v1/tills/lan-access",
        headers={"X-CSRF-Token": csrf},
        json={"enabled": False},
    )
    assert turned_off.status_code == 200, turned_off.text

    revoked = await client.patch(
        f"/api/v1/tills/{till['id']}",
        headers={"X-CSRF-Token": csrf},
        json={"is_active": False},
    )
    assert revoked.status_code == 200, revoked.text  # no 409: the edge already serves nobody

    refused = await client.post(
        "/api/v1/tills/lan-access",
        headers={"X-CSRF-Token": csrf},
        json={"enabled": True},
    )
    assert refused.status_code == 409
    assert "no active till" in refused.json()["error"]["message"]
    assert (await client.get("/api/v1/tills/lan-access")).json()["data"]["enabled"] is False
    assert "@tills" not in _read(Path(gateway.till_caddyfile_path))  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# the operator's command
# ---------------------------------------------------------------------------


def test_the_documented_cli_command_exists() -> None:
    """docs/multi-till-lan-design-ar.md §6 names it; argparse must know it."""
    from pharmaos_api.cli import main

    with pytest.raises(SystemExit) as raised:
        main(["pki", "till-caddyfile", "--help"])
    assert raised.value.code == 0


async def test_the_cli_writes_the_file_from_the_registry(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
    pki: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from pharmaos_api.cli import _till_caddyfile

    csrf = await _admin_login(client, seeded_user)
    await _name_a_till(client, csrf, str(branch.id))
    target = Path(gateway.till_caddyfile_path)  # type: ignore[arg-type]
    _unlink(target)  # the command has to produce it, not inherit it

    args = argparse.Namespace(dir=str(pki), out=None, create_token=False, no_reload=True)
    assert await _till_caddyfile(args) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["applied"] is True
    assert printed["addresses"] == [TILL_ONE]
    assert printed["reloaded"] is False
    assert f"@tills remote_ip {TILL_ONE}" in _read(target)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


async def _actor(db_session: AsyncSession, seeded_user: dict[str, str]):  # type: ignore[no-untyped-def]
    from sqlalchemy import select

    from pharmaos_api.models import User

    return (
        await db_session.execute(select(User).where(User.username == seeded_user["username"]))
    ).scalar_one()


async def _seed_till(
    db_session: AsyncSession,
    actor: object,
    branch_id: object,
    address: str,
) -> Till:
    """A registry row without the HTTP path, for the service-level tests."""
    from pharmaos_api.services import till_service

    till, _ = await till_service.create(
        db_session,
        actor=actor,  # type: ignore[arg-type]
        branch_id=branch_id,  # type: ignore[arg-type]
        address=address,
        commit=False,
    )
    await db_session.commit()
    return till


async def test_the_helper_is_given_the_secret_in_its_environment(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
) -> None:
    """Where the secret actually goes: into the helper's environment, which Caddy
    inherits, so no account that can read the config can read the secret."""
    csrf = await _admin_login(client, seeded_user)
    await _name_a_till(client, csrf, str(branch.id))

    token = keystore.get_till_gateway_token()
    assert token
    config = Path(gateway.till_caddyfile_path)  # type: ignore[arg-type]
    assert token not in _read(config)
    assert _mode(config) == 0o600

    handed_over = Path(str(_reload_log(gateway)) + ".token").read_text(encoding="utf-8")
    assert handed_over == token
