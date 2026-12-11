"""Owner-facing operational health (WAVE 1 / R-06, R-07).

One read model for "is this pharmacy device OK right now?": database,
schema version, backups, free disk space, compliance queues and open alerts.

Honesty rules (same spirit as alerts_service):
- a section that cannot be measured reports ``unknown`` — never a green tick;
- the printer is reported as *configured / not configured* only. Whether it
  actually prints is a hardware fact this process cannot know (R-03);
- ETA / EDA report ``simulated`` while no real credentials exist, so the owner
  is never led to believe receipts reach the tax authority.
"""

import dataclasses
import datetime as dt
import json
import logging
import shutil
import time
import uuid
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api import __version__
from pharmaos_api.services import backup_service

logger = logging.getLogger(__name__)

_GIB = 1024**3
# Low-disk thresholds. A pharmacy database is small, but a backup is a full
# encrypted dump and Postgres needs room for WAL/vacuum: below either limit
# the device is one busy day away from failing backups or writes.
DISK_MIN_FREE_BYTES = 2 * _GIB
DISK_MIN_FREE_PERCENT = 5.0

STATUS_OK = "ok"
STATUS_WARNING = "warning"
STATUS_CRITICAL = "critical"
STATUS_UNKNOWN = "unknown"


@dataclasses.dataclass(frozen=True)
class DiskState:
    """Free space of the volume holding ``path`` (nearest existing parent)."""

    path: str
    total_bytes: int
    free_bytes: int

    @property
    def free_percent(self) -> float:
        return round(self.free_bytes * 100.0 / self.total_bytes, 2) if self.total_bytes else 0.0

    @property
    def is_low(self) -> bool:
        return self.free_bytes < DISK_MIN_FREE_BYTES or self.free_percent < DISK_MIN_FREE_PERCENT

    def as_dict(self) -> dict[str, object]:
        return {
            "path": self.path,
            "total_bytes": self.total_bytes,
            "free_bytes": self.free_bytes,
            "free_percent": self.free_percent,
            "status": STATUS_CRITICAL if self.is_low else STATUS_OK,
        }


def disk_state(path: Path) -> DiskState | None:
    """Disk usage for ``path``; walks up to the nearest existing parent so a
    not-yet-created backup directory is still measured. None when unreadable."""
    probe = path
    try:
        while not probe.exists() and probe != probe.parent:
            probe = probe.parent
        usage = shutil.disk_usage(probe)
    except OSError:
        logger.warning("could not read disk usage for %s", path, exc_info=True)
        return None
    return DiskState(path=str(path), total_bytes=usage.total, free_bytes=usage.free)


