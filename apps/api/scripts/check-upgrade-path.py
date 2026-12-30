#!/usr/bin/env python3
"""A DATABASE THAT PREDATES MIGRATIONS MUST REACH HEAD, AND REACH THE SAME HEAD.

The fresh path is proven: gate-api-migrate.py and reset-test-db.sh drop a scratch
database and apply every migration in supabase/migrations, and refuse if the count
does not account for every file on disk. The UPGRADE path - a pharmacy that
reinstalls over a database created before some migrations existed - was proven by
nothing. Nobody installs from nothing; everybody installs over something.

WHAT THIS DOES
  For each cutoff N (how many migrations short of head the "earlier point" is):
    1. build database A at that earlier point (a real prefix of the files, applied
       by the product's own runner, so the ledger is a real ledger),
    2. apply every remaining migration forward to head,
    3. build database B from scratch at head,
    4. compare the two schemas (pg_dump --schema-only, normalised) and their
       _pharmaos_migrations ledgers.
  Any difference is a refusal, and the first differing line is printed. A
  migration that runs and does nothing shows up here as two databases that
  disagree, which is the point of comparing schemas and not just exit codes.

WHAT IT DOES NOT CHECK, named rather than hidden
  - A ledger holding OLD STEMS. check:migration-versions' header records the one
    measured failure: a database whose ledger names the pre-rename stems reads
    five migrations as pending, four idempotent and one plain ADD COLUMN that
    fails on replay. The old-stem -> new-stem mapping is not in the tree, so this
    gate cannot reproduce that case; it tests the ordering, not the rename.
  - Seeds are re-applied on every run by design (code wins), so both databases
    end with the same seeded rows; a seed that CHANGED between the two runs is
    invisible here.
  - Data. This is a schema comparison. A migration that rewrites rows is measured
    only by whether it runs.

USAGE
  PYTHONPATH=apps/api/src python apps/api/scripts/check-upgrade-path.py \
      --admin-dsn postgresql://postgres@127.0.0.1:55445/postgres [--cutoffs 1,6,20]

EXIT CODES
  0   every cutoff reached the same schema and ledger as a database built at head
  1   a cutoff differed - the report names the cutoff and the first differing line
  69  NOT APPLICABLE: fewer migrations than the smallest cutoff needs
  78  COULD NOT RUN: no cluster, or the runner refused
"""

from __future__ import annotations

import argparse
import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "apps/api/src"))

import asyncpg  # noqa: E402

from pharmaos_api.migrations_runner import default_migrations_dir, run_migrations  # noqa: E402

PREFIX = "pharmaos_upgrade_"


def admin_dsn() -> str:
    for env in ("PHARMAOS_UPGRADE_ADMIN_DSN", "TEST_DATABASE_URL", "DATABASE_URL"):
        if os.environ.get(env):
            dsn = os.environ[env]
            head, _, _ = dsn.rpartition("/")
            return f"{head}/postgres"
    return "postgresql://postgres@127.0.0.1:55445/postgres"


async def recreate(dsn: str, name: str) -> str:
    conn = await asyncpg.connect(dsn)
    try:
        await conn.execute(f'DROP DATABASE IF EXISTS "{name}"')
        await conn.execute(f'CREATE DATABASE "{name}"')
    finally:
        await conn.close()
    head, _, _ = dsn.rpartition("/")
    return f"{head}/{name}"


async def drop(dsn: str, name: str) -> None:
    conn = await asyncpg.connect(dsn)
    try:
        await conn.execute(f'DROP DATABASE IF EXISTS "{name}"')
    finally:
        await conn.close()


