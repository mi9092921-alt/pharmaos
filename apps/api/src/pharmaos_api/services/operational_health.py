"""Operational health for the pharmacy owner (Wave 1 §5).

readiness.py answers one question for the installer: "may this build serve?"
That is a schema gate. This module answers the owner's question — "is my
pharmacy's system healthy right now?" — and it is deliberately honest about
what it cannot see:

- database: reachable? at the schema this build expects?
- backup: last job outcome, newest file per destination, its age and whether
  its checksum still matches (a corrupt file is not a backup);
- disk: free bytes/percent on the data volume and the backup volume;
- external operations: how many ETA e-receipts and EDA track-and-trace events
  are still queued or failed. These are the only operations that ever leave
  the device, and a queue that keeps growing is the earliest sign that the
  credentials or the connection are wrong;
- services: whether ETA/EDA run against the local simulator or real
  credentials, and whether the fail-closed production gate is active;
- printer: configured host/port and whether it answers a TCP connect (never
  a print — the dashboard must not eject paper);
- recent operational errors: the newest failure rows from the audit log.

Nothing here mutates state, and nothing here needs the internet: the whole
report is built from the local database, the local filesystem and one LAN
socket probe.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import socket
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api import __version__
from pharmaos_api.config import default_data_dir, get_settings
from pharmaos_api.services import backup_service
from pharmaos_api.services.compliance import eda_tt_adapter, eta_adapter

logger = logging.getLogger(__name__)

#: Process start, used for the uptime figure. Set at import; the API is one
#: long-lived process on the device, so import time is boot time.
_STARTED_AT = dt.datetime.now(dt.UTC)

_RECENT_ERROR_ACTIONS = (
    "ereceipt.failed",
    "tt_event.failed",
    "sync.failed",
    "cash_session.discrepancy",
)

_PRINTER_PROBE_TIMEOUT_SECONDS = 1.5


def uptime_seconds(now: dt.datetime | None = None) -> float:
    moment = now or dt.datetime.now(dt.UTC)
    return round((moment - _STARTED_AT).total_seconds(), 1)


async def _database_section(session: AsyncSession | None) -> dict[str, object]:
    """Database state + schema version. Never raises: an unreachable database
    is a finding, not an error for the caller."""
    from pharmaos_api.services.readiness import normalize_schema_version

    expected = normalize_schema_version(backup_service.SUPPORTED_SCHEMA_VERSION)
    started = dt.datetime.now(dt.UTC)
    if session is None:
        return {
            "status": "unavailable",
            "reason": "no_session",
            "schema_version": None,
            "expected_schema": expected,
            "latency_ms": None,
        }
    try:
        applied_raw = (
            await session.execute(text("SELECT MAX(version) FROM _pharmaos_migrations"))
        ).scalar_one_or_none()
    except Exception as exc:  # noqa: BLE001 - any failure means "cannot confirm"
        logger.warning("operational health: database probe failed: %s", exc)
        return {
            "status": "unavailable",
            "reason": "db_unreachable",
            "detail": str(exc)[:300],
            "schema_version": None,
            "expected_schema": expected,
            "latency_ms": None,
        }
    latency_ms = round((dt.datetime.now(dt.UTC) - started).total_seconds() * 1000, 1)
    applied = normalize_schema_version(applied_raw)
    if applied is None or applied != expected:
        return {
            "status": "unavailable",
            "reason": "schema_mismatch",
            "schema_version": applied,
            "expected_schema": expected,
            "latency_ms": latency_ms,
        }
    return {
        "status": "ready",
        "reason": None,
        "schema_version": applied,
        "expected_schema": expected,
        "latency_ms": latency_ms,
    }


async def _external_operations_section(session: AsyncSession | None) -> dict[str, object]:
    """Queued/failed ETA e-receipts and EDA track-and-trace events.

    These are the only operations on the device that need the outside world,
    so their backlog is the honest measure of "is anything stuck on the
    network" — the sale itself never waits for them.
    """
    empty = {
        "ereceipt": {"pending": 0, "failed": 0, "accepted": 0, "last_error": None},
        "tt_events": {"pending": 0, "failed": 0, "reported": 0, "last_error": None},
        "total_pending": 0,
        "available": session is not None,
    }
    if session is None:
        return empty
    try:
        row = (await session.execute(text("""
                    SELECT
                        count(*) FILTER (WHERE status IN ('pending','building','signed',
                                                          'submitting','submitted')) AS e_pending,
                        count(*) FILTER (WHERE status = 'failed') AS e_failed,
                        count(*) FILTER (WHERE status = 'accepted') AS e_accepted
                    FROM ereceipt_queue
                    WHERE NOT is_deleted
                    """))).first()
        tt_row = (await session.execute(text("""
                    SELECT
                        count(*) FILTER (WHERE status = 'pending') AS t_pending,
                        count(*) FILTER (WHERE status = 'failed') AS t_failed,
                        count(*) FILTER (WHERE status = 'reported') AS t_reported
                    FROM tt_events
                    WHERE NOT is_deleted
                    """))).first()
        last_errors = (await session.execute(text("""
                    SELECT 'ereceipt' AS source, last_error
                    FROM ereceipt_queue
                    WHERE NOT is_deleted AND last_error IS NOT NULL
                    ORDER BY updated_at DESC NULLS LAST
                    LIMIT 1
                    """))).first()
        tt_error = (await session.execute(text("""
                    SELECT last_error
                    FROM tt_events
                    WHERE NOT is_deleted AND last_error IS NOT NULL
                    ORDER BY updated_at DESC NULLS LAST
                    LIMIT 1
                    """))).scalar_one_or_none()
    except Exception as exc:  # noqa: BLE001 - the dashboard must still render
        logger.warning("operational health: external-operations query failed: %s", exc)
        return {**empty, "available": False, "detail": str(exc)[:300]}

    e_pending = int(row.e_pending or 0) if row is not None else 0
    e_failed = int(row.e_failed or 0) if row is not None else 0
    t_pending = int(tt_row.t_pending or 0) if tt_row is not None else 0
    t_failed = int(tt_row.t_failed or 0) if tt_row is not None else 0
    return {
        "ereceipt": {
            "pending": e_pending,
            "failed": e_failed,
            "accepted": int(row.e_accepted or 0) if row is not None else 0,
            "last_error": last_errors.last_error if last_errors is not None else None,
        },
        "tt_events": {
            "pending": t_pending,
            "failed": t_failed,
            "reported": int(tt_row.t_reported or 0) if tt_row is not None else 0,
            "last_error": tt_error,
        },
        "total_pending": e_pending + t_pending,
        "total_failed": e_failed + t_failed,
        "available": True,
    }


def service_state() -> dict[str, object]:
    """ETA/EDA service mode, in the words the owner can act on.

    The adapters are the source of truth: a simulator in production is
    fail-closed (queued rows are never marked accepted), and the owner needs to
    see that instead of a silently green compliance page.
    """
    settings = get_settings()
    eta_simulated = eta_adapter.adapter_is_simulated()
    eda_simulated = eda_tt_adapter.adapter_is_simulated()
    production = bool(settings.is_production)
    return {
        "eta": {
            "mode": "simulator" if eta_simulated else "credentials_configured",
            "fail_closed_active": production and eta_simulated,
            "state": (
                "blocked_no_credentials"
                if production and eta_simulated
                else ("simulator" if eta_simulated else "ready")
            ),
            "detail": (
                "Real ETA credentials (client_id/secret + X.509 seal) are not configured; "
                "e-receipts queue locally and are never marked accepted in production."
                if eta_simulated
                else "Real ETA credentials are configured."
            ),
        },
        "eda": {
            "mode": "simulator" if eda_simulated else "channel_configured",
            "fail_closed_active": production and eda_simulated,
            "state": (
                "blocked_no_channel"
                if production and eda_simulated
                else ("simulator" if eda_simulated else "ready")
            ),
            "detail": (
                "The EDA track & trace reporting channel is not configured; events queue "
                "locally and are never marked reported in production."
                if eda_simulated
                else "The EDA reporting channel is configured."
            ),
        },
    }


def _probe_printer(host: str, port: int, timeout: float) -> dict[str, object]:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return {"reachable": True, "detail": None}
    except OSError as exc:
        return {"reachable": False, "detail": str(exc)[:200]}


async def printer_section() -> dict[str, object]:
    """Configured printer + a TCP reachability probe (never a print job)."""
    settings = get_settings()
    host = settings.printer_host
    if not host:
        return {
            "configured": False,
            "host": None,
            "port": None,
            "reachable": None,
            "detail": "No ESC/POS printer is configured on this device.",
        }
    port = int(settings.printer_port)
    timeout = min(float(settings.printer_timeout_seconds), _PRINTER_PROBE_TIMEOUT_SECONDS)
    probe = await asyncio.to_thread(_probe_printer, host, port, timeout)
    return {
        "configured": True,
        "host": host,
        "port": port,
        "reachable": probe["reachable"],
        "detail": probe["detail"],
    }


async def _recent_errors(
    session: AsyncSession | None, *, limit: int = 10
) -> list[dict[str, object]]:
    if session is None:
        return []
    try:
        rows = (
            await session.execute(
                text("""
                    SELECT action, created_at, entity_type, metadata
                    FROM audit_logs
                    WHERE action = ANY(:actions)
                    ORDER BY created_at DESC
                    LIMIT :lim
                    """),
                {"actions": list(_RECENT_ERROR_ACTIONS), "lim": limit},
            )
        ).all()
    except Exception as exc:  # noqa: BLE001
        logger.warning("operational health: recent-errors query failed: %s", exc)
        return []
    out: list[dict[str, object]] = []
    for row in rows:
        meta = row.metadata if isinstance(row.metadata, dict) else {}
        error = meta.get("error") if isinstance(meta, dict) else None
        out.append(
            {
                "at": row.created_at.isoformat() if row.created_at else None,
                "action": row.action,
                "entity_type": row.entity_type,
                "message": (str(error)[:300] if error is not None else None),
            }
        )
    return out


def _disk_section() -> dict[str, object]:
    settings = get_settings()
    data_dir = default_data_dir()
    backup_dir = backup_service.default_backup_dir()
    return {
        "data": backup_service.free_space_report(data_dir),
        "backups": backup_service.free_space_report(backup_dir),
        "secondary": (
            backup_service.free_space_report(settings.backup_secondary_path)
            if settings.backup_secondary_path
            else None
        ),
        "min_free_bytes": int(settings.disk_free_min_bytes),
    }


def _backup_section() -> dict[str, object]:
    settings = get_settings()
    return backup_service.backup_health(
        backup_dir=backup_service.default_backup_dir(),
        secondary_dir=settings.backup_secondary_path,
        min_free_bytes=int(settings.disk_free_min_bytes),
        max_age_hours=float(settings.backup_max_age_hours),
    )


async def build_report(session: AsyncSession | None) -> dict[str, Any]:
    """The whole dashboard payload. Each section fails independently."""
    settings = get_settings()
    database = await _database_section(session)
    backup = _backup_section()
    external = await _external_operations_section(session)
    printer = await printer_section()
    errors = await _recent_errors(session)

    verdicts: list[dict[str, object]] = []
    if database["status"] != "ready":
        verdicts.append(
            {"code": "database_not_ready", "severity": "critical", "detail": database.get("reason")}
        )
    raw_backup_issues = backup.get("issues")
    for issue in raw_backup_issues if isinstance(raw_backup_issues, list) else []:
        verdicts.append(
            {
                "code": issue.get("code"),
                "severity": (
                    "critical"
                    if issue.get("code") in ("backup_corrupt", "backup_never_run", "disk_space_low")
                    else "warning"
                ),
                "detail": issue.get("detail"),
            }
        )
    if external.get("total_failed"):
        verdicts.append(
            {
                "code": "external_operations_failed",
                "severity": "warning",
                "detail": (
                    f"{external['total_failed']} external operation(s) failed and are waiting"
                ),
            }
        )
    if printer.get("configured") and printer.get("reachable") is False:
        verdicts.append(
            {"code": "printer_unreachable", "severity": "warning", "detail": printer.get("detail")}
        )

    return {
        "generated_at": dt.datetime.now(dt.UTC).isoformat(),
        "app": {
            "version": __version__,
            "environment": settings.pharmaos_env,
            "is_production": bool(settings.is_production),
            "started_at": _STARTED_AT.isoformat(),
            "uptime_seconds": uptime_seconds(),
        },
        "database": database,
        "backup": backup,
        "disk": _disk_section(),
        "external_operations": external,
        "services": service_state(),
        "printer": printer,
        "recent_errors": errors,
        "verdicts": verdicts,
        "overall": "ok" if not any(v["severity"] == "critical" for v in verdicts) else "critical",
    }
