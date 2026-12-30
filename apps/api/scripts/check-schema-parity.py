#!/usr/bin/env python3
"""Does this database have the schema the code writes to?

Compares a live database against SQLAlchemy's own metadata - the same models the
services insert through - rather than against a hand-written list. A hand-written
list is a second thing that can drift, and the drift it cannot see is exactly the
one that hurts: a migration file that exists, applies cleanly, and leaves a table
the code needs uncreated.

Why this is a gate and not a note: a fresh install is what the first pharmacy
does. Our test databases were migrated incrementally and are ahead of what a
reset produces, so every suite stayed green while a fresh database was missing
columns. That is the shape of failure this checks for.

Usage:
    python scripts/check-schema-parity.py <dsn>

Exit 0 when every table and column the models declare exists; exit 1 listing
what is missing.
"""

from __future__ import annotations

import asyncio
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import asyncpg  # noqa: E402

from pharmaos_api.models import Base  # noqa: E402

CREATE_TABLE = re.compile(
    r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?"
    r'(?:(?:"?[a-zA-Z_][a-zA-Z0-9_]*"?)\s*\.\s*)?"?([a-zA-Z_][a-zA-Z0-9_]*)"?',
    re.IGNORECASE,
)


def tables_created_by_migrations(migrations_dir: Path) -> set[str]:
    """Every table a migration creates, whether or not a model covers it.

    The models alone are not the whole schema: supplier_ledger_entries is written
    through SQL, has no ORM class, and a reset that skipped its migration would
    pass a model-only check while the supplier balance endpoint failed on the
    first call. A hand-written list would drift; the migrations cannot.
    """

    names: set[str] = set()
    for file in sorted(migrations_dir.glob("*.sql")):
        sql = file.read_text(encoding="utf-8")
        # Comments name tables too ("-- CREATE TABLE dataset.alias is replaced
        # wholesale"), and a comment is not a statement: strip both forms first.
        sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
        sql = re.sub(r"--[^\n]*", " ", sql)
        names.update(CREATE_TABLE.findall(sql))
    return names


async def missing_schema(dsn: str, migrations_dir: Path) -> tuple[list[str], list[str]]:
    conn = await asyncpg.connect(dsn)
    try:
        rows = await conn.fetch(
            # Every user schema, not just public: the reference layer lives in
            # its own schemas, and a table there is as required as one in public.
            "SELECT table_schema, table_name, column_name FROM information_schema.columns"
            " WHERE table_schema NOT IN ('pg_catalog', 'information_schema')"
        )
    finally:
        await conn.close()

    present: dict[str, set[str]] = {}
    for row in rows:
        present.setdefault(row["table_name"], set()).add(row["column_name"])

    missing_tables: list[str] = []
    missing_columns: list[str] = []
    for name in sorted(tables_created_by_migrations(migrations_dir) - set(present)):
        missing_tables.append(name)
    for table in Base.metadata.sorted_tables:
        if table.name not in present:
            missing_tables.append(table.name)
            continue
        for column in table.columns:
            if column.name not in present[table.name]:
                missing_columns.append(f"{table.name}.{column.name}")
    return missing_tables, missing_columns


def default_migrations_dir() -> Path:
    return Path(__file__).resolve().parents[3] / "supabase" / "migrations"


async def main(dsn: str) -> int:
    migrations_dir = default_migrations_dir()
    missing_tables, missing_columns = await missing_schema(dsn, migrations_dir)
    if not missing_tables and not missing_columns:
        print(
            f"schema parity OK - {len(Base.metadata.sorted_tables)} model table(s) and "
            f"{len(tables_created_by_migrations(migrations_dir))} migration table(s) present"
        )
        return 0
    print(
        f"schema parity FAILED: {len(missing_tables)} missing table(s), "
        f"{len(missing_columns)} missing column(s)"
    )
    for name in missing_tables:
        print(f"  missing table  {name}")
    for name in missing_columns:
        print(f"  missing column {name}")
    return 1


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: check-schema-parity.py <dsn>")
    sys.exit(asyncio.run(main(sys.argv[1])))
