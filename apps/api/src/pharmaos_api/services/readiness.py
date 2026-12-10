"""Readiness for the installer's gate (plan §6.6, G12).

Liveness is `/api/v1/health`: it answers 200 even with no database, because it
only says the process is up. Readiness is different — the app is not usable until
the database answers AND the schema is the one this build expects. A build that
starts against an older schema would serve wrong data rather than fail, which is
the worst outcome for a pharmacy, so readiness refuses instead.
"""

from __future__ import annotations

import logging
import re

from sqlalchemy import text

from pharmaos_api.db import get_session_factory
from pharmaos_api.services.backup_service import SUPPORTED_SCHEMA_VERSION

logger = logging.getLogger(__name__)

_VERSION_PREFIX = re.compile(r"^(\d+)")


def normalize_schema_version(raw: str | None) -> str | None:
    """Migrations are tracked by version; some installs stored the file name.

    A stored `20261208000100_mobile_devices_pairing.sql` and `20261208000100` are
    the same schema, so compare the leading digits rather than the raw string.
    """
    if not raw:
        return None
    match = _VERSION_PREFIX.match(raw.strip())
    return match.group(1) if match else None


async def _probe_database() -> str | None:
    """Return the highest applied migration, or raise if the database is unreachable."""
    async with get_session_factory()() as session:
        row = await session.execute(text("SELECT MAX(version) FROM _pharmaos_migrations"))
        return row.scalar_one_or_none()


async def check_readiness() -> dict[str, object]:
    expected = normalize_schema_version(SUPPORTED_SCHEMA_VERSION)
    # Wave 1 §3: an upgrade that refused to start (pre-upgrade backup failed)
    # leaves the old schema in place on purpose. Readiness must say why, or the
    # installer/desktop only sees "unavailable" and nobody knows the cause.
    from pharmaos_api.services import upgrade_gate

    block = upgrade_gate.last_block()
    if block is not None:
        return {
            "status": "unavailable",
            "reason": str(block.get("reason")),
            "detail": block.get("detail"),
            "expected_schema": expected,
        }
    try:
        applied_raw = await _probe_database()
    except Exception as exc:  # noqa: BLE001 - any failure here is "not ready"
        logger.warning("readiness: database unreachable: %s", exc)
        return {"status": "unavailable", "reason": "db_unreachable", "expected_schema": expected}

    applied = normalize_schema_version(applied_raw)
    if applied is None or applied != expected:
        return {
            "status": "unavailable",
            "reason": "schema_mismatch",
            "schema": applied,
            "expected_schema": expected,
        }
    return {"status": "ready", "schema": applied, "expected_schema": expected}
