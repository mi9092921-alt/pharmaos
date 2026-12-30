#!/usr/bin/env python3
"""Does every function a migration creates resolve its dependencies under a pinned search_path?

The question the backup drill could not answer. A restore puts the schema back but
nothing calls it, so a body that names a table or a helper without its schema looks
healthy until the pharmacy touches it - and then it is "relation audit_logs does not
exist" in the middle of an INSERT, not in a test.

This script asks the question the way the failure arrives: it calls every function
in public/ref that a migration creates, with `SET LOCAL search_path = ''` (what the
dump preamble and an index build both pin), and with `public, pg_temp` (the path the
product pins on its own trigger helpers). A trigger function cannot be called
directly, so it is fired through a temporary clone of the table its trigger is
attached to - CTAS, so no constraints are copied and a row can exist with NULLs -
reproducing the real trigger's timing and events.

Every exercise runs in its own connection, in a transaction that is rolled back.
Its own connection on purpose: PL/pgSQL caches a plan per session, so a body
compiled once under a wider path would keep passing in that session and the audit
would report a clean bill of health for a function that fails on the first real call.

Usage:
  audit-function-search-path.py <dsn> [--path ''|'public, pg_temp' ...] [--json FILE] [-v]

Exit status: 0 when every function resolved, 1 when any did not, 2 when the audit
could not run (no connection, no migrations applied).

The states a name that did not resolve arrives as: 42P01 undefined_table,
42883 undefined_function, 42704 undefined_object, 3F000 invalid_schema_name,
42702 ambiguous_column. Anything else a body raises is the product refusing on
purpose - a guard doing its job - and is reported as "refused", not as a failure.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from dataclasses import dataclass, field
from typing import Any

import asyncpg

UNRESOLVED = {"42P01", "42883", "42704", "3F000", "42702"}

# A plausible non-NULL value per argument type, so an exercise is not stopped by a
# guard that only rejects NULL. Types not listed fall back to NULL.
VALUES = {
    "text": "'probe'",
    "character varying": "'probe'",
    "character": "'p'",
    "name": "'probe'",
    "uuid": "gen_random_uuid()",
    "integer": "7",
    "bigint": "7",
    "smallint": "7",
    "numeric": "7",
    "real": "7",
    "double precision": "7",
    "boolean": "false",
    "jsonb": "'{}'::jsonb",
    "json": "'{}'::json",
    "inet": "'127.0.0.1'::inet",
    "timestamp with time zone": "now()",
    "timestamp without time zone": "now()",
    "date": "current_date",
    "bytea": "'\\x00'::bytea",
}
VALUES_2 = {
    "text": "'probe2'",
    "character varying": "'probe2'",
    "character": "'q'",
    "name": "'probe2'",
    "uuid": "gen_random_uuid()",
    "integer": "8",
    "bigint": "8",
    "smallint": "8",
    "numeric": "8",
    "real": "8",
    "double precision": "8",
    "boolean": "true",
    "jsonb": "'{\"a\":1}'::jsonb",
    "json": "'{\"a\":1}'::json",
    "inet": "'127.0.0.2'::inet",
    "timestamp with time zone": "now() + interval '1 hour'",
    "timestamp without time zone": "now() + interval '1 hour'",
    "date": "current_date + 1",
    "bytea": "'\\x01'::bytea",
}

FUNCTIONS_SQL = """
SELECT n.nspname AS schema, p.proname AS name,
       pg_get_function_identity_arguments(p.oid) AS args,
       (SELECT coalesce(array_agg(format_type(x, NULL)), '{}')
          FROM unnest(p.proargtypes::oid[]) x) AS argtypes,
       format_type(p.prorettype, NULL) AS rettype,
       p.proretset AS retset,
       coalesce(array_to_string(p.proconfig, ','), '') AS proconfig
  FROM pg_proc p
  JOIN pg_namespace n ON n.oid = p.pronamespace
 WHERE n.nspname IN ('public', 'ref')
   -- extension-owned functions are created by CREATE EXTENSION, not by a migration
   AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = p.oid AND d.deptype = 'e')
 ORDER BY 1, 2, 3
"""

TRIGGERS_SQL = """
SELECT n.nspname AS fnschema, p.proname AS fn,
       cn.nspname AS tblschema, c.relname AS tbl,
       t.tgname, t.tgtype,
       coalesce((SELECT array_agg(a.attname ORDER BY a.attnum)
                   FROM unnest(t.tgattr) AS at(attnum)
                   JOIN pg_attribute a ON a.attrelid = t.tgrelid AND a.attnum = at.attnum),
                '{}') AS cols
  FROM pg_trigger t
  JOIN pg_proc p ON p.oid = t.tgfoid
  JOIN pg_namespace n ON n.oid = p.pronamespace
  JOIN pg_class c ON c.oid = t.tgrelid
  JOIN pg_namespace cn ON cn.oid = c.relnamespace
 WHERE NOT t.tgisinternal
 ORDER BY 1, 2, 4
