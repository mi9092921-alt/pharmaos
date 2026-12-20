"""The till gateway's config, generated from the till registry.

What this closes: ``pki_service.till_caddyfile()`` could render a gateway, but its
allowlist was a hand-typed ``--allow`` and nothing tied it to the tills the
pharmacy actually has. Taking a till out of service flipped a badge in the
database and left the address admitted at the edge until somebody re-ran a
command by hand. A revocation that needs a second manual step is documentation,
not enforcement.

The rules here:

* The gateway's allowlist IS the set of active tills. A change to that set is
  written and reloaded before the registry change commits; if either half fails,
  neither is kept, so the registry and the edge never disagree.
* Serving nobody is an administrative decision, not a side effect. It has its own
  action (``set_lan_access``): the whole LAN surface answers 404 while the local
  device keeps working, and an ordinary till edit can never produce it.
* Caddy's admin API stays off (installer gate G1d-1.13), and ``caddy reload``
  needs that API, so a reload is a restart of the gateway service performed by a
  helper the installer ships at a fixed path. The API runs
  ``<helper> reload <caddyfile>`` with no shell and a timeout, and adopts the
  change only when the helper reports the gateway came back. No helper installed
  means no change is adopted, rather than a config left for someone to notice.
* Every refusal happens before the file is touched, and a reload that fails puts
  the previous file back, so the file always says what the gateway serves.
"""

from __future__ import annotations

import contextlib
import hashlib
import ipaddress
import json
import logging
import os
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.audit import AuditAction
from pharmaos_api.config import Settings, default_data_dir, get_settings
from pharmaos_api.models import AuditLog, Till, User
from pharmaos_api.security import keystore
from pharmaos_api.services import audit_service, pki_service, till_service

logger = logging.getLogger(__name__)

#: Next to Caddy's own config in the device data dir, never in the repo.
CADDYFILE_NAME = "Caddyfile.tills"
#: The administrative switch: enabled unless an administrator turned LAN access off.
LAN_STATE_NAME = "till-gateway.json"
#: What the helper last observed about the process it owns: PID, the process
#: creation time that proves identity (PIDs are reused), the config hash the
#: running process was started with, the last validation, the last apply.
#: The helper writes facts; this module derives the judgment from them.
GATEWAY_STATE_NAME = "till-gateway-state.json"
#: The header the edge stamps and the variable that carries its value, defined in
#: pki_service with the config that writes them.
GATEWAY_TOKEN_HEADER = pki_service.GATEWAY_TOKEN_HEADER
GATEWAY_TOKEN_ENV = pki_service.GATEWAY_TOKEN_ENV
GATEWAY_STATE_SCHEMA = 1
#: The installer's reload helper (a .cmd wrapper on Windows, a script elsewhere).
#: Installed in its own folder: see helper_path().
HELPER_NAME = "pharmaos-till-gateway.cmd" if os.name == "nt" else "pharmaos-till-gateway"
RELOAD_TIMEOUT_SECONDS = 30.0
LAN_ACCESS_ENABLED = "enabled"
LAN_ACCESS_DISABLED = "disabled"
#: How far back the status screen looks for "something was audited from this
#: address". There is no till heartbeat, so this is the only last-seen signal the
#: device actually has; past the window the screen says unknown.
LAST_ACTIVITY_WINDOW_DAYS = 30
#: The matcher line the renderer writes. Read back rather than remembered, so the
#: status screen reports what the edge is serving, not what we meant to write.
_MATCHER_RE = re.compile(r"^[ \t]*@tills[ \t]+remote_ip[ \t]+(.+?)[ \t]*$", re.MULTILINE)


class TillGatewayError(RuntimeError):
    """The gateway could not be brought in line with the till registry.

    ``status`` is the HTTP status the API answers with. A change that would
    leave the gateway with nothing to serve is a conflict (409); a gateway that
    could not be written or reloaded is unavailable (503).
    """

    def __init__(self, message: str, *, status: int = 503) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class LanAccess:
    """Whether tills may reach this device over the LAN at all."""

    enabled: bool = True
    updated_at: str | None = None


