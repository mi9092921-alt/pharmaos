#!/usr/bin/env python3
"""Row counts and a content hash per table, so a migration can be proved not to touch data.

A schema migration that only replaces function bodies cannot lose rows - that is
reasoning, and reasoning is not evidence. This takes a fingerprint of every table
(count plus md5 of every row in a stable order) so the claim is an assertion: take
one before, apply the migration, take one after, diff them.

Usage:
  db-content-snapshot.py <dsn> before.json
  psql -1 -f <migration>.sql <dsn>
  db-content-snapshot.py <dsn> after.json
  db-content-snapshot.py --compare before.json after.json

Exit status: 0 when the two snapshots agree (or when only taking one), 1 when they
differ, naming the tables.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

import asyncpg

TABLES_SQL = """
SELECT n.nspname || '.' || c.relname AS table_name
  FROM pg_class c
  JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE c.relkind = 'r' AND n.nspname IN ('public', 'ref')
 ORDER BY 1
"""


async def snapshot(dsn: str) -> dict[str, tuple[int, str]]:
    conn = await asyncpg.connect(dsn)
    try:
        tables = [r["table_name"] for r in await conn.fetch(TABLES_SQL)]
        result: dict[str, tuple[int, str]] = {}
        for table in tables:
            schema, name = table.split(".", 1)
            # noqa: S608 - schema and table come from pg_catalog and are double-quoted.
            query = (
                "SELECT count(*) AS n, "  # noqa: S608
                "coalesce(md5(string_agg(x::text, '|' ORDER BY x::text)), '-') AS h "  # noqa: S608
                f'FROM "{schema}"."{name}" x'  # noqa: S608
            )
            row = await conn.fetchrow(query)
            result[table] = (row["n"], row["h"])
        return result
    finally:
        await conn.close()


def compare(before: dict, after: dict) -> list[str]:
    differing = []
    for table in sorted(set(before) | set(after)):
        if before.get(table) != after.get(table):
            differing.append(f"{table}: {before.get(table)} -> {after.get(table)}")
    return differing


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("dsn", nargs="?", help="database URL to fingerprint")
    ap.add_argument("out", nargs="?", help="write the fingerprint here")
    ap.add_argument(
        "--compare",
        nargs=2,
        metavar=("BEFORE", "AFTER"),
        help="compare two saved fingerprints instead of taking one",
    )
    args = ap.parse_args()

    if args.compare:
        with open(args.compare[0], encoding="utf-8") as handle:
            before = json.load(handle)
        with open(args.compare[1], encoding="utf-8") as handle:
            after = json.load(handle)
        differing = compare(before, after)
        rows_before = sum(v[0] for v in before.values())
        rows_after = sum(v[0] for v in after.values())
        print(f"tables compared: {len(set(before) | set(after))}")
        print(f"rows: {rows_before} -> {rows_after}")
        if differing:
            print(f"tables whose rows or content differ: {len(differing)}")
            for line in differing[:50]:
                print(f"  {line}")
            return 1
        print("tables whose rows or content differ: 0")
        return 0

    if not args.dsn or not args.out:
        ap.error("give a dsn and an output path, or --compare BEFORE AFTER")
    taken = asyncio.run(snapshot(args.dsn))
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(taken, handle, indent=0, sort_keys=True)
    print(f"{len(taken)} tables, {sum(v[0] for v in taken.values())} rows -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
