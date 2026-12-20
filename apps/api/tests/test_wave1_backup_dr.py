"""Wave 1 §2 — backup and disaster recovery, on top of the existing subsystem.

The encrypted backup, its scheduling, its checksum sidecar, its retention prune
and the restore drill already existed; these tests pin the Wave 1 additions:

  - the SECOND destination (USB / external disk) is written, hashed and pruned,
  - a copy that does not match its checksum fails the JOB instead of passing,
  - the health verdict names the specific problem (never-run / corrupt / low
    disk),
  - a restore into a DIFFERENT database reproduces the source counts (the
    data-level half of "restore on another machine").
"""

import asyncio
import os
import subprocess
from pathlib import Path

import asyncpg
import pytest

from pharmaos_api.config import get_settings
from pharmaos_api.services import backup_service
from tests.rbac_seed_support import (
    fetch_permission_codes,
)
from tests.rbac_seed_support import (
    seeded_permission_codes as _seeded_permission_codes,
)


@pytest.fixture(autouse=True)
def _lock_in_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Dev `default_data_dir()` is the CWD, so the POSIX maintenance lock would be
    created inside the repo (apps/api/.pharmaos-maintenance.lock). Keep it in tmp:
    a test must never leave state in the working tree."""
    monkeypatch.setattr("pharmaos_api.maintenance.default_data_dir", lambda: tmp_path)


@pytest.fixture
def settings_env(monkeypatch: pytest.MonkeyPatch):
    """Point settings at test paths; the settings object is lru_cached."""

    def _apply(**env: object) -> None:
        for key, value in env.items():
            monkeypatch.setenv(key, str(value))
        get_settings.cache_clear()

    yield _apply
    get_settings.cache_clear()


@pytest.fixture
def drill_db_url() -> str:
    """A disposable database for the restore drill."""
    base = os.environ["DATABASE_URL"]
    admin_url = base.rsplit("/", 1)[0] + "/postgres"
    drill_url = base.rsplit("/", 1)[0] + "/pharmaos_drill_wave1"
    subprocess.run(
        ["psql", admin_url, "-qc", "DROP DATABASE IF EXISTS pharmaos_drill_wave1;"], check=True
    )
    subprocess.run(["psql", admin_url, "-qc", "CREATE DATABASE pharmaos_drill_wave1;"], check=True)
    return drill_url


def test_second_destination_is_written_verified_and_pruned(
    tmp_path: Path, settings_env
) -> None:  # type: ignore[no-untyped-def]
    primary = tmp_path / "primary"
    secondary = tmp_path / "usb"
    settings_env(BACKUP_PATH=primary, BACKUP_SECONDARY_PATH=secondary, BACKUP_KEEP_COUNT=2)

    result = backup_service.create_backup_job(primary, cloud=False)
    secondary_file = secondary / str(result["secondary_file_name"])
    assert secondary_file.is_file()
    assert result["secondary_verified"] is True
    assert backup_service.verify_checksum(secondary_file)

    # Retention applies to BOTH destinations, so a USB stick cannot fill up
    # while the internal disk stays tidy.
    for _ in range(3):
        backup_service.create_backup_job(primary, cloud=False)
    assert len(list(primary.glob(f"*{backup_service.BACKUP_SUFFIX}"))) == 2
    assert len(list(secondary.glob(f"*{backup_service.BACKUP_SUFFIX}"))) == 2


def test_a_corrupt_second_copy_fails_the_job_and_is_recorded(
    tmp_path: Path, settings_env, monkeypatch: pytest.MonkeyPatch
) -> None:  # type: ignore[no-untyped-def]
    primary = tmp_path / "primary"
    secondary = tmp_path / "usb"
    settings_env(BACKUP_PATH=primary, BACKUP_SECONDARY_PATH=secondary)

    real_copy = backup_service.copy_to_secondary

    def corrupting_copy(backup_file: Path, secondary_dir: Path) -> Path:
        copied = real_copy(backup_file, secondary_dir)
        copied.write_bytes(copied.read_bytes()[:-8])  # a half-written USB copy
        return copied

    monkeypatch.setattr(backup_service, "copy_to_secondary", corrupting_copy)

    with pytest.raises(backup_service.BackupError, match="secondary"):
        backup_service.create_backup_job(primary, cloud=False)

    status = backup_service.read_backup_status(primary)
    assert status is not None and status["status"] == "failure"
    assert "secondary" in str(status["error"]).lower()


def test_retention_refuses_to_wipe_history(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        backup_service.prune_old_backups(tmp_path, keep=0)


def test_health_verdict_names_the_problem(tmp_path: Path) -> None:
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()

    never = backup_service.backup_health(
        backup_dir=backup_dir,
        secondary_dir=None,
        min_free_bytes=1,
        max_age_hours=36,
    )
    assert {issue["code"] for issue in never["issues"]} >= {"backup_never_run"}
    assert never["state"] == "attention"

    # A corrupt newest file must never read as a healthy backup.
    backup_file = backup_service.create_backup(backup_dir)
    backup_service.write_checksum(backup_file)
    backup_file.write_bytes(backup_file.read_bytes() + b"bitrot")
    corrupt = backup_service.backup_health(
        backup_dir=backup_dir, secondary_dir=None, min_free_bytes=1, max_age_hours=36
    )
    assert "backup_corrupt" in {issue["code"] for issue in corrupt["issues"]}

    # Low disk is its own finding, with the configured minimum.
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    backup_service.write_checksum(backup_service.create_backup(fresh))
    low = backup_service.backup_health(
        backup_dir=fresh,
        secondary_dir=None,
        min_free_bytes=10**18,
        max_age_hours=36,
    )
    assert "disk_space_low" in {issue["code"] for issue in low["issues"]}


def test_restore_reproduces_counts_in_another_database(
    tmp_path: Path, drill_db_url: str, seeded_user: dict
) -> None:
    """The automated half of "restore on another machine": a backup restored
    into a DIFFERENT database carries the same business counts."""
    backup_file = backup_service.create_backup(tmp_path)
    counts = backup_service.restore_drill(backup_file, drill_database_url=drill_db_url)
    assert counts["users"] >= 1
    # The expected permissions come from the seed that was applied, so a new
    # permission code cannot leave this assertion behind (it said 50 while the
    # seed inserted 53), and the drill's set must match it exactly.
    seeded_permissions = _seeded_permission_codes()
    assert counts["permissions"] == len(seeded_permissions)
    restored_permissions = asyncio.new_event_loop().run_until_complete(
        fetch_permission_codes(drill_db_url)
    )
    assert restored_permissions == seeded_permissions

    async def _source_counts() -> dict[str, int]:
        conn = await asyncpg.connect(os.environ["DATABASE_URL"])
        try:
            return {
                "invoices": int(await conn.fetchval("SELECT COUNT(*) FROM invoices")),
                "medications": int(await conn.fetchval("SELECT COUNT(*) FROM medications")),
            }
        finally:
            await conn.close()

    source = asyncio.new_event_loop().run_until_complete(_source_counts())
    assert {key: counts[key] for key in source} == source