@dataclass(frozen=True)
class GatewayApply:
    """What the last sync did, in the shape the CLI prints and the audit keeps."""

    applied: bool
    addresses: tuple[str, ...] = ()
    path: Path | None = None
    reloaded: bool = False
    reason: str = ""
    lan_access: bool = True
    #: The file as it was before this write, so a failed commit can put it back.
    #: Never rendered: it is the whole file the edge reads, addresses included.
    previous: str | None = None
    #: The LAN switch as it was, for the same rollback. None when untouched.
    lan_access_before: bool | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "applied": self.applied,
            "addresses": list(self.addresses),
            "path": str(self.path) if self.path is not None else None,
            "reloaded": self.reloaded,
            "reason": self.reason,
            "lan_access": self.lan_access,
        }


class GatewayReloader(Protocol):
    """Makes the running gateway serve a config file, or raises."""

    def reload(self, caddyfile: Path) -> None: ...


@dataclass(frozen=True)
class HelperReloader:
    """The installer's reload helper: a fixed path, a fixed argv, no shell.

    The helper restarts the Caddy service and returns 0 only once the gateway is
    serving again (installer/till-gateway/Reload-TillGateway.ps1). Nothing here
    is assembled from user input: the executable comes from the device layout,
    the subcommand is the literal ``reload``, and the only variable is the path
    of the config file the API just wrote.
    """

    helper: Path
    timeout_seconds: float = RELOAD_TIMEOUT_SECONDS
    #: The gateway secret, handed to the helper in its environment so Caddy can
    #: stamp it on the requests it proxies. Empty means "read it from the
    #: keystore when the reload runs".
    token: str = ""

    def reload(self, caddyfile: Path) -> None:
        argv = [str(self.helper), "reload", str(caddyfile)]
        # The config names the variable; this is the only place the value exists
        # outside the keystore, and it never touches the disk.
        secret = self.token.strip() or gateway_token()
        env = {**os.environ, GATEWAY_TOKEN_ENV: secret}
        started = time.monotonic()
        try:
            completed = subprocess.run(  # noqa: S603 - fixed helper path, no shell
                argv,
                capture_output=True,
                text=True,
                timeout=self.timeout_seconds,
                check=False,
                cwd=str(caddyfile.parent),
                env=env,
            )
        except subprocess.TimeoutExpired as exc:
            raise TillGatewayError(
                f"the gateway reload helper did not finish within "
                f"{self.timeout_seconds:g}s, so the running gateway may still be serving "
                "the previous config"
            ) from exc
        except OSError as exc:
            raise TillGatewayError(f"the gateway reload helper could not run: {exc}") from exc
        elapsed = time.monotonic() - started
        if completed.returncode != 0:
            output = (completed.stderr or completed.stdout or "").strip().splitlines()
            first = output[0].strip() if output else "no output"
            raise TillGatewayError(
                f"the gateway reload helper exited {completed.returncode} after {elapsed:.1f}s: "
                f"{first}"
            )
        logger.info(
            "till gateway reloaded by %s in %.1fs: %s",
            self.helper,
            elapsed,
            completed.stdout.strip().splitlines()[-1:] or "no output",
        )


def caddyfile_path(settings: Settings | None = None) -> Path:
    """Where the generated till Caddyfile lives."""
    config = settings or get_settings()
    if config.till_caddyfile_path:
        return Path(config.till_caddyfile_path)
    return default_data_dir() / "caddy" / CADDYFILE_NAME


def lan_state_path(settings: Settings | None = None) -> Path:
    """The administrative switch for LAN access (device state, next to the config)."""
    return caddyfile_path(settings).parent / LAN_STATE_NAME


def helper_path(settings: Settings | None = None) -> Path:
    """The installer's reload helper, or where it would be.

    Its own folder, not the caddy one: the app account can write in caddy (it
    replaces the generated config there), and a file it executes must not sit in a
    folder it can write to.
    """
    config = settings or get_settings()
    if config.till_caddy_helper:
        return Path(config.till_caddy_helper)
    return default_data_dir() / "till-gateway" / HELPER_NAME


def gateway_state_path(settings: Settings | None = None) -> Path:
    """Where the helper publishes what it last observed about its Caddy process.

    In the caddy folder, not the helper's: the API has to read it, and the API
    must not be able to write next to the executable it runs.
    """
    return caddyfile_path(settings).parent / GATEWAY_STATE_NAME


@dataclass(frozen=True)
class GatewayRecord:
    """The helper's facts about the process it owns, as it last wrote them."""

    record: dict[str, Any] | None = None
    #: None when the file was read, otherwise why we have no facts.
    problem: str | None = None


