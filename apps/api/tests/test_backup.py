"""Backup subsystem: encrypted at rest, keys bundle included, restore drill
into a scratch DB succeeds, unconfigured cloud is a clean no-op."""

import os
import subprocess
from pathlib import Path

import asyncpg
import pytest

from pharmaos_api.services import backup_service
from tests.rbac_seed_support import seeded_permission_codes


@pytest.fixture
def drill_db_url() -> str:
    """A disposable database for the restore drill."""
    base = os.environ["DATABASE_URL"]  # ...:5433/pharmaos_test
    admin_url = base.rsplit("/", 1)[0] + "/postgres"
    drill_url = base.rsplit("/", 1)[0] + "/pharmaos_drill"
    subprocess.run(
        ["psql", admin_url, "-qc", "DROP DATABASE IF EXISTS pharmaos_drill;"], check=True
    )
    subprocess.run(["psql", admin_url, "-qc", "CREATE DATABASE pharmaos_drill;"], check=True)
    return drill_url


async def test_backup_roundtrip_and_restore_drill(
    tmp_path: Path, seeded_user: dict, drill_db_url: str
) -> None:
    backup_file = backup_service.create_backup(tmp_path)
    assert backup_file.suffix == backup_service.BACKUP_SUFFIX.lstrip(".") or str(
        backup_file
    ).endswith(backup_service.BACKUP_SUFFIX)

    raw = backup_file.read_bytes()
    # Encrypted at rest: no pg_dump magic ("PGDMP") and no obvious plaintext.
    assert b"PGDMP" not in raw
    assert seeded_user["username"].encode() not in raw
    assert b"jwt_private_key_pem" not in raw

    members = backup_service.decrypt_backup(backup_file)
    assert {"db.dump", "keys.json", "meta.json"} <= set(members)
    assert members["db.dump"].startswith(b"PGDMP")

    counts = backup_service.restore_drill(backup_file, drill_database_url=drill_db_url)
    assert counts["users"] >= 1  # the seeded user made it through the drill
    # Derived from the seed, never a literal: WAVE 2 keeps adding permissions
    # (this run added cashier.drawer_movement), and a stale literal here has
    # already broken this drill once.
    assert counts["permissions"] == len(seeded_permission_codes())

    # The drill is a recovery test, not only a decrypt test: every business
    # count used by the release runbook must match the source snapshot.
    conn = await asyncpg.connect(os.environ["DATABASE_URL"])
    try:
        source = {
            "users": int(await conn.fetchval("SELECT COUNT(*) FROM users")),
            "medications": int(await conn.fetchval("SELECT COUNT(*) FROM medications")),
            "invoices": int(await conn.fetchval("SELECT COUNT(*) FROM invoices")),
            "audit_logs": int(await conn.fetchval("SELECT COUNT(*) FROM audit_logs")),
        }
    finally:
        await conn.close()
    assert {key: counts[key] for key in source} == source


def test_tampered_backup_rejected(tmp_path: Path) -> None:
    backup_file = backup_service.create_backup(tmp_path)
    blob = bytearray(backup_file.read_bytes())
    blob[-1] ^= 0x01
    backup_file.write_bytes(bytes(blob))
    with pytest.raises(Exception, match=".*"):
        backup_service.decrypt_backup(backup_file)


def test_cloud_upload_noop_when_unconfigured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_ANON_KEY", raising=False)
    monkeypatch.delenv("BACKUP_CLOUD_BUCKET", raising=False)
    backup_file = backup_service.create_backup(tmp_path)
    assert backup_service.upload_to_cloud(backup_file) is False


async def test_backup_checksum_sidecar_written_and_verifies(tmp_path: Path) -> None:
    import hashlib

    backup_file = backup_service.create_backup(tmp_path)
    sidecar = backup_file.with_name(backup_file.name + backup_service.CHECKSUM_SUFFIX)
    assert sidecar.is_file()
    expected = hashlib.sha256(backup_file.read_bytes()).hexdigest()
    assert sidecar.read_text(encoding="ascii").startswith(expected)
    assert backup_service.verify_checksum(backup_file) is True
    # corruption flips the verdict
    corrupted = bytearray(backup_file.read_bytes())
    corrupted[-1] ^= 0x01
    backup_file.write_bytes(bytes(corrupted))
    assert backup_service.verify_checksum(backup_file) is False


def test_retention_keeps_newest_and_removes_sidecars(tmp_path: Path) -> None:
    names = [f"pharmaos_2026010{i}T000000Z{backup_service.BACKUP_SUFFIX}" for i in range(1, 6)]
    for i, name in enumerate(names):
        path = tmp_path / name
        path.write_bytes(b"x" * (10 + i))
        path.with_name(path.name + backup_service.CHECKSUM_SUFFIX).write_text("deadbeef\n")
        os.utime(path, (1_700_000_000 + i * 3600, 1_700_000_000 + i * 3600))

    deleted = backup_service.prune_old_backups(tmp_path, keep=2)

    remaining = sorted(p.name for p in tmp_path.glob(f"*{backup_service.BACKUP_SUFFIX}"))
    assert remaining == names[-2:]
    assert [p.name for p in deleted] == names[:3]
    # sidecars of the pruned copies are gone too; kept ones remain
    assert not (tmp_path / (names[0] + backup_service.CHECKSUM_SUFFIX)).exists()
    assert not (tmp_path / (names[2] + backup_service.CHECKSUM_SUFFIX)).exists()
    assert (tmp_path / (names[3] + backup_service.CHECKSUM_SUFFIX)).is_file()