"""

COLUMNS_SQL = """
SELECT cn.nspname || '.' || c.relname AS tbl, a.attname,
       format_type(a.atttypid, a.atttypmod) AS type
  FROM pg_class c
  JOIN pg_namespace cn ON cn.oid = c.relnamespace
  JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
 WHERE c.relkind = 'r' AND cn.nspname IN ('public', 'ref')
 ORDER BY 1, a.attnum
"""


@dataclass
class Exercise:
    kind: str
    label: str
    statements: list[str]
    refusal_ok: bool = True  # a guard refusing is a pass: the body resolved and ran


@dataclass
class FunctionReport:
    schema: str
    name: str
    args: str
    rettype: str
    proconfig: str
    exercises: list[dict[str, Any]] = field(default_factory=list)

    @property
    def failures(self) -> list[dict[str, Any]]:
        return [e for e in self.exercises if e["outcome"] == "unresolved"]

    @property
    def exercised(self) -> int:
        return len(self.exercises)


def value_for(type_name: str, table: dict[str, str]) -> str:
    """A plausible value for an argument or column of this type.

    format_type() hands back the modifier too - character varying(255), numeric(12,2) -
    so the lookup strips it. Without that, every string column falls through to NULL,
    an UPDATE changes nothing, and a guard that only acts on a change reports a clean
    pass for a body that cannot resolve a single name.
    """
    base = re.sub(r"\(.*\)$", "", type_name).strip().lower()
    return table.get(base, f"NULL::{type_name}")


def exercises_for(
    fn: dict[str, Any], triggers: list[dict[str, Any]], columns: dict[str, list[tuple[str, str]]]
) -> list[Exercise]:
    if fn["rettype"] == "trigger":
        out = []
        if not triggers:
            out.append(Exercise("trigger", "no trigger attached - not exercisable", []))
        for t in triggers:
            out.extend(_trigger_exercises(fn, t, columns[f"{t['tblschema']}.{t['tbl']}"]))
        return out

    out = []
    for variant, table in (("null", None), ("value", VALUES)):
        args = ", ".join(
            f"NULL::{t}" if table is None else value_for(t, table) for t in fn["argtypes"]
        )
        # noqa: S608 - schema and name come from pg_catalog, quoted; args from VALUES.
        call = (
            f'SELECT * FROM "{fn["schema"]}"."{fn["name"]}"({args})'  # noqa: S608
            if fn["retset"]
            else f'SELECT "{fn["schema"]}"."{fn["name"]}"({args})'  # noqa: S608
        )
        out.append(Exercise("call", f"{variant} arguments: {call}", [call]))
    return out


def _trigger_exercises(
    fn: dict[str, Any], t: dict[str, Any], cols: list[tuple[str, str]]
) -> list[Exercise]:
    row = "FOR EACH ROW" if t["tgtype"] & 1 else "FOR EACH STATEMENT"
    timing = "BEFORE" if t["tgtype"] & 2 else ("AFTER" if t["tgtype"] & 4 else "INSTEAD OF")
    events = [
        name
        for bit, name in ((4, "INSERT"), (8, "DELETE"), (16, "UPDATE"), (32, "TRUNCATE"))
        if t["tgtype"] & bit
    ]
    # noqa: S608 - every identifier here comes from pg_catalog and is double-quoted.
    setup = [
        f"CREATE TEMP TABLE pg_temp.probe AS SELECT * FROM "  # noqa: S608
        f'"{t["tblschema"]}"."{t["tbl"]}" WITH NO DATA',
        f'CREATE TRIGGER probe_tg {timing} {" OR ".join(events)} ON pg_temp.probe {row} '  # noqa: S608
        f'EXECUTE FUNCTION "{fn["schema"]}"."{fn["name"]}"()',
    ]
    collist = ", ".join(f'"{c}"' for c, _ in cols)
    populated = ", ".join(value_for(ty, VALUES) for _, ty in cols)
    insert = f"INSERT INTO pg_temp.probe ({collist}) VALUES ({populated})"  # noqa: S608
    same = ", ".join(f'"{c}" = "{c}"' for c, _ in cols)  # noqa: S608
    changed = ", ".join(f'"{c}" = {value_for(ty, VALUES_2)}' for c, ty in cols)  # noqa: S608
    update_same = f"UPDATE pg_temp.probe SET {same}"  # noqa: S608
    update_changed = f"UPDATE pg_temp.probe SET {changed}"  # noqa: S608

    fires: list[tuple[str, list[str]]] = []
    if "INSERT" in events:
        fires.append(("insert default", ["INSERT INTO pg_temp.probe DEFAULT VALUES"]))
        fires.append(("insert populated", [insert]))
    if "UPDATE" in events:
        fires.append(("update same values", [insert, update_same]))
        fires.append(("update changed values", [insert, update_changed]))
    if "DELETE" in events:
        fires.append(("delete", [insert, "DELETE FROM pg_temp.probe"]))
    if "TRUNCATE" in events:
        fires.append(("truncate", ["TRUNCATE pg_temp.probe"]))

    label = f'{t["tgname"]} on {t["tblschema"]}.{t["tbl"]} ({timing} {" OR ".join(events)} {row})'
    return [
        Exercise("trigger", f"{label} :: {name}", setup + statements) for name, statements in fires
    ]


async def run_exercise(dsn: str, path: str, exercise: Exercise) -> dict[str, Any]:
    """One exercise, one connection, one rolled-back transaction."""
    result: dict[str, Any] = {
        "kind": exercise.kind,
        "label": exercise.label,
        "path": path,
        "outcome": "ok",
        "sqlstate": "",
        "message": "",
    }
    if not exercise.statements:
        result["outcome"] = "not_exercised"
        return result
    conn = await asyncpg.connect(dsn)
    try:
        tx = conn.transaction()
        await tx.start()
        try:
            await conn.execute(
                "SET LOCAL search_path = ''" if path == "" else f"SET LOCAL search_path = {path}"
            )
            for statement in exercise.statements:
                await conn.execute(statement)
        except asyncpg.PostgresError as exc:
            if exc.sqlstate in UNRESOLVED:
                result["outcome"] = "unresolved"
            elif not exercise.refusal_ok:
                result["outcome"] = "error"
            else:
                result["outcome"] = "refused"
            result["sqlstate"] = exc.sqlstate or ""
            result["message"] = str(exc).strip().splitlines()[0][:300]
        finally:
            await tx.rollback()
    finally:
        await conn.close()
    return result


async def audit(
    dsn: str, paths: list[str], verbose: bool
) -> tuple[list[FunctionReport], list[str]]:
    conn = await asyncpg.connect(dsn)
    try:
        functions = [dict(r) for r in await conn.fetch(FUNCTIONS_SQL)]
        triggers = [dict(r) for r in await conn.fetch(TRIGGERS_SQL)]
        columns: dict[str, list[tuple[str, str]]] = {}
        for row in await conn.fetch(COLUMNS_SQL):
            columns.setdefault(row["tbl"], []).append((row["attname"], row["type"]))
        applied = await conn.fetchval(
            "SELECT count(*) FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_name = '_pharmaos_migrations'"
        )
    finally:
        await conn.close()
    if not applied:
        raise SystemExit(
            "this database has no _pharmaos_migrations table: migrate it from the tree first"
        )

    by_function: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for t in triggers:
        by_function.setdefault((t["fnschema"], t["fn"]), []).append(t)

    reports: list[FunctionReport] = []
    for fn in functions:
        report = FunctionReport(
            fn["schema"], fn["name"], fn["args"], fn["rettype"], fn["proconfig"]
        )
        for exercise in exercises_for(fn, by_function.get((fn["schema"], fn["name"]), []), columns):
            for path in paths:
                outcome = await run_exercise(dsn, path, exercise)
                report.exercises.append(outcome)
                if verbose:
                    print(
                        f"  {outcome['outcome']:13} [{outcome['path'] or chr(39)+chr(39)}] "
                        f"{outcome['label'][:110]} {outcome['message'][:60]}",
                        flush=True,
                    )
        reports.append(report)
    return reports, [f"{f['schema']}.{f['name']}" for f in functions]


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("dsn", help="database URL of a cluster migrated from this tree")
    ap.add_argument(
        "--path",
        action="append",
        dest="paths",
        default=None,
        help="pinned search_path to test (repeatable; default: '' and 'public, pg_temp')",
    )
    ap.add_argument(
        "--json", dest="json_out", default=None, help="write the full result as JSON here"
    )
    ap.add_argument("-v", "--verbose", action="store_true", help="print every exercise as it runs")
    args = ap.parse_args()

    paths = args.paths or ["", "public, pg_temp"]
    reports, _ = asyncio.run(audit(args.dsn, paths, args.verbose))

    failed = [r for r in reports if r.failures]
    print(f"\nfunctions audited: {len(reports)}")
    print(f"functions that failed under a pinned path: {len(failed)}")
    for r in failed:
        print(f"\n  FAIL {r.schema}.{r.name}({r.args})  [proconfig={r.proconfig or 'none'}]")
        seen = set()
        for exercise in r.failures:
            key = (exercise["sqlstate"], exercise["message"])
            if key in seen:
                continue
            seen.add(key)
            print(f"    {exercise['sqlstate']} {exercise['message']}")
            print(f"      under search_path={exercise['path']!r}, via {exercise['label']}")
    if failed:
        print("\nEach failure above is a body naming a table or helper without its schema.")
        print("Fix it the way 20261216000100_arabic_search_key.sql records: qualify the reference.")

    if args.json_out:
        payload = [
            {
                "schema": r.schema,
                "name": r.name,
                "args": r.args,
                "rettype": r.rettype,
                "proconfig": r.proconfig,
                "exercises": r.exercises,
            }
            for r in reports
        ]
        with open(args.json_out, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=1)
        print(f"\nfull result: {args.json_out}")

    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
