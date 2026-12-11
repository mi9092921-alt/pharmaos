"""The till screen's status call: computed on every request, never remembered.

What this proves without a LAN:
  * a gateway that is off is reported off, with the registry still saying who
    should be admitted, instead of a green "everything is fine";
  * a helper that is gone is named as the thing that would block a change;
  * a config that admits a stranger and omits the registered till is reported as
    a divergence in both directions, and fixing the file alone fixes the report,
    because nothing is stored between requests;
  * a config that cannot be read is ``unknown``, not ``in_sync``;
  * LAN access off is its own state, not a divergence;
  * reading the status changes nothing at the edge: same config mtime, no reload;
  * the rows carry what the screen cannot read off a till row: its printer, and
    the newest audited activity from its address;
  * reading takes ``settings.view``: a cashier is refused, an anonymous caller is
    refused.

Design: docs/multi-till-lan-design-ar.md §6, §7.
"""

import json
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.config import Settings
from pharmaos_api.db import get_session_factory
from pharmaos_api.models import Branch
from pharmaos_api.services import till_gateway_service, till_service
from tests.test_printing_m9 import _login, _seed_role_user, branch
from tests.test_till_gateway_sync import (  # noqa: F401  (fixtures used by name)
    TILL_ONE,
    TILL_TWO,
    _name_a_till,
    _read,
    _write,
    gateway,
    pki,
)
from tests.test_till_printers import _admin_login, _till_two_headers

# pytest resolves fixtures by name, so a test signature may take `branch` as a
# parameter; naming these here keeps that from reading as a redefinition.
REEXPORTED_FIXTURES = (branch, gateway, pki)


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


async def _status(client: httpx.AsyncClient) -> dict:
    """The screen's one call, as the browser makes it: a plain GET, no CSRF."""
    r = await client.get("/api/v1/tills/status")
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _config(gateway: Settings) -> Path:
    return Path(str(gateway.till_caddyfile_path))


def _reloads(gateway: Settings) -> int:
    """How many times the fake helper has been called."""
    log = Path(str(till_gateway_service.helper_path(gateway)) + ".log")
    return len(log.read_text(encoding="utf-8").splitlines()) if log.exists() else 0


# ---------------------------------------------------------------------------
# the four states: the helper writes facts, the API judges
# ---------------------------------------------------------------------------


def _config_hash(gateway: Settings) -> str:
    import hashlib

    return hashlib.sha256(_config(gateway).read_bytes()).hexdigest()


def _write_state(gateway: Settings, **overrides: object) -> Path:
    """What the helper publishes after a successful start."""
    record = {
        "schema": 1,
        "phase": "running",
        "pid": 4242,
        "process_started_at": "2026-12-11T00:00:00.0000000Z",
        "caddyfile": str(_config(gateway)),
        "config_sha256": _config_hash(gateway),
        "last_validation": {"at": "2026-12-11T00:00:00+00:00", "ok": True, "detail": None},
        "last_apply": {"at": "2026-12-11T00:00:00+00:00", "outcome": "restarted", "detail": None},
        "updated_at": "2026-12-11T00:00:00+00:00",
    }
    record.update(overrides)
    path = till_gateway_service.gateway_state_path(gateway)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record), encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# the gateway secret: where it lives, and whether that place is closed
# ---------------------------------------------------------------------------


def _config_with_secret_line(gateway: Settings, token_line: str, mode: int) -> Path:
    """A hand-written Caddyfile, so a test can put a literal secret back in it."""
    path = _config(gateway)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "{\n\tauto_https off\n\tadmin off\n}\n\n:9443 {\n"
        "\t@tills remote_ip 127.0.0.1\n"
        "\thandle @tills {\n\t\treverse_proxy 127.0.0.1:3000 {\n"
        f"\t\t\theader_up {token_line}\n"
        "\t\t}\n\t}\n"
        '\thandle {\n\t\trespond "Not found" 404\n\t}\n}\n',
        encoding="utf-8",
    )
    path.chmod(mode)
    return path


async def test_a_literal_secret_readable_by_other_accounts_is_degraded(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
) -> None:
    """An installer that pastes the secret into the file leaves it readable by
    every account on the box. The screen says so instead of showing green."""
    csrf = await _admin_login(client, seeded_user)
    await _name_a_till(client, csrf, str(branch.id))
    _config_with_secret_line(gateway, "X-PharmaOS-Gateway-Token a-literal-secret", 0o644)
    _write_state(gateway)

    data = await _status(client)
    assert data["secret"]["state"] == "too_open"
    assert "0644" in data["secret"]["detail"]
    assert data["state"] == {"name": "DEGRADED", "reason": "secret_too_open"}