def read_gateway_state(settings: Settings | None = None) -> GatewayRecord:
    """Read the helper's state file. A problem is a fact too, and it is not a pass.

    ``problem`` is one of ``state_missing`` (the helper never ran on this device),
    ``state_unreadable`` (there but we cannot read it) or ``state_invalid`` (not
    the shape this build understands). Never raises: an unreadable state is
    something the screen has to be able to say.
    """
    path = gateway_state_path(settings)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return GatewayRecord(problem="state_missing")
    except OSError as exc:
        logger.warning("the till gateway state at %s could not be read: %s", path, exc)
        return GatewayRecord(problem="state_unreadable")
    try:
        data = json.loads(raw)
    except ValueError:
        logger.warning("the till gateway state at %s is not JSON", path)
        return GatewayRecord(problem="state_invalid")
    if not isinstance(data, dict) or data.get("schema") != GATEWAY_STATE_SCHEMA:
        logger.warning("the till gateway state at %s is not schema %s", path, GATEWAY_STATE_SCHEMA)
        return GatewayRecord(problem="state_invalid")
    if str(data.get("phase") or "") not in {"running", "stopped", "failed"}:
        logger.warning("the till gateway state at %s has no usable phase", path)
        return GatewayRecord(problem="state_invalid")
    return GatewayRecord(record=data)


def derive_state(
    *,
    gateway_enabled: bool,
    helper: dict[str, object],
    config: dict[str, object],
    secret: dict[str, object],
    registry: dict[str, object],
    record: GatewayRecord,
    diverged: bool,
) -> dict[str, object]:
    """One of RUNNING, DEGRADED, STOPPED, UNKNOWN — and the reason, always.

    The four are never collapsed. RUNNING is the only state that means "proven
    from here": the helper saw its process alive, that process was started on the
    file that is on disk right now, that file validates, the two allowlists agree,
    and the gateway secret is not sitting in a file another account can read.
    Anything we cannot establish is UNKNOWN with the reason, and anything that is
    up but wrong is DEGRADED with the reason. A green badge on a value we could not
    check is the failure this exists to prevent.
    """

    def verdict(name: str, reason: str | None = None) -> dict[str, object]:
        return {"name": name, "reason": reason}

    if not gateway_enabled:
        return verdict("STOPPED", "gateway_off")
    if not helper["installed"]:
        return verdict("UNKNOWN", "helper_missing")
    if not helper["executable"]:
        return verdict("UNKNOWN", "helper_not_executable")
    if record.problem is not None:
        return verdict("UNKNOWN", record.problem)
    if str(config.get("mode")) in {"missing", "unreadable"}:
        return verdict("UNKNOWN", f"config_{config.get('mode')}")
    if str(secret.get("state")) == "too_open":
        # The edge works, but the secret that proves a request came through it is
        # readable by accounts that should not have it. Not a green badge.
        return verdict("DEGRADED", "secret_too_open")
    if str(secret.get("state")) == "unknown":
        return verdict("DEGRADED", "secret_unverified")
    data = record.record or {}
    phase = str(data.get("phase"))
    if phase == "failed":
        return verdict("DEGRADED", "last_apply_failed")
    if phase == "stopped":
        return verdict("STOPPED", "process_stopped")
    if str(data.get("config_sha256") or "") != str(config.get("sha256") or ""):
        # The process is alive on a file that is no longer the one on disk.
        return verdict("DEGRADED", "config_changed_since_start")
    if diverged:
        return verdict("DEGRADED", "diverged")
    validation = data.get("last_validation") or {}
    if isinstance(validation, dict) and validation.get("ok") is False:
        return verdict("DEGRADED", "validation_failed")
    if not registry["admits"] and config.get("mode") == "allowlist":
        # The file admits addresses but the registry has none: a stale edge.
        return verdict("DEGRADED", "diverged")
    return verdict("RUNNING", None)


def read_lan_access(settings: Settings | None = None) -> LanAccess:
    """The switch. A missing or unreadable file means enabled (the default)."""
    path = lan_state_path(settings)
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return LanAccess()
    try:
        data = json.loads(raw)
    except ValueError:
        logger.warning("unreadable LAN access switch at %s; treating it as enabled", path)
        return LanAccess()
    state = str(data.get("lan_access", LAN_ACCESS_ENABLED))
    return LanAccess(
        enabled=state != LAN_ACCESS_DISABLED,
        updated_at=data.get("updated_at"),
    )