def _backup_section(backup_dir: Path) -> dict[str, object]:
    """Last recorded backup job + newest verified file (filesystem only)."""
    last_job: dict[str, object] | None = None
    status_file = backup_dir / backup_service.STATUS_FILENAME
    try:
        if status_file.is_file():
            raw = json.loads(status_file.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                last_job = {
                    "status": raw.get("status"),
                    "completed_at": raw.get("completed_at"),
                    "backup_file": raw.get("backup_file"),
                    "error": raw.get("error"),
                }
    except (OSError, ValueError):
        logger.warning("unreadable backup status file in %s", backup_dir, exc_info=True)

    newest: tuple[float, str] | None = None
    try:
        for candidate in backup_dir.glob("*" + backup_service.BACKUP_SUFFIX):
            if candidate.is_file() and backup_service.verify_checksum(candidate):
                mtime = candidate.stat().st_mtime
                if newest is None or mtime > newest[0]:
                    newest = (mtime, candidate.name)
    except OSError:
        newest = None

    age_hours: float | None = None
    if newest is not None:
        age_hours = round((dt.datetime.now(dt.UTC).timestamp() - newest[0]) / 3600, 1)

    if newest is None:
        status = STATUS_CRITICAL
    elif last_job and last_job.get("status") == "failure":
        status = STATUS_WARNING
    elif age_hours is not None and age_hours > 36:
        status = STATUS_CRITICAL
    else:
        status = STATUS_OK

    from pharmaos_api.config import get_settings

    return {
        "status": status,
        "directory": str(backup_dir),
        "newest_verified_file": newest[1] if newest else None,
        "newest_age_hours": age_hours,
        "last_job": last_job,
        "secondary_configured": get_settings().backup_secondary_path is not None,
    }


async def _scalar(session: AsyncSession, sql: str, **params: object) -> int:
    return int((await session.execute(text(sql).bindparams(**params))).scalar_one() or 0)


async def health_details(session: AsyncSession, *, branch_id: uuid.UUID) -> dict[str, object]:
    """Assemble the operational health report for one branch."""
    from pharmaos_api.config import get_settings
    from pharmaos_api.services.compliance import eda_tt_adapter, eta_adapter

    settings = get_settings()
    sections: dict[str, object] = {}

    # Database: a real round-trip, timed.
    started = time.perf_counter()
    try:
        await session.execute(text("SELECT 1"))
        latency_ms = round((time.perf_counter() - started) * 1000, 1)
        schema_version = (
            await session.execute(text("SELECT MAX(version) FROM _pharmaos_migrations"))
        ).scalar_one_or_none()
        sections["database"] = {
            "status": STATUS_OK,
            "latency_ms": latency_ms,
            "schema_version": schema_version,
            # Migration stems are "<timestamp>_<name>"; the app pins the timestamp.
            "schema_matches_app": bool(schema_version)
            and str(schema_version).split("_")[0] == backup_service.SUPPORTED_SCHEMA_VERSION,
        }
    except Exception:
        logger.exception("health: database probe failed")
        sections["database"] = {"status": STATUS_CRITICAL, "latency_ms": None}

    backup_dir = backup_service.default_backup_dir()
    sections["backup"] = _backup_section(backup_dir)

    disks: list[dict[str, object]] = []
    for path in (backup_dir, settings.backup_secondary_path):
        if path is None:
            continue
        state = disk_state(Path(path))
        disks.append(
            state.as_dict() if state is not None else {"path": str(path), "status": STATUS_UNKNOWN}
        )
    sections["disk"] = {
        "status": (
            STATUS_CRITICAL
            if any(d["status"] == STATUS_CRITICAL for d in disks)
            else STATUS_UNKNOWN if any(d["status"] == STATUS_UNKNOWN for d in disks) else STATUS_OK
        ),
        "min_free_bytes": DISK_MIN_FREE_BYTES,
        "min_free_percent": DISK_MIN_FREE_PERCENT,
        "volumes": disks,
    }

    try:
        ereceipt_pending = await _scalar(
            session,
            "SELECT COUNT(*) FROM ereceipt_queue "
            "WHERE branch_id = :b AND NOT is_deleted AND status = 'pending'",
            b=branch_id,
        )
        ereceipt_failed = await _scalar(
            session,
            "SELECT COUNT(*) FROM ereceipt_queue "
            "WHERE branch_id = :b AND NOT is_deleted AND status = 'failed'",
            b=branch_id,
        )
        tt_pending = await _scalar(
            session,
            "SELECT COUNT(*) FROM tt_events "
            "WHERE branch_id = :b AND NOT is_deleted AND status = 'pending'",
            b=branch_id,
        )
        tt_failed = await _scalar(
            session,
            "SELECT COUNT(*) FROM tt_events "
            "WHERE branch_id = :b AND NOT is_deleted AND status = 'failed'",
            b=branch_id,
        )
        sections["compliance"] = {
            "status": STATUS_WARNING if (ereceipt_failed or tt_failed) else STATUS_OK,
            "ereceipt": {
                "pending": ereceipt_pending,
                "failed": ereceipt_failed,
                "simulated": eta_adapter.adapter_is_simulated(),
            },
            "tt": {
                "pending": tt_pending,
                "failed": tt_failed,
                "simulated": eda_tt_adapter.adapter_is_simulated(),
            },
        }
    except Exception:
        logger.exception("health: compliance probe failed")
        sections["compliance"] = {"status": STATUS_UNKNOWN}

    try:
        rows = (
            await session.execute(
                text(
                    "SELECT severity, COUNT(*) FROM alerts "
                    "WHERE branch_id = :b AND status = 'active' GROUP BY severity"
                ).bindparams(b=branch_id)
            )
        ).all()
        by_severity = {str(r[0]): int(r[1]) for r in rows}
        sections["alerts"] = {
            "status": (
                STATUS_CRITICAL
                if by_severity.get("critical")
                else STATUS_WARNING if by_severity else STATUS_OK
            ),
            "active_by_severity": by_severity,
        }
    except Exception:
        logger.exception("health: alerts probe failed")
        sections["alerts"] = {"status": STATUS_UNKNOWN}

    # Printer: configuration only — see module docstring.
    sections["printer"] = {
        "status": STATUS_OK if settings.printer_host else STATUS_UNKNOWN,
        "configured": bool(settings.printer_host),
        "verified": False,
    }

    order = [STATUS_OK, STATUS_UNKNOWN, STATUS_WARNING, STATUS_CRITICAL]
    worst = STATUS_OK
    for name, section in sections.items():
        if name == "printer":
            continue  # an unconfigured/unverified printer must not paint the device red
        if isinstance(section, dict):
            candidate = str(section.get("status", STATUS_UNKNOWN))
            if order.index(candidate) > order.index(worst):
                worst = candidate

    return {
        "overall": worst,
        "app_version": __version__,
        "generated_at": dt.datetime.now(dt.UTC).isoformat(),
        "sections": sections,
    }
