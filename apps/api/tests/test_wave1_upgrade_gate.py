"""Wave 1 §3 — upgrade safety: mandatory pre-upgrade backup, preflight, rollback.

Covers the parts of "signed installer, rollback-able updates, no data loss,
migration preflight, documented rollback" that are testable without Windows:
the gate that stands between a schema change and the pharmacy's data.
"""

import asyncio
import os
import subprocess
from pathlib import Path

import asyncpg
import pytest

from pharmaos_api.migrations_runner import (
    MigrationError,
    _load_migrations,
    default_migrations_dir,
    run_migrations,
)
from pharmaos_api.services import backup_service, readiness, upgrade_gate


@pytest.fixture(autouse=True)
def _lock_in_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Dev `default_data_dir()` is the CWD, so the POSIX maintenance lock would be
    created inside the repo (apps/api/.pharmaos-maintenance.lock). Keep it in tmp:
    a test must never leave state in the working tree."""
    monkeypatch.setattr("pharmaos_api.maintenance.default_data_dir", lambda: tmp_path)


_PROBE_VERSION = "20991231000000_wave1_probe"


@pytest.fixture
def backup_dir(tmp_path: Path) -> Path:
    target = tmp_path / "backups"
    target.mkdir()
    return target


@pytest.fixture
def drill_db_url() -> str:
    base = os.environ["DATABASE_URL"]
    admin_url = base.rsplit("/", 1)[0] + "/postgres"
    drill_url = base.rsplit("/", 1)[0] + "/pharmaos_drill_gate"
    subprocess.run(
        ["psql", admin_url, "-qc", "DROP DATABASE IF EXISTS pharmaos_drill_gate;"], check=True
    )
    subprocess.run(["psql", admin_url, "-qc", "CREATE DATABASE pharmaos_drill_gate;"], check=True)
    return drill_url


def _applied_versions() -> set[str]:
    async def _go() -> set[str]:
        conn = await asyncpg.connect(os.environ["DATABASE_URL"])
        try:
            rows = await conn.fetch("SELECT version FROM _pharmaos_migrations")
            return {row["version"] for row in rows}
        finally:
            await conn.close()

    return asyncio.run(_go())


def _invoice_count() -> int:
    async def _go() -> int:
        conn = await asyncpg.connect(os.environ["DATABASE_URL"])
        try:
            return int(await conn.fetchval("SELECT count(*) FROM invoices"))
        finally:
            await conn.close()

    return asyncio.run(_go())


def test_preflight_on_current_schema_requires_no_backup(backup_dir: Path) -> None:
    migrations = _load_migrations(default_migrations_dir())
    report = asyncio.run(
        upgrade_gate.preflight(
            os.environ["DATABASE_URL"],
            migrations=migrations,
            backup_dir=backup_dir,
            min_free_bytes=1,
        )
    )
    assert report["database_reachable"] is True
    assert report["pending"] == []
    assert report["backup_required"] is False
    assert report["upgrade_needed"] is False


def test_pending_upgrade_takes_a_mandatory_backup_and_records_the_receipt(
    backup_dir: Path,
) -> None:
    migrations = _load_migrations(default_migrations_dir())
    fake = [*migrations, (_PROBE_VERSION, "SELECT 1;")]
    report = asyncio.run(
        upgrade_gate.preflight(
            os.environ["DATABASE_URL"],
            migrations=fake,
            backup_dir=backup_dir,
            min_free_bytes=1,
        )
    )
    assert report["pending"] == [_PROBE_VERSION]
    assert report["backup_required"] is True

    state = upgrade_gate.ensure_pre_migration_backup(backup_dir=backup_dir, report=report)
    assert state is not None
    recorded = backup_dir / str(state["backup_file"])
    assert recorded.is_file()
    assert backup_service.verify_checksum(recorded)
    assert state["to_schema"] == backup_service.SUPPORTED_SCHEMA_VERSION

    receipt = upgrade_gate.read_upgrade_state(backup_dir)
    assert receipt is not None
    assert receipt["backup_file"] == state["backup_file"]


def test_upgrade_is_blocked_when_the_backup_fails(
    backup_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    migrations = _load_migrations(default_migrations_dir())
    fake = [*migrations, (_PROBE_VERSION, "SELECT 1;")]
    report = asyncio.run(
        upgrade_gate.preflight(
            os.environ["DATABASE_URL"],
            migrations=fake,
            backup_dir=backup_dir,
            min_free_bytes=1,
        )
    )

    def exploding_job(*_args: object, **_kwargs: object) -> dict[str, object]:
        raise backup_service.BackupError("disk full during pg_dump")

    monkeypatch.setattr(backup_service, "create_backup_job", exploding_job)
    with pytest.raises(upgrade_gate.UpgradeBlockedError):
        upgrade_gate.ensure_pre_migration_backup(backup_dir=backup_dir, report=report)

    # The gate must be visible to the installer/desktop, not just in a log.
    block = upgrade_gate.last_block()
    assert block is not None and block["reason"] == "upgrade_backup_failed"
    ready = asyncio.run(readiness.check_readiness())
    assert ready["status"] == "unavailable"
    assert ready["reason"] == "upgrade_backup_failed"
    upgrade_gate.clear_block()
    assert upgrade_gate.last_block() is None


def test_successful_upgrade_then_rollback_restores_the_previous_data(
    tmp_path: Path, backup_dir: Path, drill_db_url: str
) -> None:
    """Upgrade applies, then the recorded pre-upgrade backup is the rollback:
    restoring it reproduces the data and the new table does not exist there."""
    invoices_before = _invoice_count()
    probe_sql = (
        "CREATE TABLE wave1_upgrade_probe (id integer PRIMARY KEY);"
        "INSERT INTO wave1_upgrade_probe VALUES (1);"
    )
    # A migrations directory that contains every real migration plus one new
    # one: exactly what the next release will look like on this device.
    upgrade_dir = tmp_path / "upgrade-migrations"
    upgrade_dir.mkdir()
    for path in default_migrations_dir().glob("*.sql"):
        (upgrade_dir / path.name).write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    (upgrade_dir / f"{_PROBE_VERSION}.sql").write_text(probe_sql, encoding="utf-8")
    fake = _load_migrations(upgrade_dir)
    report = asyncio.run(
        upgrade_gate.preflight(
            os.environ["DATABASE_URL"],
            migrations=fake,
            backup_dir=backup_dir,
            min_free_bytes=1,
        )
    )
    state = upgrade_gate.ensure_pre_migration_backup(backup_dir=backup_dir, report=report)
    assert state is not None

    applied = run_migrations(os.environ["DATABASE_URL"], migrations_dir=upgrade_dir)
    assert applied["applied"] == [_PROBE_VERSION]
    assert _PROBE_VERSION in _applied_versions()

    # Idempotent: a second run applies nothing.
    again = run_migrations(os.environ["DATABASE_URL"], migrations_dir=upgrade_dir)
    assert again["applied"] == []

    # Rollback = restore the receipt's backup into a different database.
    backup_file = backup_dir / str(state["backup_file"])
    counts = backup_service.restore_drill(backup_file, drill_database_url=drill_db_url)
    assert counts["invoices"] == invoices_before

    async def _probe_absent() -> bool:
        conn = await asyncpg.connect(drill_db_url)
        try:
            return await conn.fetchval("SELECT to_regclass('public.wave1_upgrade_probe')") is None
        finally:
            await conn.close()

    assert asyncio.run(_probe_absent()) is True

    # Leave the QA database as we found it.
    async def _drop() -> None:
        conn = await asyncpg.connect(os.environ["DATABASE_URL"])
        try:
            await conn.execute("DROP TABLE IF EXISTS wave1_upgrade_probe")
            await conn.execute(
                "DELETE FROM _pharmaos_migrations WHERE version = $1", _PROBE_VERSION
            )
        finally:
            await conn.close()

    asyncio.run(_drop())


def test_failed_migration_rolls_back_and_leaves_the_schema_intact(
    tmp_path: Path, backup_dir: Path
) -> None:
    bad_version = "20991231000001_wave1_broken"
    bad_dir = tmp_path / "migrations"
    bad_dir.mkdir()
    for path in default_migrations_dir().glob("*.sql"):
        (bad_dir / path.name).write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    (bad_dir / f"{bad_version}.sql").write_text(
        "CREATE TABLE wave1_broken_probe (id integer); SELECT * FROM no_such_table;",
        encoding="utf-8",
    )

    with pytest.raises(MigrationError):
        run_migrations(os.environ["DATABASE_URL"], migrations_dir=bad_dir)

    assert bad_version not in _applied_versions()

    async def _no_table() -> bool:
        conn = await asyncpg.connect(os.environ["DATABASE_URL"])
        try:
            return await conn.fetchval("SELECT to_regclass('public.wave1_broken_probe')") is None
        finally:
            await conn.close()

    assert asyncio.run(_no_table()) is True