def write_lan_access(enabled: bool, settings: Settings | None = None) -> LanAccess:
    """Record the switch, 0600 and atomic, so a reader never sees half a file."""
    path = lan_state_path(settings)
    state = LanAccess(
        enabled=enabled,
        updated_at=datetime.now(UTC).isoformat(timespec="seconds"),
    )
    body = json.dumps(
        {
            "lan_access": LAN_ACCESS_ENABLED if enabled else LAN_ACCESS_DISABLED,
            "updated_at": state.updated_at,
        },
        indent=2,
    )
    write_config(path, body)
    return state


def helper_from_settings(settings: Settings, *, token: str = "") -> HelperReloader | None:
    path = helper_path(settings)
    if not path.is_file():
        return None
    return HelperReloader(
        helper=path, timeout_seconds=settings.till_caddy_reload_timeout_seconds, token=token
    )


def gateway_token() -> str:
    """The gateway secret the config must carry, or a refusal naming how to make one.

    Without it the API ignores the client address the gateway stamps, so every
    till would look like 127.0.0.1: a config written in that state is not
    fail-closed, it is useless. Refuse instead of writing it.
    """
    token = (keystore.get_till_gateway_token() or "").strip()
    if not token:
        raise TillGatewayError(
            "the till gateway has no shared secret in the keystore (TILL_GATEWAY_TOKEN), so "
            "the API would ignore the client address the gateway sends. No config was "
            "written: run `pharmaos-api pki till-caddyfile --create-token`."
        )
    return token


def till_address(till: Till) -> str:
    """The one address this till may be reached from. Never a range."""
    raw = (till.client_address or "").strip()
    try:
        ipaddress.ip_address(raw)
    except ValueError:
        raise TillGatewayError(
            f"till {till.code} has an address the gateway cannot match ({raw!r}): a till is "
            "one IP address, never a hostname or a range",
            status=409,
        ) from None
    return raw


async def active_addresses(session: AsyncSession) -> tuple[str, ...]:
    """The allowlist: the addresses of the tills that are in service, in registry order."""
    addresses: list[str] = []
    for till in await till_service.list_all(session, active_only=True):
        address = till_address(till)
        if address not in addresses:
            addresses.append(address)
    if not addresses:
        raise TillGatewayError(
            "no active till: an empty allowlist leaves the gateway with nothing to serve, so "
            "nothing was written. Put a till back in service, or turn LAN access off "
            'explicitly (POST /api/v1/tills/lan-access {"enabled": false}) if this pharmacy '
            "no longer has a counter on the LAN.",
            status=409,
        )
    return tuple(addresses)


