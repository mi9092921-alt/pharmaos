"""Python port of packages/db/scripts/apply-migrations.sh (installer decision 7).

Identical semantics to the bash runner, which stays the CI/scratch path:
- every migration file applies in ONE transaction, in filename order;
- applied versions are tracked in ``_pharmaos_migrations``;
- code-defined seeds (RBAC) re-apply on EVERY run — idempotent, "code wins";
- UTF-8 end to end (asyncpg speaks UTF-8 natively — the psql console-codepage
  mojibake class of bugs cannot happen here).

Device path (no bash/psql on the device): asyncpg only. Multi-statement files
with plpgsql bodies work because asyncpg executes parameterless statements
through the simple query protocol.

One deliberate improvement over the bash script: the version INSERT happens
inside the SAME transaction as the migration, so a crash can never leave a
migration applied-but-untracked.
"""

import os
import re
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path

import asyncpg

# Called with the pending versions BEFORE any of them is applied, but only on
# a database that already has applied migrations (an upgrade — never a fresh
# install). If it raises, nothing is applied (fail-safe, R-05).
BeforePendingHook = Callable[[list[str]], Awaitable[None]]

_MIGRATIONS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS _pharmaos_migrations (
    version     TEXT PRIMARY KEY,
    applied_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
"""


class MigrationError(RuntimeError):
    """A migration failed; the transaction (and version row) rolled back."""


def _frozen_data_dir() -> Path | None:
    """PyInstaller onedir data root (sys._MEIPASS = <install>
    esourcespi    _internal) when frozen; None in dev/CI."""
    import sys

    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass) / "pharmaos-data"
    return None


def default_migrations_dir() -> Path:
    """Frozen device bundle -> PHARMAOS_MIGRATIONS_DIR -> repo layout."""
    env = os.environ.get("PHARMAOS_MIGRATIONS_DIR")
    if env:
        return Path(env)
    frozen = _frozen_data_dir()
    if frozen is not None:
        return frozen / "migrations"
    # .../apps/api/src/pharmaos_api/migrations_runner.py -> repo root
    repo_root = Path(__file__).resolve().parents[4]
    return repo_root / "supabase" / "migrations"


def default_seeds_dir() -> Path:
    env = os.environ.get("PHARMAOS_SEEDS_DIR")
    if env:
        return Path(env)
    frozen = _frozen_data_dir()
    if frozen is not None:
        return frozen / "seeds"
    repo_root = Path(__file__).resolve().parents[4]
    return repo_root / "packages" / "db" / "seeds"


def _load_migrations(migrations_dir: Path) -> list[tuple[str, str]]:
    return [
        (file.stem, file.read_text(encoding="utf-8"))
        for file in sorted(migrations_dir.glob("*.sql"))
    ]


def _load_seeds(seeds_dir: Path) -> list[tuple[str, str]]:
    return [
        (file.name, file.read_text(encoding="utf-8")) for file in sorted(seeds_dir.glob("*.sql"))
    ]


async def _ensure_database_async(dsn: str) -> None:
    """Create the target database when the cluster is fresh (device-init
    provisioned the CLUSTER; the app database is created on first migrate)."""
    import asyncpg as _ap

    try:
        conn = await _ap.connect(dsn)
        await conn.close()
        return
    except _ap.InvalidCatalogNameError:
        pass
    dbname = dsn.rsplit("/", 1)[1].split("?")[0]
    # CREATE DATABASE cannot take a bind parameter, so the identifier is validated
    # strictly (it comes from operator config, never from a request) and quoted.
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,62}", dbname):
        raise MigrationError(f"Refusing to create database with unsafe name: {dbname!r}")
    admin_dsn = dsn.rsplit("/", 1)[0] + "/postgres"
    conn = await _ap.connect(admin_dsn)
    try:
        await conn.execute(f'CREATE DATABASE "{dbname}"')
    finally:
        await conn.close()


async def run_migrations_async(
    dsn: str,
    *,
    migrations: list[tuple[str, str]],
    seeds: list[tuple[str, str]],
    before_pending: BeforePendingHook | None = None,
) -> dict[str, object]:
    """Apply pre-loaded migrations + seeds. ``migrations``/``seeds`` carry
    (version-or-filename, sql) — loaded synchronously by run_migrations().

    ``before_pending`` (upgrade safety, R-05) runs once, before the first
    pending migration, when the database already has applied versions. A
    failure aborts the whole run with :class:`MigrationError`: no migration
    and no seed is applied, so the device keeps its pre-upgrade state."""
    await _ensure_database_async(dsn)

    applied: list[str] = []
    skipped: list[str] = []
    seed_names: list[str] = []

    conn = await asyncpg.connect(dsn)
    try:
        await conn.execute(_MIGRATIONS_TABLE_SQL)
        tracked = await conn.fetch("SELECT version FROM _pharmaos_migrations")
        done = {row["version"] for row in tracked}

        pending = [version for version, _ in migrations if version not in done]
        if pending and done and before_pending is not None:
            try:
                await before_pending(pending)
            except Exception as exc:
                raise MigrationError(
                    f"pre-migration safeguard failed; {len(pending)} pending "
                    f"migration(s) NOT applied: {exc}"
                ) from exc

        for version, sql in migrations:
            if version in done:
                skipped.append(version)
                continue
            try:
                async with conn.transaction():
                    await conn.execute(sql)
                    await conn.execute(
                        "INSERT INTO _pharmaos_migrations(version) VALUES ($1)", version
                    )
            except Exception as exc:
                raise MigrationError(f"migration {version} failed and rolled back: {exc}") from exc
            applied.append(version)

        for name, sql in seeds:
            await conn.execute(sql)
            seed_names.append(name)

        # A ledger row whose subtotal disagrees with its line items stays
        # invisible until someone refunds or reports on it (migration 000300
        # deliberately does not repair history). Surface it here, on every
        # migrate/upgrade, so nobody ships a database that already has one.
        try:
            ledger_mismatches = int(
                await conn.fetchval("SELECT count(*) FROM ledger_subtotal_mismatches()") or 0
            )
            if ledger_mismatches:
                samples = await conn.fetch(
                    "SELECT kind, id FROM ledger_subtotal_mismatches() LIMIT 5"
                )
                print(  # noqa: T201 - migrate output is the operator's channel
                    f"WARNING: {ledger_mismatches} ledger row(s) carry a subtotal that does "
                    "not match their line items: "
                    + ", ".join(f"{row['kind']} {row['id']}" for row in samples),
                    file=sys.stderr,
                )
        except Exception:  # a missing helper must never fail a migration
            ledger_mismatches = 0
    finally:
        await conn.close()

    return {
        "applied": applied,
        "skipped": skipped,
        "seeds": seed_names,
        "ledger_mismatches": ledger_mismatches,
    }


def run_migrations(
    dsn: str,
    *,
    migrations_dir: Path | None = None,
    seeds_dir: Path | None = None,
    before_pending: BeforePendingHook | None = None,
) -> dict[str, object]:
    """Sync entry point (CLI/backup-restore). Returns applied/skipped/seeds."""
    from pharmaos_api.utils_async import run_coro_sync

    return run_coro_sync(
        run_migrations_async(
            dsn,
            migrations=_load_migrations(migrations_dir or default_migrations_dir()),
            seeds=_load_seeds(seeds_dir if seeds_dir is not None else default_seeds_dir()),
            before_pending=before_pending,
        )
    )
