#!/usr/bin/env bash
# Rebuild a scratch database from migrations.
#
# Why this exists: stock_movements is append-only and the guard correctly refuses
# DELETE, so a database that has had a real import run against it cannot be
# cleaned - it can only be replaced. Without a routine way to do that, nobody
# dares point a real file at a test database, which is how a QA database ends up
# holding 11,187 imported items that no test expects.
#
# Usage: scripts/reset-test-db.sh <database-name> [postgres-host] [port]
# Requires: psql/createdb on PATH (postgres 17 here) and PYTHON naming an
# interpreter that has the API's dependencies (the venv with asyncpg, not the
# system python).
#
# PYTHONPATH IS SET HERE, NOT BY THE CALLER. Without it a venv that also has
# pharmaos_api installed resolves the module from wherever that copy lives, and
# this script migrates the database from ANOTHER CHECKOUT - which is how a
# "fresh" database came out 111 migrations deep out of 119, missing the columns
# the tree writes to, and reported success. The migrations directory is printed
# and the count is checked against the files on disk, so a partial run fails
# instead of looking like a clean one.
set -euo pipefail

DB="${1:?usage: reset-test-db.sh <database-name> [host] [port]}"
HOST="${2:-127.0.0.1}"
PORT="${3:-55444}"
DSN="postgresql://postgres:pass@${HOST}:${PORT}/${DB}"

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
export PYTHONPATH="$REPO_ROOT/apps/api/src${PYTHONPATH:+:$PYTHONPATH}"

case "$DB" in
  *prod*|pharmaos|postgres|template0|template1)
    echo "refusing: '$DB' is not a scratch database name" >&2
    exit 2
    ;;
esac

echo "dropping and recreating $DB on ${HOST}:${PORT}"
psql "$DSN" -qc "SELECT 1" >/dev/null 2>&1 || true
psql "postgresql://postgres:pass@${HOST}:${PORT}/postgres" -qc "DROP DATABASE IF EXISTS \"$DB\";"
# The locale provider is part of the product, not a detail of the scratch
# database. The installer initdb's the cluster with ICU ar-EG and no --locale
# (backup_service._init_staging, reached by `pharmaos-api device-init`), so its
# application database has datlocprovider 'i' and datlocale 'ar-EG'.
#
# What that buys, measured rather than assumed: ICU gives a deterministic Arabic
# collation from the shipped ICU library rather than from the operating system, so
# ORDER BY on Arabic text behaves the same on every machine.
#
# What it does NOT buy, and used to be claimed here: Arabic trigram matching. pg_trgm
# takes its notion of a word character from the database ctype, and ICU ar-EG with
# datctype 'C' returns an empty trigram set for Arabic exactly like the builtin
# provider does - measured on PG17 in this cluster: show_trgm('بانادول') is 0 under
# builtin/C and under icu ar-EG/C, and 8 only under a UTF-8-aware libc ctype, which
# Windows does not have. Search therefore does not depend on this setting: it matches
# on pharmaos_search_key(), an ASCII key that gives the same trigrams under every
# provider and ctype (14 trigrams, 0.800 similarity for بانادول against بنادول under
# all three). The scratch database still models the installer's provider, because
# that is what the pharmacy runs.
psql "postgresql://postgres:pass@${HOST}:${PORT}/postgres" -qc \
  "CREATE DATABASE \"$DB\" TEMPLATE template0 ENCODING 'UTF8' \
   LOCALE_PROVIDER icu ICU_LOCALE 'ar-EG' LOCALE 'C.UTF-8';"

# The scratch database has to be a model of the one the installer builds, or a
# green run says nothing about a pharmacy. The installer initdb's the cluster with
# ICU ar-EG (backup_service._init_staging) and UTF8. Those axes are checked here by
# reading them back, and the ones a database inside a shared cluster cannot carry are
# named rather than silently assumed.
echo "contract:"
CONTRACT="$(psql "postgresql://postgres:pass@${HOST}:${PORT}/$DB" -tA -F'|' -c \
  "SELECT pg_encoding_to_char(encoding), datcollate, datctype, datlocprovider,
          coalesce(datlocale, '-'),
          current_setting('TimeZone')
     FROM pg_database WHERE datname = current_database()")"
IFS='|' read -r ENCODING COLLATE CTYPE PROVIDER LOCALE TZ <<< "$CONTRACT"
FAIL=0
check() { # name expected actual
  if [ "$2" = "$3" ]; then
    printf '  %-12s %s\n' "$1" "$3"
  else
    printf '  %-12s %s  (installer uses %s)\n' "$1" "$3" "$2"
    FAIL=1
  fi
}
check encoding UTF8 "$ENCODING"
check collate  C.UTF-8 "$COLLATE"
check ctype    C.UTF-8 "$CTYPE"
check provider i "$PROVIDER"
check locale   ar-EG "$LOCALE"
# Cluster-level settings the installer pins that a database in a shared scratch
# cluster cannot model. Printed so a green run states what it did not cover.
printf '  %-12s %s  (cluster-level, not modelled by a scratch database)\n' \
  "timezone" "$TZ"
if [ "$FAIL" != 0 ]; then
  echo "refusing: $DB does not match the installed contract above" >&2
  exit 3
fi

echo "applying migrations"
"${PYTHON:-python3}" - "$DSN" "$REPO_ROOT" <<'PYMIGRATE'
import sys
from pathlib import Path

import pharmaos_api
from pharmaos_api.migrations_runner import default_migrations_dir, run_migrations

repo_root = Path(sys.argv[2]).resolve()
module = Path(pharmaos_api.__file__).resolve()
if repo_root not in module.parents:
    sys.exit(
        f"refusing: pharmaos_api resolved to {module}, which is outside {repo_root}. "
        "The database would be migrated from a different checkout."
    )

migrations_dir = default_migrations_dir().resolve()
expected_dir = (repo_root / "supabase" / "migrations").resolve()
if migrations_dir != expected_dir:
    sys.exit(f"refusing: migrations dir is {migrations_dir}, not {expected_dir}")

on_disk = len(sorted(migrations_dir.glob("*.sql")))
print(f"migrations dir: {migrations_dir} ({on_disk} file(s))")

out = run_migrations(sys.argv[1])
applied = out.get("applied", [])
skipped = out.get("skipped", [])
print(f"applied {len(applied)} migration(s), {len(skipped)} already present")
accounted = len(applied) + len(skipped)
if accounted != on_disk:
    sys.exit(
        f"FAILED: {on_disk} migration file(s) on disk but the runner accounted for "
        f"{accounted} - this database does not match this tree"
    )
PYMIGRATE
echo "ready: $DSN"