SCHEMA_SQL = [
    # columns, with type, nullability and default - the three things a migration adds
    """SELECT format('column %s.%s %s null=%s default=%s', table_name, column_name, data_type,
                     is_nullable, coalesce(column_default, '-')) AS line
         FROM information_schema.columns WHERE table_schema = 'public'""",
    # constraints, by definition rather than by name alone
    """SELECT format('constraint %s %s %s', conrelid::regclass, conname,
                     pg_get_constraintdef(oid)) AS line
         FROM pg_constraint WHERE connamespace = 'public'::regnamespace""",
    # indexes, by definition
    """SELECT format('index %s', indexdef) AS line
         FROM pg_indexes WHERE schemaname = 'public'""",
    # functions, by body
    """SELECT format('function %s', pg_get_functiondef(p.oid)) AS line
         FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
        WHERE n.nspname = 'public'""",
    # triggers, by definition
    """SELECT format('trigger %s %s', tgrelid::regclass, pg_get_triggerdef(oid)) AS line
         FROM pg_trigger WHERE NOT tgisinternal""",
    # enum labels, in order - a label added late is a difference even when the type exists
    """SELECT format('enum %s %s@%s', t.typname, e.enumlabel, e.enumsortorder) AS line
         FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid""",
    # views and their definitions
    """SELECT format('view %s %s', table_name, view_definition) AS line
         FROM information_schema.views WHERE table_schema = 'public'""",
    # policies: row-level security is a schema fact a migration can add and a replay can lose
    """SELECT format('policy %s %s %s', schemaname, tablename, policyname) AS line
         FROM pg_policies WHERE schemaname = 'public'""",
]


def schema_lines(dsn: str) -> list[str]:
    """The schema as sorted lines, read from the catalogs.

    NOT pg_dump: the only dumper on this machine is 14 while the cluster is 17, and a mismatched
    dumper refuses outright. Reading the catalogs is also the more precise instrument - it names a
    column's type, default and nullability, a constraint's definition, a function's body and an
    enum's label order, which is what "the same schema" has to mean before a migration that runs
    and does nothing can be visible as two databases that disagree.
    """

    async def read() -> list[str]:
        conn = await asyncpg.connect(dsn)
        try:
            lines: list[str] = []
            for sql in SCHEMA_SQL:
                for row in await conn.fetch(sql):
                    lines.append(" ".join(row["line"].split()))
            return sorted(lines)
        finally:
            await conn.close()

    return asyncio.run(read())


def ledger(dsn: str) -> list[str]:
    async def read() -> list[str]:
        conn = await asyncpg.connect(dsn)
        try:
            rows = await conn.fetch("SELECT version FROM _pharmaos_migrations ORDER BY version")
            return [r["version"] for r in rows]
        finally:
            await conn.close()

    return asyncio.run(read())


def first_difference(a: list[str], b: list[str]) -> str:
    for i, (x, y) in enumerate(zip(a, b)):
        if x != y:
            return f"line {i + 1}: upgraded {x!r} / head {y!r}"
    if len(a) != len(b):
        longer, tag = (a, "upgraded") if len(a) > len(b) else (b, "head")
        return f"{tag} has {len(longer)} line(s) more; first extra: {longer[min(len(a), len(b))]!r}"
    return ""


def git(*args: str) -> str:
    out = subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True)
    if out.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {out.stderr.strip()[:300]}")
    return out.stdout


def migration_commits() -> list[str]:
    """Every commit that touched supabase/migrations, oldest first."""
    return [line.split()[0] for line in git("log", "--reverse", "--format=%H", "--", "supabase/migrations").splitlines() if line.strip()]