async def test_a_literal_secret_the_owner_alone_can_read_is_reported_ok(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
) -> None:
    """The fallback shape is allowed, but only while the file is owner-only."""
    csrf = await _admin_login(client, seeded_user)
    await _name_a_till(client, csrf, str(branch.id))
    _config_with_secret_line(gateway, "X-PharmaOS-Gateway-Token a-literal-secret", 0o600)
    _write_state(gateway)

    data = await _status(client)
    assert data["secret"]["state"] == "ok"
    assert "0600" in data["secret"]["detail"]
    assert data["state"] == {"name": "RUNNING", "reason": None}


async def test_a_secret_the_api_cannot_find_is_never_a_pass(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The config asks Caddy for a variable the API has no value for, so the
    gateway would stamp nothing and every till would look like loopback."""
    csrf = await _admin_login(client, seeded_user)
    await _name_a_till(client, csrf, str(branch.id))
    _config_with_secret_line(
        gateway, "X-PharmaOS-Gateway-Token {env.PHARMAOS_GATEWAY_TOKEN}", 0o600
    )
    _write_state(gateway)
    monkeypatch.setattr(till_gateway_service.keystore, "get_till_gateway_token", lambda: None)

    data = await _status(client)
    assert data["secret"]["state"] == "unknown"
    assert data["state"] == {"name": "DEGRADED", "reason": "secret_unverified"}


async def test_the_generated_config_leaves_the_secret_out_of_the_file(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
) -> None:
    """What the API writes by itself: the variable name, never a value."""
    csrf = await _admin_login(client, seeded_user)
    await _name_a_till(client, csrf, str(branch.id))
    _write_state(gateway)

    data = await _status(client)
    assert data["secret"]["state"] == "ok"
    assert "environment" in data["secret"]["detail"]
    assert "{env.PHARMAOS_GATEWAY_TOKEN}" in _config(gateway).read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# a value we cannot know is unknown, not green
# ---------------------------------------------------------------------------


async def test_a_gateway_that_is_off_is_reported_off(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A pharmacy that never turned the gateway on still gets a truthful screen:
    nothing is admitted, and the registry still says who should be."""
    off = gateway.model_copy(update={"till_gateway_enabled": False})
    monkeypatch.setattr(till_gateway_service, "get_settings", lambda: off)

    csrf = await _admin_login(client, seeded_user)
    await _name_a_till(client, csrf, str(branch.id))

    data = await _status(client)
    assert data["gateway"]["enabled"] is False
    assert data["divergence"]["state"] == "gateway_off"
    # nothing is blocked, because nothing would be applied in the first place
    assert data["change_blocked"] is None
    assert data["config"]["mode"] == "missing"
    assert data["config"]["admits"] is None
    assert data["registry"]["admits"] == [TILL_ONE]


async def test_a_missing_helper_is_named_as_what_blocks_a_change(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
) -> None:
    """The screen has to say why the next change would be refused, before the
    operator tries it and gets a 503."""
    csrf = await _admin_login(client, seeded_user)
    await _name_a_till(client, csrf, str(branch.id))

    till_gateway_service.helper_path(gateway).unlink()

    data = await _status(client)
    assert data["helper"]["installed"] is False
    assert data["helper"]["executable"] is False
    assert data["change_blocked"] == "helper_missing"
    # the edge itself is still in agreement: only the next change is blocked
    assert data["divergence"]["state"] == "in_sync"


async def test_an_unreadable_config_is_unknown_not_in_sync(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
) -> None:
    csrf = await _admin_login(client, seeded_user)
    await _name_a_till(client, csrf, str(branch.id))

    config = _config(gateway)
    config.chmod(0o000)
    try:
        data = await _status(client)
    finally:
        config.chmod(0o600)

    assert data["config"]["mode"] == "unreadable"
    assert data["config"]["admits"] is None
    assert data["divergence"]["state"] == "unknown"
    assert data["divergence"]["reason"] == "config_unreadable"
    # what should be admitted is still known, and still reported
    assert data["registry"]["admits"] == [TILL_ONE]


async def test_a_config_that_was_never_written_is_unknown_not_empty(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
) -> None:
    """A missing file is not "admits nobody": it is "we do not know", which is a
    different thing to show an operator."""
    csrf = await _admin_login(client, seeded_user)
    await _name_a_till(client, csrf, str(branch.id))

    _config(gateway).unlink()

    data = await _status(client)
    assert data["config"]["mode"] == "missing"
    assert data["divergence"]["state"] == "unknown"
    assert data["divergence"]["reason"] == "config_missing"


# ---------------------------------------------------------------------------
# divergence: named in both directions, and read fresh every request
# ---------------------------------------------------------------------------


async def test_a_divergent_config_is_named_in_both_directions(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
) -> None:
    csrf = await _admin_login(client, seeded_user)
    await _name_a_till(client, csrf, str(branch.id))

    config = _config(gateway)
    as_written = _read(config)
    # the edge now serves a stranger and has dropped the registered till
    _write(config, as_written.replace(TILL_ONE, "10.9.9.9"))

    data = await _status(client)
    assert data["divergence"]["state"] == "diverged"
    assert data["divergence"]["admitted_not_in_registry"] == ["10.9.9.9"]
    assert data["divergence"]["in_registry_not_admitted"] == [TILL_ONE]
    assert data["config"]["admits"] == ["10.9.9.9"]
    assert data["registry"]["admits"] == [TILL_ONE]

    # nothing was remembered between the two calls: the file is the state
    _write(config, as_written)
    assert (await _status(client))["divergence"]["state"] == "in_sync"


async def test_a_healthy_device_reports_both_allowlists_and_the_last_apply(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
) -> None:
    csrf = await _admin_login(client, seeded_user)
    await _name_a_till(client, csrf, str(branch.id))
    await _name_a_till(client, csrf, str(branch.id), **_till_two_headers())

    printer = await client.put(
        f"/api/v1/till-printers/{TILL_ONE}",
        headers={"X-CSRF-Token": csrf},
        json={"printer_host": "127.0.0.1", "printer_port": 9100, "label": "كاشير 1"},
    )
    assert printer.status_code == 200, printer.text

    data = await _status(client)
    assert data["gateway"]["enabled"] is True
    assert data["gateway"]["lan_access"] == "on"
    assert data["helper"]["installed"] is True
    assert data["helper"]["executable"] is True
    assert data["config"]["mode"] == "allowlist"
    assert data["config"]["admits"] == [TILL_ONE, TILL_TWO]
    assert data["registry"] == {"admits": [TILL_ONE, TILL_TWO], "invalid": []}
    assert data["divergence"] == {
        "state": "in_sync",
        "admitted_not_in_registry": [],
        "in_registry_not_admitted": [],
    }
    assert data["change_blocked"] is None
    assert data["last_apply"]["action"] == "till.gateway_applied"
    assert data["last_apply"]["addresses"] == [TILL_ONE, TILL_TWO]
    assert data["last_apply"]["reloaded"] is True
    assert data["counts"] == {"total": 2, "active": 2}

    rows = {row["client_address"]: row for row in data["tills"]}
    assert set(rows) == {TILL_ONE, TILL_TWO}
    assert rows[TILL_ONE]["printer"] == {
        "label": "كاشير 1",
        "host": "127.0.0.1",
        "port": 9100,
        # The address the row itself carries, so the screen can say when a
        # setting followed the counter through a renumbering.
        "client_address": TILL_ONE,
    }
    assert rows[TILL_TWO]["printer"] is None
    assert rows[TILL_ONE]["is_active"] is True
    assert rows[TILL_ONE]["code"] and rows[TILL_ONE]["label"]


async def test_reading_the_status_changes_nothing_at_the_edge(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
) -> None:
    """A screen that reloads the gateway on every refresh would drop every till's
    open connection; the status call must be a read."""
    csrf = await _admin_login(client, seeded_user)
    await _name_a_till(client, csrf, str(branch.id))

    config = _config(gateway)
    written_at = config.stat().st_mtime_ns
    reloads = _reloads(gateway)

    await _status(client)

    assert config.stat().st_mtime_ns == written_at
    assert _reloads(gateway) == reloads


# ---------------------------------------------------------------------------
# LAN access off is a decision, not a divergence
# ---------------------------------------------------------------------------


async def test_lan_access_off_is_its_own_state(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
) -> None:
    csrf = await _admin_login(client, seeded_user)
    await _name_a_till(client, csrf, str(branch.id))

    off = await client.post(
        "/api/v1/tills/lan-access",
        headers={"X-CSRF-Token": csrf},
        json={"enabled": False},
    )
    assert off.status_code == 200, off.text

    data = await _status(client)
    assert data["gateway"]["lan_access"] == "off"
    assert data["gateway"]["lan_access_updated_at"]
    assert data["config"]["mode"] == "serve_nobody"
    assert data["config"]["admits"] is None
    assert data["divergence"]["state"] == "lan_access_off"
    assert data["registry"]["admits"] == [TILL_ONE]


# ---------------------------------------------------------------------------
# last seen: the newest audit row from the till's address
# ---------------------------------------------------------------------------


async def test_the_screen_reports_the_newest_audited_activity_from_an_address(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
) -> None:
    """There is no heartbeat: the honest last-seen is the newest thing audited
    from that address, and past the window the screen says unknown."""
    csrf = await _admin_login(client, seeded_user)
    await _name_a_till(client, csrf, str(branch.id))

    # naming the till is itself audited from that address, so the screen already
    # has something to say before the first sale
    row = (await _status(client))["tills"][0]
    assert row["last_activity"]["action"] == "till.created"
    assert row["last_activity"]["at"]

    await db_session.execute(
        text(
            "INSERT INTO audit_logs (action, actor_username, ip_address) "
            "VALUES ('sale.created', 'cashier_1', :address)"
        ),
        {"address": TILL_ONE},
    )
    await db_session.commit()

    row = (await _status(client))["tills"][0]
    assert row["last_activity"]["action"] == "sale.created"


async def test_activity_older_than_the_window_is_unknown_rather_than_stale(
    db_session: AsyncSession,
) -> None:
    """A row from last month is not "last seen": past the window the screen says
    it does not know, instead of showing an age that reads as offline."""
    # a fresh address per run: audit_logs is append-only on a shared database, so
    # a fixed one would carry the previous run's row into this one
    raw = uuid.uuid4().bytes
    address = f"10.{raw[0]}.{raw[1]}.{raw[2]}"
    await db_session.execute(
        text(
            "INSERT INTO audit_logs (action, actor_username, ip_address, created_at) "
            "VALUES ('sale.created', 'cashier_1', :address, NOW() - INTERVAL '40 days')"
        ),
        {"address": address},
    )
    await db_session.commit()

    assert await till_service.last_activity(db_session, [address]) == {}

    await db_session.execute(
        text(
            "INSERT INTO audit_logs (action, actor_username, ip_address) "
            "VALUES ('sale.created', 'cashier_1', :address)"
        ),
        {"address": address},
    )
    await db_session.commit()

    seen = await till_service.last_activity(db_session, [address])
    assert seen[address]["action"] == "sale.created"


# ---------------------------------------------------------------------------
# reading takes settings.view
# ---------------------------------------------------------------------------


async def test_an_anonymous_caller_cannot_read_the_till_screen(client: httpx.AsyncClient) -> None:
    r = await client.get("/api/v1/tills/status")
    assert r.status_code == 401


async def test_a_cashier_cannot_read_the_till_screen(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    seeded_user: dict[str, str],
) -> None:
    await _admin_login(client, seeded_user)
    await _login(client, await _seed_role_user(db_session, "cashier"))

    r = await client.get("/api/v1/tills/status")
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "E-AUTH-002"


# ---------------------------------------------------------------------------
# the registry half: what should be admitted, and what the gateway cannot match
# ---------------------------------------------------------------------------


async def test_an_address_the_gateway_cannot_match_is_reported_separately(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
) -> None:
    """A hostname is a real reason the next change would be refused, and the
    screen says so per row instead of failing the whole call."""
    csrf = await _admin_login(client, seeded_user)
    till = await _name_a_till(client, csrf, str(branch.id))
    await db_session.execute(
        text("UPDATE tills SET client_address = 'front-desk' WHERE id = :id"),
        {"id": till["id"]},
    )
    await db_session.commit()

    data = await _status(client)
    assert data["registry"]["admits"] == []
    assert data["registry"]["invalid"] == [{"code": till["code"], "address": "front-desk"}]
    assert data["tills"][0]["client_address"] == "front-desk"


async def test_the_switch_is_read_from_the_file_not_from_the_environment(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
) -> None:
    """A hand-edited switch is what the gateway reads, so it is what the screen
    reports, even with no API call in between."""
    csrf = await _admin_login(client, seeded_user)
    await _name_a_till(client, csrf, str(branch.id))

    till_gateway_service.write_lan_access(False, gateway)

    data = await _status(client)
    assert data["gateway"]["lan_access"] == "off"
    assert data["gateway"]["lan_access_updated_at"]


async def test_the_state_is_running_only_when_the_process_serves_this_exact_file(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
) -> None:
    """The one state that means "proven from here": the helper saw its process
    alive on the file that is on disk right now, the file validated, the two
    allowlists agree."""
    csrf = await _admin_login(client, seeded_user)
    await _name_a_till(client, csrf, str(branch.id))
    _write_state(gateway)

    data = await _status(client)
    assert data["state"] == {"name": "RUNNING", "reason": None}
    assert data["process"]["known"] is True
    assert data["process"]["pid"] == 4242
    assert data["process"]["last_validation"]["ok"] is True


async def test_a_process_on_an_older_file_is_degraded(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
) -> None:
    """The process is up but it is not serving what is on disk: that is not
    running, and it is not unknown either."""
    csrf = await _admin_login(client, seeded_user)
    await _name_a_till(client, csrf, str(branch.id))
    _write_state(gateway, config_sha256="0" * 64)

    data = await _status(client)
    assert data["state"] == {"name": "DEGRADED", "reason": "config_changed_since_start"}


async def test_a_failed_last_apply_is_degraded(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
) -> None:
    csrf = await _admin_login(client, seeded_user)
    await _name_a_till(client, csrf, str(branch.id))
    _write_state(gateway, phase="failed")

    data = await _status(client)
    assert data["state"] == {"name": "DEGRADED", "reason": "last_apply_failed"}


async def test_a_stopped_process_is_stopped_not_unknown(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
) -> None:
    csrf = await _admin_login(client, seeded_user)
    await _name_a_till(client, csrf, str(branch.id))
    _write_state(gateway, phase="stopped", pid=None)

    data = await _status(client)
    assert data["state"] == {"name": "STOPPED", "reason": "process_stopped"}


async def test_no_state_file_is_unknown_with_the_reason(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
) -> None:
    """A device where the helper never ran cannot be called running."""
    csrf = await _admin_login(client, seeded_user)
    await _name_a_till(client, csrf, str(branch.id))

    data = await _status(client)
    assert data["state"] == {"name": "UNKNOWN", "reason": "state_missing"}
    assert data["process"]["known"] is False
    assert data["process"]["problem"] == "state_missing"


async def test_a_state_file_of_another_shape_is_unknown(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
) -> None:
    csrf = await _admin_login(client, seeded_user)
    await _name_a_till(client, csrf, str(branch.id))
    till_gateway_service.gateway_state_path(gateway).write_text("{}", encoding="utf-8")

    data = await _status(client)
    assert data["state"] == {"name": "UNKNOWN", "reason": "state_invalid"}


async def test_a_missing_helper_outranks_a_state_file(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
) -> None:
    """With no helper nothing can be known or changed, whatever the file says."""
    csrf = await _admin_login(client, seeded_user)
    await _name_a_till(client, csrf, str(branch.id))
    _write_state(gateway)
    till_gateway_service.helper_path(gateway).unlink()

    data = await _status(client)
    assert data["state"] == {"name": "UNKNOWN", "reason": "helper_missing"}
    assert data["change_blocked"] == "helper_missing"


async def test_a_diverged_edge_is_degraded_even_with_a_running_process(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
) -> None:
    csrf = await _admin_login(client, seeded_user)
    await _name_a_till(client, csrf, str(branch.id))
    config = _config(gateway)
    honest = _read(config)
    _write(config, honest.replace(TILL_ONE, "10.9.9.9"))
    _write_state(gateway)

    data = await _status(client)
    assert data["divergence"]["state"] == "diverged"
    assert data["state"] == {"name": "DEGRADED", "reason": "diverged"}


async def test_a_gateway_that_is_off_is_stopped_with_the_reason(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
    gateway: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    off = gateway.model_copy(update={"till_gateway_enabled": False})
    monkeypatch.setattr(till_gateway_service, "get_settings", lambda: off)
    csrf = await _admin_login(client, seeded_user)
    await _name_a_till(client, csrf, str(branch.id))

    data = await _status(client)
    assert data["state"] == {"name": "STOPPED", "reason": "gateway_off"}