def write_config(path: Path, text: str) -> None:
    """Write a device file 0600, atomically: a reader never sees half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", text=True)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise


def _restore_file(path: Path, previous: str | None) -> bool:
    """Put a file back the way the running gateway still reads it. True on success."""
    try:
        if previous is None:
            path.unlink(missing_ok=True)
        else:
            write_config(path, previous)
    except OSError as exc:
        logger.error("could not restore %s: %s", path, exc)
        return False
    return True


async def apply(
    session: AsyncSession,
    *,
    actor: User | None = None,
    settings: Settings | None = None,
    reloader: GatewayReloader | None = None,
    skip_reload: bool = False,
    pki_dir: Path | str | None = None,
    path: Path | str | None = None,
) -> GatewayApply:
    """Write the gateway config from the registry and reload, or raise.

    Every refusal happens before the file is touched, so a gateway that is off,
    a missing secret, an empty allowlist or an unmatched address leaves both the
    file and the running gateway exactly as they were. A reload that fails puts
    the previous file back, so the file never claims something the gateway is not
    serving.
    """
    config = settings or get_settings()
    if not config.till_gateway_enabled:
        raise TillGatewayError(
            "the till gateway is off (TILL_GATEWAY_ENABLED), so there is no gateway config "
            "to generate. Turn it on before managing tills on the LAN.",
            status=409,
        )
    target = Path(path) if path else caddyfile_path(config)
    lan = read_lan_access(config)
    token = gateway_token()
    addresses = await active_addresses(session) if lan.enabled else ()
    text = pki_service.till_caddyfile(
        Path(pki_dir) if pki_dir else pki_service.default_dir(),
        listen=config.till_gateway_listen,
        web_upstream=config.till_web_upstream,
        api_upstream=f"{config.api_host}:{config.api_port}",
        allowed_cidrs=addresses,
        gateway_token_env=GATEWAY_TOKEN_ENV,
        serve_nobody=not lan.enabled,
    )
    if target.is_file() and target.read_text(encoding="utf-8") == text:
        # A rename does not move the allowlist; restarting the gateway would drop
        # every till's open connection for nothing.
        return GatewayApply(
            applied=False,
            addresses=addresses,
            path=target,
            reason="the config is unchanged",
            lan_access=lan.enabled,
        )

    loader: GatewayReloader | None = None
    if not skip_reload:
        loader = reloader or helper_from_settings(config, token=token)
        if loader is None:
            raise TillGatewayError(
                "the till gateway reload helper is not installed "
                f"({helper_path(config)}), so a change to the allowlist could not take effect "
                "at the edge. Nothing was written: install the helper (installer/"
                "till-gateway/Install-TillGatewayHelper.ps1)."
            )

    previous = target.read_text(encoding="utf-8") if target.is_file() else None
    write_config(target, text)
    reloaded = False
    reason = ""
    if loader is None:
        reason = "reload was not requested"
    else:
        try:
            loader.reload(target)
        except TillGatewayError as exc:
            if not _restore_file(target, previous):
                raise TillGatewayError(
                    f"{exc}. The previous config could not be restored, so {target} is newer "
                    "than what the running gateway serves."
                ) from exc
            raise
        reloaded = True

    await audit_service.record(
        session,
        AuditAction.TILL_GATEWAY_APPLIED,
        actor=actor,
        entity_type="till_gateway",
        metadata={
            "path": str(target),
            "listen": config.till_gateway_listen,
            "addresses": list(addresses),
            "lan_access": lan.enabled,
            "reloaded": reloaded,
        },
    )
    return GatewayApply(
        applied=True,
        addresses=addresses,
        path=target,
        reloaded=reloaded,
        reason=reason,
        lan_access=lan.enabled,
        previous=previous,
    )


async def restore_previous(state: GatewayApply, *, settings: Settings | None = None) -> bool:
    """Undo an applied config change: file back, switch back, gateway restarted on it.

    This is the second half of "reload succeeded, then the commit failed". The
    edge and the registry must end up agreeing, so the file the gateway is serving
    goes back to the one that matches the row that was just rolled back. Returns
    False when the gateway could not be put back (the divergence is then healed at
    the next start by :func:`reconcile`).
    """
    if not state.applied or state.path is None:
        return True
    config = settings or get_settings()
    if state.lan_access_before is not None and state.lan_access_before != state.lan_access:
        write_lan_access(state.lan_access_before, config)
    if not _restore_file(state.path, state.previous):
        return False
    loader = helper_from_settings(config)
    if loader is None:
        logger.error(
            "restored %s but the reload helper is missing, so the running gateway still "
            "serves the newer config until the next start reconciles it",
            state.path,
        )
        return False
    try:
        loader.reload(state.path)
    except TillGatewayError as exc:
        logger.error("restored %s but the gateway did not reload on it: %s", state.path, exc)
        return False
    return True


async def sync(session: AsyncSession, *, actor: User | None = None) -> GatewayApply:
    """Bring the gateway in line with the registry after a till changed.

    A pharmacy that never turned the gateway on has nothing to sync: that is a
    no-op, not a refusal, so the one-till install keeps working unchanged.
    Everything else goes through :func:`apply` and fails closed.
    """
    config = get_settings()
    if not config.till_gateway_enabled:
        return GatewayApply(
            applied=False,
            reason="the till gateway is off (TILL_GATEWAY_ENABLED)",
        )
    return await apply(session, actor=actor, settings=config)


async def set_lan_access(
    session: AsyncSession,
    *,
    actor: User,
    enabled: bool,
    reloader: GatewayReloader | None = None,
    settings: Settings | None = None,
) -> GatewayApply:
    """Turn LAN access on or off for the whole device.

    The only supported way to serve nobody: every till address stops being
    admitted at the edge while the local device keeps working on loopback. It is
    an administrative decision with its own audit row, not something a till edit
    can produce.
    """
    config = settings or get_settings()
    before = read_lan_access(config)
    if before.enabled == enabled:
        # Idempotent: still make sure the file on disk matches the switch.
        state = await apply(session, actor=actor, settings=config, reloader=reloader)
        return state
    write_lan_access(enabled, config)
    try:
        state = await apply(session, actor=actor, settings=config, reloader=reloader)
    except TillGatewayError:
        write_lan_access(before.enabled, config)
        raise
    await audit_service.record(
        session,
        AuditAction.TILL_LAN_ACCESS_CHANGED,
        actor=actor,
        entity_type="till_gateway",
        metadata={
            "enabled": enabled,
            "addresses": list(state.addresses),
            "path": str(state.path) if state.path is not None else None,
        },
    )
    return GatewayApply(
        applied=state.applied,
        addresses=state.addresses,
        path=state.path,
        reloaded=state.reloaded,
        reason=state.reason,
        lan_access=enabled,
        previous=state.previous,
        lan_access_before=before.enabled,
    )


async def reconcile(*, settings: Settings | None = None) -> GatewayApply | None:
    """Heal a config/registry divergence at start-up.

    The window this covers: the config was written and the gateway reloaded, then
    the process died before the registry commit (or before the compensating
    restore). On the next start the file is regenerated from the registry and
    reloaded if it differs. Never fatal: a gateway that cannot be reconciled is
    logged and left alone.
    """
    config = settings or get_settings()
    if not config.till_gateway_enabled:
        return None
    from pharmaos_api.db import get_session_factory  # local: db imports config

    async with get_session_factory()() as session:
        try:
            result = await apply(session, settings=config)
        except TillGatewayError as exc:
            logger.warning("till gateway reconciliation skipped: %s", exc)
            return None
        await session.commit()
    if result.applied:
        logger.warning(
            "till gateway config did not match the till registry at start-up and was "
            "rewritten: %s",
            describe(result),
        )
    return result


def describe(result: GatewayApply) -> str:
    """One line for a log or an operator message."""
    if not result.applied:
        return f"till gateway not rewritten: {result.reason}"
    state = "reloaded" if result.reloaded else "written, not reloaded"
    if not result.lan_access:
        return f"till gateway {state} at {result.path}: LAN access is off"
    return f"till gateway {state} at {result.path}: {', '.join(result.addresses)}"


# ---------------------------------------------------------------------------
# What the edge is serving right now (the settings screen reads this)
# ---------------------------------------------------------------------------


def parse_admitted(text: str) -> tuple[str, ...] | None:
    """The addresses a rendered config admits, or None when it admits nobody.

    None is "no matcher at all", which is what LAN access off renders, and it is
    deliberately different from an empty tuple: a matcher with no address would
    be a mistake, while no matcher is a decision.
    """
    match = _MATCHER_RE.search(text)
    if match is None:
        return None
    return tuple(match.group(1).split())


def config_state(settings: Settings | None = None) -> dict[str, object]:
    """The generated config as it is on disk, read fresh every time.

    Never from a stored field: the file is the thing the gateway reads, so it is
    the thing the screen has to report. ``mode`` is one of ``allowlist``,
    ``serve_nobody``, ``missing`` (nothing was ever written) or ``unreadable``.
    """
    config = settings or get_settings()
    path = caddyfile_path(config)
    try:
        raw = path.read_bytes()
        written_at = datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat(timespec="seconds")
    except FileNotFoundError:
        return {
            "path": str(path),
            "exists": False,
            "written_at": None,
            "mode": "missing",
            "admits": None,
            "sha256": None,
        }
    except OSError as exc:
        logger.warning("the till gateway config at %s could not be read: %s", path, exc)
        return {
            "path": str(path),
            "exists": True,
            "written_at": None,
            "mode": "unreadable",
            "admits": None,
            "sha256": None,
        }
    text = raw.decode("utf-8", errors="replace")
    admits = parse_admitted(text)
    return {
        "path": str(path),
        "exists": True,
        "written_at": written_at,
        "mode": "serve_nobody" if not admits else "allowlist",
        "admits": list(admits) if admits is not None else None,
        # What the helper compares its running process against: a hash, never the
        # file (it carries the gateway secret).
        "sha256": hashlib.sha256(raw).hexdigest(),
    }


@dataclass(frozen=True)
class SecretPosture:
    """Where the gateway secret lives, and whether that place is closed enough.

    ``ok``       nothing on disk carries it: the config names the variable and the
                 helper hands Caddy the value through its environment.
    ``too_open`` a literal secret is in the config and another account can read it.
    ``unknown``  this device cannot tell, which is not a pass: no config yet, a
                 config that does not say which secret it stamps, a keystore with no
                 secret to give the helper, or a platform whose permissions cannot be
                 checked from here.
    """

    state: str
    detail: str
    path: str | None = None

    def as_dict(self) -> dict[str, object]:
        return {"state": self.state, "detail": self.detail, "path": self.path}


def secret_posture(settings: Settings | None = None) -> SecretPosture:
    """Check, on every status request, what could hold the gateway secret.

    The generated config must not carry the secret: it is handed to ``caddy run``
    in the environment (pki_service.till_caddyfile writes ``{env.PHARMAOS_GATEWAY_TOKEN}``).
    An installer or an operator who pastes a literal back into the file would
    otherwise leave it readable by every account on the box, and nothing would
    say so. This is that "so".
    """
    config = settings or get_settings()
    path = caddyfile_path(config)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return SecretPosture("unknown", "the gateway config is not written yet", str(path))
    except OSError as exc:
        logger.warning("the till gateway config at %s could not be read: %s", path, exc)
        return SecretPosture("unknown", "the gateway config cannot be read", str(path))
    if f"{{env.{GATEWAY_TOKEN_ENV}}}" in text:
        if not (keystore.get_till_gateway_token() or "").strip():
            return SecretPosture(
                "unknown",
                "the config asks Caddy for the secret through the environment, but the API "
                "has none in its keystore to give the helper",
                str(path),
            )
        return SecretPosture(
            "ok",
            "the secret is handed to Caddy through the environment and is not written to any file",
            str(path),
        )
    if GATEWAY_TOKEN_HEADER not in text:
        return SecretPosture(
            "unknown", "the config does not say which secret the gateway stamps", str(path)
        )
    if os.name == "nt":
        return SecretPosture(
            "unknown",
            "the config carries a literal secret and its Windows ACL cannot be checked from "
            "here; installer/verify/Verify-TillGateway.ps1 checks it on the device",
            str(path),
        )
    try:
        mode = path.stat().st_mode & 0o777
    except OSError:
        return SecretPosture("unknown", "the config cannot be inspected", str(path))
    if mode & 0o077:
        return SecretPosture(
            "too_open",
            f"the config carries a literal secret and is readable beyond its owner "
            f"(mode {mode:04o})",
            str(path),
        )
    return SecretPosture(
        "ok", f"the config carries a literal secret, owner-only (mode {mode:04o})", str(path)
    )


def helper_state(settings: Settings | None = None) -> dict[str, object]:
    """Whether the installer's helper is actually there, and runnable.

    On Windows "executable" can only mean "present" from here: whether the app
    account may run it is an ACL question, and the acceptance script
    (installer/verify/Verify-TillGateway.ps1) is what checks that.
    """
    config = settings or get_settings()
    path = helper_path(config)
    try:
        installed = path.is_file()
    except OSError:
        installed = False
    return {
        "path": str(path),
        "installed": installed,
        "executable": bool(installed and os.access(path, os.X_OK)),
        "timeout_seconds": config.till_caddy_reload_timeout_seconds,
    }


async def registry_state(session: AsyncSession) -> dict[str, object]:
    """The allowlist the registry says should be admitted. Never raises.

    An empty registry is a state to show, not an error to raise: the status screen
    has to be able to describe a device that has no counter. An address the
    gateway cannot match (a hostname, a range) is reported separately, because it
    is a real reason a change would be refused.
    """
    addresses: list[str] = []
    invalid: list[dict[str, str]] = []
    for till in await till_service.list_all(session, active_only=True):
        raw = (till.client_address or "").strip()
        try:
            ipaddress.ip_address(raw)
        except ValueError:
            invalid.append({"code": till.code, "address": raw})
            continue
        if raw not in addresses:
            addresses.append(raw)
    return {"admits": addresses, "invalid": invalid}


def divergence(
    *,
    gateway_enabled: bool,
    lan_enabled: bool,
    config: dict[str, Any],
    registry: dict[str, Any],
) -> dict[str, Any]:
    """Do the edge and the registry agree, and if not, in which direction.

    ``in_sync`` is the only happy state. ``diverged`` names both sides, so the
    screen can say which till is admitted without a row (or revoked but still
    admitted). ``unknown`` is what we say when the file cannot be read, rather
    than assuming it matches.
    """
    if not gateway_enabled:
        return {
            "state": "gateway_off",
            "admitted_not_in_registry": [],
            "in_registry_not_admitted": [],
        }
    mode = str(config.get("mode"))
    if mode in {"missing", "unreadable"}:
        return {
            "state": "unknown",
            "reason": "config_missing" if mode == "missing" else "config_unreadable",
            "admitted_not_in_registry": [],
            "in_registry_not_admitted": [],
        }
    admitted = [str(a) for a in (config.get("admits") or [])]
    wanted = [str(a) for a in (registry.get("admits") or [])]
    admitted_not_in_registry = [a for a in admitted if a not in wanted]
    in_registry_not_admitted = [a for a in wanted if a not in admitted]
    if not lan_enabled:
        # Serving nobody is a decision, so the registry not being admitted is
        # expected. Something admitted anyway is not.
        if admitted_not_in_registry:
            return {
                "state": "diverged",
                "admitted_not_in_registry": admitted_not_in_registry,
                "in_registry_not_admitted": [],
            }
        return {
            "state": "lan_access_off",
            "admitted_not_in_registry": [],
            "in_registry_not_admitted": [],
        }
    if admitted_not_in_registry or in_registry_not_admitted:
        return {
            "state": "diverged",
            "admitted_not_in_registry": admitted_not_in_registry,
            "in_registry_not_admitted": in_registry_not_admitted,
        }
    return {"state": "in_sync", "admitted_not_in_registry": [], "in_registry_not_admitted": []}


def _process_facts(record: GatewayRecord) -> dict[str, object]:
    """The helper's own observations, reshaped for the screen. No interpretation."""
    if record.record is None:
        return {
            "known": False,
            "problem": record.problem,
            "phase": None,
            "pid": None,
            "started_at": None,
            "config_sha256": None,
            "observed_at": None,
            "last_validation": None,
            "last_apply": None,
        }
    data = record.record
    return {
        "known": True,
        "problem": None,
        "phase": data.get("phase"),
        "pid": data.get("pid"),
        "started_at": data.get("process_started_at"),
        "config_sha256": data.get("config_sha256"),
        "observed_at": data.get("updated_at"),
        "last_validation": data.get("last_validation"),
        "last_apply": data.get("last_apply"),
    }


