"""Mandatory backup + preflight before an upgrade or migration (Wave 1 §3).

The rule the owner cares about: an update must never be the reason a day of
invoices disappears. So a schema upgrade runs through one gate:

1. preflight — what is about to change (pending migration versions), how much
   disk is left on the backup volume, whether the database is reachable and
   what schema it is at. A fresh device (no schema yet) has nothing to lose and
   skips the backup; every other upgrade must take one.
2. mandatory encrypted backup to the primary destination (and the second
   destination when configured) BEFORE the first migration statement runs. If
   the backup fails, the upgrade does not start: the API keeps serving the old
   schema and readiness reports `upgrade_backup_failed` instead of a half-
   migrated database.
3. record the upgrade (from → to schema, backup file, sha256, app version) in
   `upgrade_state.json` under the backup directory. That file is the rollback
   receipt: `upgrade rollback` restores exactly that backup.

Migration rollback within a run is already guaranteed by the runner (one
transaction per migration, version row inside it). This module covers the
case the runner cannot: a migration that succeeded and must be undone, which
is a restore of the pre-upgrade backup.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import uuid
from pathlib import Path

import asyncpg

from pharmaos_api import __version__
from pharmaos_api.services import backup_service

logger = logging.getLogger(__name__)

UPGRADE_STATE_FILENAME = "upgrade_state.json"

#: Readiness reason for an unexpected failure in the boot migration path. It
#: means "this build is wrong" (a settings field that does not exist, a bad
#: import, an inconsistent config), not "this device is short of space".
BOOT_MIGRATION_ERROR = "boot_migration_error"

#: Readiness reason for a pre-upgrade backup that could not be taken: the
#: upgrade refused to start and the device keeps serving the old schema.
BACKUP_FAILED = "upgrade_backup_failed"


class UpgradeBlockedError(RuntimeError):
    """The upgrade refused to start (backup failed, disk too low, DB missing)."""


#: Last block reason for readiness to surface. Process-local by design: it
#: describes this boot, and a restart re-runs the gate.
_LAST_BLOCK: dict[str, object] | None = None


def last_block() -> dict[str, object] | None:
    return dict(_LAST_BLOCK) if _LAST_BLOCK is not None else None


def clear_block() -> None:
    global _LAST_BLOCK
    _LAST_BLOCK = None


def _set_block(reason: str, detail: str) -> None:
    global _LAST_BLOCK
    _LAST_BLOCK = {
        "reason": reason,
        "detail": detail[:500],
        "at": dt.datetime.now(dt.UTC).isoformat(),
    }


def record_backup_failure(detail: str) -> None:
    """Flag readiness for a pre-upgrade backup that could not be taken.

    Called by the backup hook itself, so the BOOT path reports the real reason:
    it deliberately keeps serving the old schema when the backup fails, and
    without this readiness would only say `schema_mismatch` and leave the
    installer guessing why the upgrade never ran.
    """
    _set_block(BACKUP_FAILED, detail)


def record_boot_error(exc: BaseException) -> None:
    """Flag readiness for an unexpected boot-migration failure.

    The API keeps running on the schema it is already on (the runner commits one
    transaction per migration, so nothing is half-applied), but the device is
    not reported ready: the launcher stops boot with this reason instead of
    opening a window onto a database this build does not understand.
    """
    _set_block(BOOT_MIGRATION_ERROR, f"{type(exc).__name__}: {exc}")


async def _applied_versions(dsn: str) -> tuple[set[str], bool]:
    """(applied versions, schema_table_exists). A missing table means a fresh
    database — the only case where an upgrade has nothing to back up."""
    conn = await asyncpg.connect(dsn, timeout=10)
    try:
        exists = await conn.fetchval(
            "SELECT to_regclass('public._pharmaos_migrations') IS NOT NULL"
        )
        if not exists:
            return set(), False
        rows = await conn.fetch("SELECT version FROM _pharmaos_migrations")
        return {row["version"] for row in rows}, True
    finally:
        await conn.close()


async def pending_migrations(dsn: str, migrations: list[tuple[str, str]]) -> dict[str, object]:
    """Which bundled migrations this database has not applied yet."""
    applied, has_table = await _applied_versions(dsn)
    pending = [version for version, _sql in migrations if version not in applied]
    current = max(applied) if applied else None
    return {
        "pending": pending,
        "applied_count": len(applied),
        "fresh_database": not has_table,
        "current_schema": current,
    }


def read_upgrade_state(backup_dir: Path) -> dict[str, object] | None:
    target = backup_dir / UPGRADE_STATE_FILENAME
    try:
        parsed = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _write_upgrade_state(backup_dir: Path, payload: dict[str, object]) -> None:
    backup_dir.mkdir(parents=True, exist_ok=True)
    target = backup_dir / UPGRADE_STATE_FILENAME
    temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", "utf-8")
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


async def preflight(
    dsn: str,
    *,
    migrations: list[tuple[str, str]],
    backup_dir: Path,
    min_free_bytes: int,
) -> dict[str, object]:
    """Read-only inspection of what an upgrade would do. Never raises for a
    missing database: it reports `database_reachable: false` and the caller
    decides (a first install legitimately has none yet)."""
    report: dict[str, object] = {
        "database_reachable": True,
        "pending": [],
        "applied_count": 0,
        "fresh_database": False,
        "disk": backup_service.free_space_report(backup_dir),
        "backup": backup_service.destination_snapshot(backup_dir),
        "min_free_bytes": min_free_bytes,
        "blockers": [],
    }
    try:
        pending = await pending_migrations(dsn, migrations)
        report.update(pending)
    except Exception as exc:  # noqa: BLE001 - unreachable database is a finding
        report["database_reachable"] = False
        report["database_error"] = str(exc)[:300]

    free_bytes = report["disk"].get("free_bytes") if isinstance(report["disk"], dict) else None
    raw_pending_blockers = report["blockers"]
    blockers: list[str] = (
        [str(b) for b in raw_pending_blockers] if isinstance(raw_pending_blockers, list) else []
    )
    if report["pending"] and isinstance(free_bytes, int) and free_bytes < min_free_bytes:
        blockers.append(
            f"backup volume has {free_bytes} free bytes (minimum {min_free_bytes}) — "
            "free space before upgrading"
        )
    report["blockers"] = blockers
    report["upgrade_needed"] = bool(report["pending"])
    report["backup_required"] = bool(report["pending"]) and not report["fresh_database"]
    return report


def ensure_pre_migration_backup(
    *,
    backup_dir: Path,
    report: dict[str, object],
    cloud: bool = False,
    lock_held: bool = False,
) -> dict[str, object] | None:
    """Take the mandatory pre-upgrade backup. Returns the recorded state, or
    None when no backup was needed (fresh device / nothing pending).

    Raises UpgradeBlockedError when the backup cannot be produced — the caller
    must then NOT migrate.
    """
    if not report.get("backup_required"):
        return None
    raw_blockers = report.get("blockers")
    blockers = raw_blockers if isinstance(raw_blockers, list) else []
    if blockers:
        detail = "; ".join(str(b) for b in blockers)
        _set_block("upgrade_preflight_failed", detail)
        raise UpgradeBlockedError(detail)
    from pharmaos_api.maintenance import MaintenanceBusyError, maintenance_lock

    try:
        # The device-wide maintenance lock: a manual restore in progress must
        # never overlap the pre-upgrade dump. The CLI's `migrate` already holds
        # it (non-recursive), so it passes lock_held=True.
        if lock_held:
            result = backup_service.create_backup_job(backup_dir, cloud=cloud)
        else:
            with maintenance_lock():
                result = backup_service.create_backup_job(backup_dir, cloud=cloud)
    except MaintenanceBusyError as exc:
        _set_block(BACKUP_FAILED, f"maintenance lock busy: {exc}")
        raise UpgradeBlockedError(f"another maintenance operation is running: {exc}") from exc
    except Exception as exc:  # noqa: BLE001 - any failure blocks the upgrade
        _set_block(BACKUP_FAILED, str(exc))
        raise UpgradeBlockedError(f"pre-upgrade backup failed: {exc}") from exc

    state = {
        "created_at": dt.datetime.now(dt.UTC).isoformat(),
        "app_version": __version__,
        "from_schema": report.get("current_schema"),
        "to_schema": backup_service.SUPPORTED_SCHEMA_VERSION,
        "pending": report.get("pending"),
        "backup_file": result.get("file_name"),
        "backup_sha256": result.get("sha256"),
        "secondary_file": result.get("secondary_file_name"),
        "secondary_verified": result.get("secondary_verified"),
        "cloud_uploaded": result.get("cloud_uploaded"),
    }
    try:
        _write_upgrade_state(backup_dir, state)
    except OSError:
        logger.exception("could not write upgrade state in %s", backup_dir)
    clear_block()
    logger.info("pre-upgrade backup recorded: %s", state["backup_file"])
    return state