def test_retention_refuses_to_keep_zero(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        backup_service.prune_old_backups(tmp_path, keep=0)


def test_new_cluster_pins_durability_contract(tmp_path: Path) -> None:
    (tmp_path / "postgresql.conf").write_text("fsync = off\n", encoding="utf-8")

    backup_service._pin_cluster_config(tmp_path, port=55433)

    config = (tmp_path / "postgresql.conf").read_text(encoding="utf-8")
    assert "wal_level = 'replica'" in config
    assert "synchronous_commit = 'on'" in config
    assert "fsync = 'on'" in config
    assert "full_page_writes = 'on'" in config
    assert "port = 55433" in config


def test_secondary_copy_is_atomic_and_checksum_verified(tmp_path: Path) -> None:
    source = tmp_path / "primary" / f"one{backup_service.BACKUP_SUFFIX}"
    secondary = tmp_path / "secondary"
    source.parent.mkdir()
    source.write_bytes(b"fictional backup bytes")

    copied = backup_service.copy_to_secondary(source, secondary)

    assert copied.read_bytes() == source.read_bytes()
    assert backup_service.verify_checksum(copied) is True
    assert not list(secondary.glob("*.tmp"))


def test_resolve_restore_log_dir_prefers_writable_logs_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_root = tmp_path / "ProgramData"
    pgdata = data_root / "pgdata"
    logs_dir = data_root / "logs"
    pgdata.mkdir(parents=True)
    logs_dir.mkdir(parents=True)

    # Simulate read-only data_root while logs_dir remains writable.
    original_writable = backup_service._is_dir_writable
    monkeypatch.setattr(
        backup_service,
        "_is_dir_writable",
        lambda path: False if path == data_root else original_writable(path),
    )

    assert backup_service._resolve_restore_log_dir(pgdata) == logs_dir


def test_recover_interrupted_swap_states(tmp_path: Path) -> None:
    # 1. Legacy sibling pgdata.previous -> pgdata
    legacy_pgdata = tmp_path / "legacy_pgdata"
    legacy_prev = tmp_path / "pgdata.previous"
    legacy_prev.mkdir()
    (legacy_prev / "PG_VERSION").write_text("17\n", encoding="utf-8")
    assert backup_service.recover_interrupted_swap(legacy_pgdata) is True
    assert (legacy_pgdata / "PG_VERSION").is_file()
    assert not legacy_prev.exists()

    # 2. In-place preparing crash (partial move to .pgdata.previous)
    pgdata = tmp_path / "pgdata"
    pgdata.mkdir()
    (pgdata / "postgresql.conf").write_text("port = 5433\n", encoding="utf-8")
    inplace_prev = pgdata / backup_service._INPLACE_PREVIOUS_NAME
    inplace_prev.mkdir()
    (inplace_prev / "PG_VERSION").write_text("17\n", encoding="utf-8")
    (pgdata / backup_service._PREPARING_MARKER_NAME).write_text("1", encoding="utf-8")
    (pgdata / f"{backup_service._STAGING_PREFIX}1234abcd").mkdir()

    assert backup_service.recover_interrupted_swap(pgdata) is True
    assert (pgdata / "PG_VERSION").is_file()
    assert (pgdata / "postgresql.conf").is_file()
    assert not inplace_prev.exists()
    assert not (pgdata / backup_service._PREPARING_MARKER_NAME).exists()
    assert not list(pgdata.glob(f"{backup_service._STAGING_PREFIX}*"))

    # 3. In-place promoting crash (partial new files + full old cluster)
    (pgdata / "PG_VERSION").unlink()
    (pgdata / "postgresql.conf").unlink()
    (pgdata / "partial_new.txt").write_text("partial", encoding="utf-8")
    inplace_prev.mkdir()
    (inplace_prev / "PG_VERSION").write_text("17\n", encoding="utf-8")
    (inplace_prev / "old.txt").write_text("old", encoding="utf-8")
    (pgdata / backup_service._PROMOTING_MARKER_NAME).write_text("1", encoding="utf-8")

    assert backup_service.recover_interrupted_swap(pgdata) is True
    assert not (pgdata / "partial_new.txt").exists()
    assert (pgdata / "old.txt").read_text(encoding="utf-8") == "old"
    assert not inplace_prev.exists()
    assert not (pgdata / backup_service._PROMOTING_MARKER_NAME).exists()

    # 4. Obsolete dir cleanup only (no recovery needed)
    obsolete = pgdata / f"{backup_service._OBSOLETE_PREFIX}deadbeef"
    obsolete.mkdir()
    (obsolete / "junk").write_text("x", encoding="utf-8")
    assert backup_service.recover_interrupted_swap(pgdata) is False
    assert not obsolete.exists()
    assert (pgdata / "old.txt").is_file()
