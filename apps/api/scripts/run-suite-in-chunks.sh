#!/usr/bin/env bash
# Run the API suite in chunks against a given database, one log per chunk.
#
# Why: the whole suite does not finish inside one command here - 207 files take
# roughly twenty minutes of test time - and a run that is killed halfway reports
# nothing. pytest-xdist is not the answer: four workers sharing one database
# produce fixture errors from concurrent truncation, and those errors say nothing
# about the product.
#
# Usage:
#   scripts/run-suite-in-chunks.sh <database-url> [files-per-chunk] [first-chunk]
#
# Logs land in /tmp/suite-chunks/<db>/chunk-NN.log, so a later invocation can
# start at a later chunk and the earlier logs stay as evidence.
set -euo pipefail

DSN="${1:?usage: run-suite-in-chunks.sh <database-url> [files-per-chunk] [first-chunk]}"
SIZE="${2:-12}"
FIRST="${3:-0}"
API_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DB_NAME="$(basename "${DSN%%\?*}")"
OUT="/tmp/suite-chunks/$DB_NAME"
mkdir -p "$OUT"

mapfile -t FILES < <(ls "$API_DIR"/tests/test_*.py | sort)
TOTAL="${#FILES[@]}"
CHUNKS=$(( (TOTAL + SIZE - 1) / SIZE ))
# A result must not depend on what an interrupted run left behind. The restore
# tests start their own cluster on a fixed port, and a postmaster leaked by an
# earlier killed run makes every later run fail with "could not bind ... Address
# already in use" - which reads as a product failure and is not one.
for port in 55432 55433; do
  holders="$(ss -ltnp 2>/dev/null | awk -v p=":$port" '$4 ~ p {print}' || true)"
  if [ -n "$holders" ]; then
    echo "freeing test port $port: killing a postmaster left by an earlier run"
    pkill -TERM -f "postgres -D .*test_restore" || true
    sleep 2
  fi
done

# The dump-and-restore tests take as long as the data they carry. A database
# holding a real imported catalogue makes them minutes rather than seconds, and
# a timeout then reads as "these tests are slow" when the truth is "this database
# is full". Say which, before the run, so the next person does not raise a limit
# that was never the problem.
if command -v psql >/dev/null 2>&1; then
  DB_BYTES="$(psql "${DSN%%\?*}" -Atc "select pg_database_size(current_database())" 2>/dev/null || echo "")"
  if [ -n "$DB_BYTES" ] && [ "$DB_BYTES" -gt 200000000 ] 2>/dev/null; then
    echo "note: $DB_NAME is $((DB_BYTES / 1000000)) MB - the backup/restore tests will be slow because of the data, not because of the code"
  fi
fi

echo "database: $DB_NAME   files: $TOTAL   chunks: $CHUNKS   size: $SIZE"

for ((i = FIRST; i < CHUNKS; i++)); do
  start=$(( i * SIZE ))
  batch=("${FILES[@]:start:SIZE}")
  log="$OUT/chunk-$(printf '%02d' "$i").log"
  echo "chunk $i/$((CHUNKS - 1)): ${#batch[@]} file(s) -> $log"
  (
    cd "$API_DIR"
    TEST_DATABASE_URL="$DSN" timeout 600 python -m pytest "${batch[@]}" \
      -q --tb=no -rf -p no:cacheprovider >"$log" 2>&1 || true
  )
  tail -1 "$log"
done

echo "--- failures across chunks in $OUT"
grep -h '^FAILED' "$OUT"/chunk-*.log 2>/dev/null | sed 's/ - .*//' | sort -u || true