async def last_apply(session: AsyncSession) -> dict[str, object] | None:
    """The newest recorded apply, so the screen can say when the edge last moved."""
    row = (
        await session.execute(
            select(
                AuditLog.action, AuditLog.created_at, AuditLog.actor_username, AuditLog.metadata_
            )
            .where(
                AuditLog.action.in_(
                    [AuditAction.TILL_GATEWAY_APPLIED, AuditAction.TILL_LAN_ACCESS_CHANGED]
                )
            )
            .order_by(AuditLog.created_at.desc())
            .limit(1)
        )
    ).first()
    if row is None:
        return None
    meta = row.metadata_ or {}
    return {
        "action": row.action,
        "at": row.created_at.isoformat(),
        "actor": row.actor_username,
        "addresses": list(meta.get("addresses") or []),
        "reloaded": meta.get("reloaded"),
        "lan_access": meta.get("lan_access"),
    }


async def status(session: AsyncSession, settings: Settings | None = None) -> dict[str, object]:
    """Everything the till screen needs about the gateway, computed per request.

    Nothing here is remembered between requests: the config is read from disk, the
    helper is stat-ed, the switch is read, the registry is queried, and the two
    allowlists are compared. A value this device cannot know is ``null`` (the
    screen shows "unknown"), never a plausible default.
    """
    config = settings or get_settings()
    lan = read_lan_access(config)
    cfg = config_state(config)
    helper = helper_state(config)
    registry = await registry_state(session)
    enabled = bool(config.till_gateway_enabled)
    blocked = None
    if enabled and not helper["installed"]:
        blocked = "helper_missing"
    diverged = divergence(
        gateway_enabled=enabled, lan_enabled=lan.enabled, config=cfg, registry=registry
    )
    record = read_gateway_state(config)
    process = _process_facts(record)
    secret = secret_posture(config)
    return {
        "gateway": {
            "enabled": enabled,
            "listen": config.till_gateway_listen,
            "web_upstream": config.till_web_upstream,
            "lan_access": "on" if lan.enabled else "off",
            "lan_access_updated_at": lan.updated_at,
        },
        "helper": helper,
        "config": cfg,
        #: Where the gateway secret lives and whether that place is closed enough.
        "secret": secret.as_dict(),
        "registry": registry,
        "divergence": diverged,
        #: What the helper last observed about the process it owns (facts only).
        "process": process,
        #: The one word the screen leads with, derived here and never stored.
        "state": derive_state(
            gateway_enabled=enabled,
            helper=helper,
            config=cfg,
            secret=secret.as_dict(),
            registry=registry,
            record=record,
            diverged=diverged["state"] == "diverged",
        ),
        "last_apply": await last_apply(session),
        #: What a change that moves the allowlist would do right now.
        "change_blocked": blocked,
    }