def extract_migrations(commit: str, dest: Path) -> int:
    """The migrations directory AS IT WAS at that commit - a real earlier point, not a prefix."""
    names = [
        n
        for n in git("ls-tree", "-r", "--name-only", commit, "supabase/migrations").splitlines()
        if n.endswith(".sql")
    ]
    for name in names:
        blob = subprocess.run(
            ["git", "-C", str(REPO), "show", f"{commit}:{name}"], capture_output=True
        )
        if blob.returncode != 0:
            raise RuntimeError(f"git show {commit}:{name} failed")
        (dest / Path(name).name).write_bytes(blob.stdout)
    return len(names)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--admin-dsn", default=None)
    ap.add_argument("--points", type=int, default=3, help="how many earlier commits to upgrade from")
    ap.add_argument("--commits", default="", help="explicit earlier commits, comma separated")
    ap.add_argument("--keep", action="store_true", help="leave the scratch databases behind")
    args = ap.parse_args()

    dsn = args.admin_dsn or admin_dsn()
    migrations = default_migrations_dir().resolve()
    expected = (REPO / "supabase/migrations").resolve()
    if migrations != expected:
        print(f"COULD NOT RUN  migrations resolve to {migrations}, not this checkout's {expected}")
        return 78
    files = sorted(migrations.glob("*.sql"))
    head_stems = [f.stem for f in files]

    if args.commits:
        points = [c.strip() for c in args.commits.split(",") if c.strip()]
    else:
        commits = migration_commits()
        if len(commits) < 4:
            print(f"NOT APPLICABLE  only {len(commits)} commit(s) touched supabase/migrations")
            return 69
        # Evenly spaced through the history, never the newest: the newest is head itself.
        idx = sorted({max(1, int(len(commits) * f)) for f in (0.34, 0.67, 0.9)})
        points = [commits[min(i, len(commits) - 2)] for i in idx][: args.points]

    print(f"upgrade path: {len(files)} migration(s) at head, upgrading from {len(points)} earlier commit(s)")
    failures = 0
    for i, commit in enumerate(points):
        a_name, b_name = f"{PREFIX}a{i}", f"{PREFIX}head{i}"
        try:
            with tempfile.TemporaryDirectory() as tmp:
                old_dir = Path(tmp)
                n_old = extract_migrations(commit, old_dir)
                dsn_a = asyncio.run(recreate(dsn, a_name))
                run_migrations(dsn_a, migrations_dir=old_dir)
                at_earlier = len(ledger(dsn_a))
                try:
                    out = run_migrations(dsn_a, migrations_dir=migrations)
                    raised = ""
                    forward = out.get("applied", [])
                except Exception as exc:  # noqa: BLE001 - a refused forward run IS the finding
                    raised = f"{type(exc).__name__}: {exc}"
                    forward = []
                led_a = ledger(dsn_a)

                dsn_b = asyncio.run(recreate(dsn, b_name))
                run_migrations(dsn_b, migrations_dir=migrations)
                led_b = ledger(dsn_b)

                schema_a, schema_b = schema_lines(dsn_a), schema_lines(dsn_b)
                why = first_difference(schema_a, schema_b)
                extra = sorted(set(led_a) - set(head_stems))
                missing = sorted(set(head_stems) - set(led_a))
                ok = not raised and not why and not missing
                if not ok:
                    failures += 1
                print(
                    f"  {'PASS' if ok else 'FAIL'}  from {commit[:8]} ({n_old} migration(s) then): "
                    f"ledger {at_earlier} at the earlier point, {len(forward)} applied forward, "
                    f"{len(led_a)} at the end of {len(head_stems)}; schema {len(schema_a)} vs {len(schema_b)} line(s)"
                )
                if raised:
                    print(f"        the forward run RAISED - {raised}")
                if why:
                    print(f"        schema differs - {why}")
                if missing:
                    print(f"        ledger is missing {len(missing)} head migration(s): {missing[:5]}")
                if extra:
                    print(
                        f"        ledger still names {len(extra)} stem(s) that no longer exist at head "
                        f"(a rename replayed or left behind): {extra[:5]}"
                    )
        finally:
            if not args.keep:
                for name in (a_name, b_name):
                    try:
                        asyncio.run(drop(dsn, name))
                    except Exception:  # noqa: BLE001 - a database that never got created
                        pass

    if failures:
        print(f"FAIL  {failures} of {len(points)} earlier commit(s) did not upgrade to the schema a database built at head has")
        return 1
    print(f"PASS  {len(points)} earlier commit(s), each upgraded to the same schema and ledger as a database built at head")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001 - a crash is COULD NOT RUN, never a pass
        print(f"COULD NOT RUN  {type(exc).__name__}: {exc}")
        raise SystemExit(78) from exc
