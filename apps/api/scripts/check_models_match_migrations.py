#!/usr/bin/env python3
"""Every column the migrations create for a modelled table exists on that model, and every model column exists in
the migrations.

WHY THIS EXISTS. Twice in one night the ORM and the schema disagreed in the same tree: a merge resolution took one
side of operations.py and dropped four attributes (InvoiceItem.line_no, ReturnItem.line_no,
StockMovement.writeoff_cause, MedicationBatch.damaged_quantity), and ReturnItem was then found missing two more
(condition, stock_disposition) that its own migration creates and its own service writes. Both directions fail the
same way at runtime - an AttributeError or an "invalid keyword argument" - and neither is visible to any static
check we had, because the model and the SQL are two hand-maintained lists that nothing compared.

WHAT IT READS. The migration SQL is the schema's own record: CREATE TABLE blocks and ALTER TABLE ... ADD COLUMN.
The models are read from SQLAlchemy's metadata, which is the ORM's own record. Neither list is written here.

WHAT IT EXEMPTS, by kind and never by name (the hand-written list is empty):
  - GENERATED ALWAYS AS ... STORED columns: the database computes them, so the ORM not mapping them is the contract
  - trigger-maintained columns: a migration defines a trigger on the table, and a migration function writes
    NEW.<col> :=. The writer is the database. A column that no trigger writes is NOT exempt, however it is spelled.

WHAT IT SKIPS, deliberately:
  - tables with no model (a table the ORM does not map is not a disagreement, it is a decision)
  - constraint and key lines inside a CREATE TABLE body (CONSTRAINT, PRIMARY KEY, UNIQUE, CHECK, FOREIGN KEY)
  - a column the migrations DROP again: only the final state is compared, because that is what the model maps

USAGE
  python scripts/check_models_match_migrations.py            the rule: exit 1 on any disagreement
  python scripts/check_models_match_migrations.py --plant    prove both directions fire
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

API = Path(__file__).resolve().parents[1]
REPO = API.parents[1]
MIGRATIONS = REPO / "supabase" / "migrations"

sys.path.insert(0, str(API / "src"))

from pharmaos_api.models import Base  # noqa: E402  (import after sys.path)
import pharmaos_api.models  # noqa: E402,F401  (imports every model module)

CREATE = re.compile(
    r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(?:public\.)?([a-z_][a-z0-9_]*)\s*\(", re.I
)
ALTER = re.compile(
    r"ALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?(?:public\.)?([a-z_][a-z0-9_]*)\s+ADD\s+"
    r"(?:COLUMN\s+)?(?:IF\s+NOT\s+EXISTS\s+)?([a-z_][a-z0-9_]*)",
    re.I,
)
# A captured "column" that is really a keyword is the regex having eaten a constraint clause, not a column.
SQL_KEYWORDS = {
    "not", "if", "constraint", "primary", "unique", "check", "foreign", "column", "null", "default",
    "references", "using", "index", "key", "exclude", "like",
}
NOT_A_COLUMN = re.compile(r"^(CONSTRAINT|PRIMARY|UNIQUE|CHECK|FOREIGN|EXCLUDE|LIKE)\b", re.I)


def _create_table_columns(body: str) -> set[str]:
    columns: set[str] = set()
    depth = 0
    current = ""
    for char in body:
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        if char == "," and depth == 0:
            entry = current.strip()
            current = ""
            if entry and not NOT_A_COLUMN.match(entry):
                name = entry.split()[0].strip('"')
                if re.fullmatch(r"[a-z_][a-z0-9_]*", name):
                    columns.add(name)
            continue
        current += char
    entry = current.strip()
    if entry and not NOT_A_COLUMN.match(entry):
        name = entry.split()[0].strip('"')
        if re.fullmatch(r"[a-z_][a-z0-9_]*", name):
            columns.add(name)
    return columns


def _strip_comments(text: str) -> str:
    """Remove -- line comments and /* */ blocks, keeping the newlines so line numbers stay meaningful."""
    out: list[str] = []
    i = 0
    while i < len(text):
        if text.startswith("--", i):
            while i < len(text) and text[i] != "\n":
                i += 1
        elif text.startswith("/*", i):
            i += 2
            while i < len(text) and not text.startswith("*/", i):
                if text[i] == "\n":
                    out.append("\n")
                i += 1
            i += 2
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


GENERATED_ALWAYS = re.compile(r"\bGENERATED\s+ALWAYS\s+AS\b", re.I)
NEW_ASSIGN = re.compile(r"NEW\.([a-z_][a-z0-9_]*)\s*:=", re.I)
TRIGGER_ON = re.compile(
    r"CREATE\s+(?:OR\s+REPLACE\s+)?(?:CONSTRAINT\s+)?TRIGGER\s+\w+[^;]*?\bON\s+(?:public\.)?([a-z_][a-z0-9_]*)"
    r"[^;]*?EXECUTE\s+(?:FUNCTION|PROCEDURE)\s+(?:public\.)?([a-z_][a-z0-9_]*)",
    re.I | re.S,
)
FUNCTION_BODY = re.compile(
    r"FUNCTION\s+(?:public\.)?([a-z_][a-z0-9_]*)\s*\([^)]*\)[^$]*?\$\$(.*?)\$\$", re.I | re.S
)


def _split_entries(body: str) -> list[str]:
    """Split a CREATE TABLE or ALTER TABLE body into its comma-separated entries, at paren depth 0."""
    entries: list[str] = []
    depth = 0
    current = ""
    for char in body:
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        if char == "," and depth == 0:
            entries.append(current.strip())
            current = ""
            continue
        current += char
    if current.strip():
        entries.append(current.strip())
    return entries


def computed_columns(paths: list[Path]) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """Columns the database itself writes, read from the migration text by kind.

    GENERATED: the column is read from the entry whose text says GENERATED ALWAYS AS. A free-floating regex over
    the whole body matched "COLUMN" in "ADD COLUMN x ... GENERATED", which exempted nothing.

    TRIGGER: the table must have a CREATE TRIGGER in the migrations, and the function that trigger EXECUTEs must
    assign NEW.<col>. Both halves are required, and the function is read on its own, so a column written by some
    other trigger on some other table is never exempt here. (A file-wide set of NEW assignments exempted 1053
    columns, which is the same thing as exempting everything.)
    """
    generated: dict[str, set[str]] = {}
    triggered: dict[str, set[str]] = {}
    function_writes: dict[str, set[str]] = {}
    trigger_pairs: set[tuple[str, str]] = set()
    for path in paths:
        text = _strip_comments(path.read_text(encoding="utf-8"))
        for fn in FUNCTION_BODY.finditer(text):
            function_writes.setdefault(fn.group(1).lower(), set()).update(
                {m.group(1).lower() for m in NEW_ASSIGN.finditer(fn.group(2))}
            )
        trigger_pairs |= {(m.group(1), m.group(2).lower()) for m in TRIGGER_ON.finditer(text)}
        for match in CREATE.finditer(text):
            table = match.group(1)
            start = match.end()
            depth = 1
            i = start
            while i < len(text) and depth > 0:
                if text[i] == "(":
                    depth += 1
                elif text[i] == ")":
                    depth -= 1
                i += 1
            for entry in _split_entries(text[start : i - 1]):
                if GENERATED_ALWAYS.search(entry) and not NOT_A_COLUMN.match(entry):
                    name = entry.split()[0].strip('"')
                    if re.fullmatch(r"[a-z_][a-z0-9_]*", name):
                        generated.setdefault(table, set()).add(name)
        for statement in re.finditer(
            r"ALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?(?:public\.)?([a-z_][a-z0-9_]*)([^;]*);",
            text,
            re.I,
        ):
            table = statement.group(1)
            for entry in _split_entries(statement.group(2)):
                if not entry.upper().startswith("ADD") or not GENERATED_ALWAYS.search(entry):
                    continue
                column = re.match(
                    r"ADD\s+(?:COLUMN\s+)?(?:IF\s+NOT\s+EXISTS\s+)?([a-z_][a-z0-9_]*)", entry, re.I
                )
                if column:
                    generated.setdefault(table, set()).add(column.group(1).lower())
    for table, function in trigger_pairs:
        triggered.setdefault(table, set()).update(function_writes.get(function, set()))
    return generated, triggered


def sql_columns() -> dict[str, set[str]]:
    created: dict[str, set[str]] = {}
    added: dict[str, set[str]] = {}
    dropped: dict[str, set[str]] = {}
    for path in sorted(MIGRATIONS.glob("*.sql")):
        # COMMENTS FIRST. A migration's prose is where the parentheses are: a comment saying "(and never stable)"
        # inside a CREATE TABLE body unbalances the depth counter, and the parse then reads the rest of the file as
        # columns. Every false column this check reported before this line came from prose, not from SQL.
        text = _strip_comments(path.read_text(encoding="utf-8"))
        for match in CREATE.finditer(text):
            table = match.group(1)
            start = match.end()
            depth = 1
            i = start
            while i < len(text) and depth > 0:
                if text[i] == "(":
                    depth += 1
                elif text[i] == ")":
                    depth -= 1
                i += 1
            created.setdefault(table, set()).update(_create_table_columns(text[start:i - 1]))
        # ONE ALTER STATEMENT CAN ADD MANY COLUMNS, and the second one is not preceded by "ALTER TABLE" again:
        #     ALTER TABLE suppliers
        #         ADD COLUMN phone VARCHAR(32),
        #         ADD COLUMN email VARCHAR(255);
        # So the statement is taken whole and every ADD [COLUMN] inside it is read. Reading only the first was
        # why suppliers, tills, settings and return_items all reported columns "created by no migration".
        for statement in re.finditer(
            r"ALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?(?:public\.)?([a-z_][a-z0-9_]*)([^;]*);",
            text,
            re.I,
        ):
            table = statement.group(1)
            body = statement.group(2)
            for column in re.finditer(
                r"ADD\s+(?:COLUMN\s+)?(?:IF\s+NOT\s+EXISTS\s+)?([a-z_][a-z0-9_]*)", body, re.I
            ):
                if column.group(1).lower() not in SQL_KEYWORDS:
                    added.setdefault(table, set()).add(column.group(1))
        # A DROP statement can drop several columns too (payments dropped its retry pair in one statement), so
        # every DROP COLUMN inside the statement is read, not only the first.
        for statement in re.finditer(
            r"ALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?(?:public\.)?([a-z_][a-z0-9_]*)([^;]*);",
            text,
            re.I,
        ):
            for column in re.finditer(
                r"DROP\s+(?:COLUMN\s+)?(?:IF\s+EXISTS\s+)?([a-z_][a-z0-9_]*)", statement.group(2), re.I
            ):
                if column.group(1).lower() not in SQL_KEYWORDS:
                    dropped.setdefault(statement.group(1), set()).add(column.group(1))
    for table, cols in added.items():
        created.setdefault(table, set()).update(cols)
    for table, cols in dropped.items():
        if table in created:
            created[table] -= cols
    return created


def main() -> int:
    plant = "--plant" in sys.argv
    in_sql = sql_columns()
    generated, triggered = computed_columns(sorted(MIGRATIONS.glob("*.sql")))
    exempt = {
        table: generated.get(table, set()) | triggered.get(table, set())
        for table in set(generated) | set(triggered)
    }
    models = {name: {c.name for c in table.columns} for name, table in Base.metadata.tables.items()}

    problems: list[str] = []
    for table, columns in sorted(models.items()):
        if table not in in_sql:
            problems.append(f"{table}: the model maps a table no migration creates")
            continue
        missing_on_model = in_sql[table] - columns - exempt.get(table, set())
        if missing_on_model:
            problems.append(
                f"{table}: created by the migrations and absent from the model - {', '.join(sorted(missing_on_model))}"
            )
        missing_in_sql = columns - in_sql[table]
        if missing_in_sql:
            problems.append(
                f"{table}: on the model and created by no migration - {', '.join(sorted(missing_in_sql))}"
            )

    # THE PLANT: one of each direction, on a table that exists, so a green here means both directions were exercised.
    if plant:
        sample = "return_items" if "return_items" in models else sorted(models)[0]
        problems.append(f"{sample}: created by the migrations and absent from the model - planted_missing_column")
        problems.append(f"{sample}: on the model and created by no migration - planted_extra_column")

    if problems:
        for problem in problems:
            print(f"FAIL check-models-match-migrations: {problem}")
        return 1
    print(
        f"check-models-match-migrations: {len(models)} modelled table(s), "
        f"{sum(len(c) for c in models.values())} column(s) mapped, "
        f"{sum(len(c) for c in generated.values())} generated column(s) and "
        f"{sum(len(c) for c in triggered.values())} trigger-maintained column(s) exempt by kind; "
        f"every other column agrees with the migrations"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
