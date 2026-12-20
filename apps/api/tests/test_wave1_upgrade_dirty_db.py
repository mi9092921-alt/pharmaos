"""Wave 1 §3 - the upgrade gate against a database that is already dirty.

A pharmacy upgrading is never starting from a pristine QA database. This is the
state the gate has to survive: history written before an invariant existed, so
`ledger_subtotal_mismatches()` reports rows the migrations deliberately do not
repair.

Two things must both be true here:
  * the migrate warning fires (the operator hears about the dirty rows), and
  * the mandatory pre-upgrade backup is still taken - dirty data is a reason to
    back up, never a reason to refuse to back up.
"""

import asyncio
import os
import subprocess
from pathlib import Path

import asyncpg
import pytest

from pharmaos_api.migrations_runner import _load_migrations, default_migrations_dir, run_migrations
from pharmaos_api.services import backup_service, upgrade_gate


@pytest.fixture(autouse=True)
def _lock_in_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Dev `default_data_dir()` is the CWD, so the POSIX maintenance lock would be
    created inside the repo (apps/api/.pharmaos-maintenance.lock). Keep it in tmp:
    a test must never leave state in the working tree."""
    monkeypatch.setattr("pharmaos_api.maintenance.default_data_dir", lambda: tmp_path)


_PROBE_VERSION = "20991231000000_wave1_dirty_probe"


@pytest.fixture
def backup_dir(tmp_path: Path) -> Path:
    target = tmp_path / "backups"
    target.mkdir()
    return target


def _run_sql(sql: str, *args: object, dsn: str | None = None) -> None:
    async def _go() -> None:
        conn = await asyncpg.connect(dsn or os.environ["DATABASE_URL"])
        try:
            await conn.execute(sql, *args)
        finally:
            await conn.close()

    asyncio.run(_go())


def _fetchval(sql: str, *args: object, dsn: str | None = None) -> object:
    async def _go() -> object:
        conn = await asyncpg.connect(dsn or os.environ["DATABASE_URL"])
        try:
            return await conn.fetchval(sql, *args)
        finally:
            await conn.close()

    return asyncio.run(_go())


def _drill_url() -> str:
    base = os.environ["DATABASE_URL"]
    admin_url = base.rsplit("/", 1)[0] + "/postgres"
    drill_url = base.rsplit("/", 1)[0] + "/pharmaos_drill_dirty"
    subprocess.run(
        ["psql", admin_url, "-qc", "DROP DATABASE IF EXISTS pharmaos_drill_dirty;"], check=True
    )
    subprocess.run(["psql", admin_url, "-qc", "CREATE DATABASE pharmaos_drill_dirty;"], check=True)
    return drill_url


def _make_a_real_mismatch() -> tuple[str, str]:
    """Dirty one invoice the way history would be dirty: written before the
    constraint trigger existed. Returns (invoice_id, original_subtotal)."""
    invoice_id = _fetchval(
        "SELECT i.id::text FROM invoices i "
        "WHERE EXISTS (SELECT 1 FROM invoice_items ii WHERE ii.invoice_id = i.id) "
        "AND i.id NOT IN (SELECT id FROM ledger_subtotal_mismatches() WHERE kind = 'invoice') "
        "ORDER BY i.created_at DESC LIMIT 1"
    )
    if invoice_id is None:
        pytest.skip("no invoice with line items in the QA database")
    original = _fetchval("SELECT subtotal::text FROM invoices WHERE id = $1::uuid", invoice_id)
    # The constraint trigger is what keeps a *new* mismatch out; disabling it is
    # exactly the "row written before the invariant" case, not a bypass of the
    # code under test.
    _run_sql("ALTER TABLE invoices DISABLE TRIGGER trg_invoices_subtotal_check")
    try:
        _run_sql("UPDATE invoices SET subtotal = subtotal + 7 WHERE id = $1::uuid", invoice_id)
    finally:
        _run_sql("ALTER TABLE invoices ENABLE TRIGGER trg_invoices_subtotal_check")
    return str(invoice_id), str(original)


def _heal(invoice_id: str, original: str) -> None:
    _run_sql("ALTER TABLE invoices DISABLE TRIGGER trg_invoices_subtotal_check")
    try:
        _run_sql(
            "UPDATE invoices SET subtotal = $1::numeric WHERE id = $2::uuid", original, invoice_id
        )
    finally:
        _run_sql("ALTER TABLE invoices ENABLE TRIGGER trg_invoices_subtotal_check")


def _mismatch_count(dsn: str | None = None) -> int:
    return int(_fetchval("SELECT count(*) FROM ledger_subtotal_mismatches()", dsn=dsn) or 0)


def test_dirty_ledger_warns_on_migrate_and_still_gets_its_backup(backup_dir: Path) -> None:
    # The QA database may already carry mismatches from earlier tests; measure
    # the baseline so this test proves its own row is the one being reported.
    baseline = _mismatch_count()
    invoice_id, original = _make_a_real_mismatch()
    try:
        assert _mismatch_count() == baseline + 1

        # 1. The migrate path reports the dirty rows instead of staying silent.
        report = run_migrations(os.environ["DATABASE_URL"])
        assert int(report["ledger_mismatches"] or 0) >= baseline + 1

        # 2. A pending upgrade on the dirty database is still upgradeable: the
        #    mismatch is a warning, not a blocker.
        migrations = [*_load_migrations(default_migrations_dir()), (_PROBE_VERSION, "SELECT 1;")]
        preflight = asyncio.run(
            upgrade_gate.preflight(
                os.environ["DATABASE_URL"],
                migrations=migrations,
                backup_dir=backup_dir,
                min_free_bytes=1,
            )
        )
        assert preflight["pending"] == [_PROBE_VERSION]
        assert preflight["backup_required"] is True
        assert preflight["blockers"] == []

        # 3. The mandatory backup is taken, and it is a valid encrypted backup.
        state = upgrade_gate.ensure_pre_migration_backup(backup_dir=backup_dir, report=preflight)
        assert state is not None
        backup_file = backup_dir / str(state["backup_file"])
        assert backup_file.is_file()
        assert backup_service.verify_checksum(backup_file)
        assert upgrade_gate.last_block() is None

        # 4. The backup captured the dirty state, not a cleaned-up one: the
        #    rollback point still shows the mismatch, so a restore is honest.
        drill_url = _drill_url()
        backup_service.restore_drill(backup_file, drill_database_url=drill_url)
        assert _mismatch_count(dsn=drill_url) >= baseline + 1
    finally:
        _heal(invoice_id, original)

    # Healed: the QA database is back to exactly the ledger it had before.
    assert _mismatch_count() == baseline
