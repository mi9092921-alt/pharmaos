#!/usr/bin/env bash
# The API gate: a cluster of its own, migrated from this tree, the suite chunked,
# then torn down. Red if any chunk is red, and the message names the chunk and its
# first failing test rather than a count.
#
# Why it exists: on 2026-12-16 a merge landed 114 commits of backend work with the
# eleven web gates green and no API test ever run. The first execution found two
# defects that no web gate could see - a pg_restore that could not run because a
# function body called arabic_search_fold unqualified under a pinned search_path,
# and a POS search endpoint that raised NameError on every row it returned.
#
# Two ways to run it, because a gate nobody runs between commits is a ritual:
#   bash scripts/gate-api.sh                 the whole suite, ~30 minutes
#   API_GATE_FAST=1 bash scripts/gate-api.sh  only the chunks that cover the source
#                                             files this branch has changed against
#                                             the merge base with main - the "did I
#                                             break what I touched" run, ~2-5 minutes
# The fast run prints which files it selected, so a green fast run cannot be mistaken
# for a green full run.
#
# A GATE TAKES A LOCK, AND A GATE OWNS THE PORT. Two passes must never collide. The lock is the
# gate's own and comes first: an exclusive flock on a fixed path, refused with the holder's pid and
# start time rather than waited on. When two passes genuinely must run at once, the second gets its
# own port and its own database name from API_GATE_PORT - which the QA guard already honours - and the
# lock becomes per-port instead of global. Until that exists, one gate at a time is the rule.
#
# THE CERTIFICATE LANDS IN ITS OWN COMMIT, AND THAT IS THE RULE, NOT A HABIT. A full green run writes
# gate-api-last-green.txt naming the commit it ran on, so the commit that CARRIES that file has a diff
# confined to the record - and tests/test_gate_last_green.py SKIPS on it rather than passing, because a
# pass with no measurement behind it would be counted as green. The consequence, which is what makes it
# a rule: the commit after the certificate must pass that test, so a certificate is only ever one commit
# old. The opposite arrangement - requiring a certificate for a commit before the run that writes it -
# is a rule no tree can satisfy on its first pass, and it is why the skip exists instead.
#
# THE CERTIFIED TREE IS THE TREE THE RECORD NAMES. gate-api-last-green.txt names one commit, and that
# commit is what the certificate is about - not "the branch", not "roughly here". A commit that comes
# after a certified tree is covered by that certificate only if its diff is confined to
# apps/api/scripts/gate-api-last-green.txt, which is the record commit and nothing else. A commit that
# touches anything else after a certified tree is uncertified, whatever the record says. This cannot
# be closed by passing the record commit too: a commit cannot contain a record of its own sha, so each
# pass would certify the record the previous pass wrote and the gap would simply move one commit
# along. The rule makes that one-commit gap harmless instead of chasing it. Checkable, not remembered:
#   git diff --name-only <sha the record names>..<sha you are about to trust>
# must print that one path, or nothing.
#
# A GATE OWNS THE PORT. Before starting one, check that no other gate is alive: pgrep on the wrapper
# is not enough, because a killed wrapper leaves `bash apps/api/scripts/gate-api.sh` running, and a
# gate that finds 55444 already listening treats that cluster as one it may create its own database
# in. On 17 December 2026 a second gate started during a running pass dropped the database the pass
# was using, and 55 chunks went red with "database ... does not exist" - a verdict from a run that
# lost its database, which is not a verdict. Look for the process and for a listener that is not
# yours before starting; if there is one, wait.
#
# NEVER CLEAN /tmp WHILE A PASS IS RUNNING. pytest creates its own base directory there
# (/tmp/pytest-of-<user>/pytest-<n>) for the chunk in flight, and the keystore writes dev keys under
# it. On 17 December 2026 a cleanup between polls deleted that directory mid-chunk and eleven tests
# across two files failed with FileNotFoundError in a pass that was otherwise green - a red caused by
# housekeeping, indistinguishable in the log from a red caused by the code. Clean between passes,
# never during one.
#
# CHUNKS SHARE ONE DATABASE, SO A TEST THAT COUNTS DATA IS ORDER-DEPENDENT. The whole suite runs
# against one database in one process per chunk, and a chunk that leaves rows behind is a
# precondition for the chunk after it - sometimes a help, sometimes a red. On 17 December 2026
# tests/test_route_query_budget.py failed with "GET /api/v1/pos/search: 8 -> 9 queries (67 -> 10450
# bytes)" on the gate's database and passed on a fresh one at the same commit, with the route and
# its response model byte-identical to the last green tree: pos/search returns one row per catalog
# match, the baseline's 67 bytes was an empty catalog, and by chunk 118 a hundred chunks had left
# rows in the table. The red was real and it was about the database, not the code.
# Two rules follow. A test whose answer depends on how much data is present seeds that data itself
# and asserts its own starting counts at the top, so a wrong precondition reads as "database is not
# in the state this chunk expects" instead of as a wrong number. And a baseline recorded against
# whatever the database happened to hold is a fact about the fixture, not about the route: record it
# against the seed, or it measures nothing.
#
# It builds its own cluster rather than borrowing one, so it cannot pass by
# accident against a database somebody migrated by hand. ICU ar-EG is the
# installer's contract; the ctype is C.UTF-8, which is what the product's scratch
# database uses and the only ctype that gives Arabic trigrams on Linux.
set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
PY="${PYTHON:-python3}"
PGBIN="${PGBIN:-/tmp/pgb17/bin}"

# THE GATE CHECKS ITS INSTRUMENTS BEFORE IT USES THEM, and refuses in words that name the thing
# that is wrong. It did not, and both failures read as defects in the product:
#   - PY came from `python3` on PATH. On this host that is 3.10, which cannot parse PEP 695
#     generics, so the gate's first FAIL was a SyntaxError inside src/pharmaos_api/utils_async.py
#     and the duplicate-definitions check said "cannot tell - 1 file(s) did not parse".
#   - PGBIN defaulted to /tmp/pgb17/bin, which does not exist on this host; the run died at initdb
#     with "No such file or directory" and no statement of what the gate needed.
# An instrument fault is the gate's own sentence to write, not the code's.
if ! "$PY" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null; then
  echo "FAIL  api gate: the interpreter must be Python 3.12 or newer, because the tree uses PEP 695 syntax (src/pharmaos_api/utils_async.py). PY is $PY, which reports $("$PY" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || echo 'nothing - it cannot run'). Set PYTHON to a 3.12+ interpreter."
  exit 1
fi
if [ ! -x "$PGBIN/initdb" ]; then
  echo "FAIL  api gate: PGBIN is $PGBIN and there is no executable initdb there. The gate starts a PostgreSQL 17 cluster and needs that version's binaries; set PGBIN to a PostgreSQL 17 bin directory (on this host: /tmp/pg17root/usr/lib/postgresql/17/bin)."
  exit 1
fi
# The gate runs a PostgreSQL 17 cluster, so it must run with that cluster's client tools. It did
# not, and the backup drill failed inside the gate for a reason that had nothing to do with the
# code: /usr/bin/pg_dump is 14.25 here, pg_dump refuses a newer server, and the chunk went red
# for three runs. A gate that runs a 17 server with a 14 client measures an environment no product
# ships, so PATH is set from the cluster the gate itself starts.
export PATH="$PGBIN:$PATH"
PORT="${API_GATE_PORT:-55444}"
WORK="$(mktemp -d /tmp/api-gate-XXXXXX)"
# A run writes down who it is before it touches anything, so the next run can tell a
# cluster whose owner is still alive from one a killed run left behind. Without this the
# orphan sweep stopped a LIVE run's database: a second run in the same tree read the
# first one's state file, called it orphaned, shut its cluster down, and every chunk
# after that went red on ConnectionRefusedError to the port - an environment fault the
# gate had caused itself and would have reported as the code's.
printf 'pid=%s\nport=%s\n' "$$" "$PORT" > "$WORK/run.txt"
DATA="$WORK/data"
LOG="$WORK/pg.log"
SOCK="$WORK/sock"
# The bundled postgres ships its own libpq; psql and the Python driver both need it.
export LD_LIBRARY_PATH="$PGBIN/../lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
# THE REAL BRANCH RULE IS THE DEFAULT HERE, AND THAT IS THE WHOLE POINT.
# tests/conftest.py installs QA-only triggers that grant every new user (and every new customer)
# membership of every live branch, so the legacy suite keeps testing what it tested before F-001.
# Measured on 22 Dec: nothing anywhere set the switch that turns them off, so all 2496 test
# functions ran in a world where every user held every branch - branch isolation was measured only
# where a test opted in. A gate that measures the permissive world is not measuring isolation.
# Strict is now the default; the permissive world is an explicit opt-out a reviewer can see:
#   PHARMAOS_QA_STRICT_BRANCHES=0 bash scripts/gate-api.sh
export PHARMAOS_QA_STRICT_BRANCHES="${PHARMAOS_QA_STRICT_BRANCHES:-1}"
CHUNK_TIMEOUT="${API_GATE_CHUNK_TIMEOUT:-180}"
# HOW MANY CHUNKS RUN AT ONCE, and the default is one. A sweep of 215 chunks takes about 40 minutes
# in sequence and the four workers below are the only thing that would change that; the isolation
# question - 215 chunks against ONE database concurrently is not the same test as 215 in sequence -
# is why this is a number a caller passes rather than a new default. Nothing about what a chunk
# measures depends on it: each chunk still gets its own pytest process, its own cap, its own state
# row. A batched run (--until-minutes) is always serial: a batch has to stop at a chunk boundary, and
# with four in flight there is no single boundary to stop at.
WORKERS="${API_GATE_WORKERS:-1}"
case "$WORKERS" in ''|*[!0-9]*) WORKERS=1 ;; esac
[ "$WORKERS" -lt 1 ] && WORKERS=1
# A SLOW FILE GETS ITS OWN CHUNK AND ITS OWN BUDGET, NOT AN EXCLUSION. tests/test_catalog_io.py
# costs 100.4s on a database rebuilt from zero and passes 45 of 45 there; it was taken out of a
# 185-chunk sweep on a zero-byte log, and the zero bytes turned out to be measure-suite.py throwing
# every chunk's output away. An exclusion taken on a symptom is not a measurement, and a chunk that
# runs slowly and reports "45 passed" is worth more than a chunk nobody ran. So: its own chunk, first
# in the plan, so its cost does not depend on how many rows the chunks before it left behind; a cap
# above its measured cost with headroom; and its measured duration printed in the summary and written
# into the record beside the number.
SLOW_CHUNK_FILES="${API_GATE_SLOW_FILES:-tests/test_catalog_io.py}"
SLOW_CHUNK_CAP="${API_GATE_SLOW_CHUNK_CAP:-110}"
FAILED_CHUNKS=0
FIRST_FAILURE=""
# A run that can only finish when the environment is generous is a gate that runs twice a month.
# So the gate is resumable: each chunk's outcome is written to a state file as it lands, a re-run
# skips the chunks that are already green, and the aggregate says COMPLETE only when every chunk
# has a result. A chunk timeout stays a failure - it caught real contention - but it is marked
# retryable and retried once inside the same run, and every attempt is counted so a run that
# needed three tries is visible as such rather than reading as clean.
RESUME_FILE_BASE="${API_GATE_RESUME_FILE:-/tmp/api-gate-resume.json}"
# A partial selection is never allowed to look like a full proof: it writes its own state file, so
# it cannot mark a full run's chunks green, and it never records the last-green commit or prints
# COMPLETE. The first version of this did exactly that - one chunk ran, said COMPLETE, and
# recorded the commit as a full green run - which is the false green this gate exists to prevent.
PARTIAL=0
[ "${API_GATE_FAST:-0}" = 1 ] && PARTIAL=1

# BATCH MODE: measure for N minutes, stop cleanly at a chunk boundary, keep the state file, exit 0.
# A run is bounded and the gate is not, so a gate that can only finish inside one run can never
# finish at all - it spends each run re-establishing the environment and reaches a third of the
# way. A batch is not a proof: it never writes the record, and it says how many chunks are left.
# Both spellings, because a caller that forgets one will use the other.
UNTIL_MINUTES="${API_GATE_UNTIL_MINUTES:-0}"
_prev_arg=""
for _arg in "$@"; do
  case "$_arg" in
    --until-minutes=*) UNTIL_MINUTES="${_arg#*=}" ;;
  esac
  [ "$_prev_arg" = "--until-minutes" ] && UNTIL_MINUTES="$_arg"
  _prev_arg="$_arg"
done
BATCHED=0
case "$UNTIL_MINUTES" in
  ''|*[!0-9]*) UNTIL_MINUTES=0 ;;
esac
[ "$UNTIL_MINUTES" -gt 0 ] && BATCHED=1
BATCH_START=$SECONDS
[ -n "${API_GATE_ONLY_CHUNKS:-}" ] && PARTIAL=1
if [ "$PARTIAL" = 1 ]; then RESUME_FILE="${RESUME_FILE_BASE%.json}.partial.json"; else RESUME_FILE="$RESUME_FILE_BASE"; fi

STATE_FILE=/tmp/api-gate-last-run
# A run is alive only if its pid exists AND that pid is still this script. A pid that has been
# recycled by something else must not keep a dead run's cluster on the port for ever, and a live
# run must never be stopped by the next one.
run_is_alive() {
  local pid="${1:-}"
  [ -n "$pid" ] || return 1
  kill -0 "$pid" 2>/dev/null || return 1
  tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null | grep -q 'gate-api\.sh'
}
# NEVER TERMINATE BY PATTERN. `pkill -f gate-api.sh` matches this run's own subshell children -
# bash forks one for every command substitution and `( ... )` block and the child keeps the
# parent's argv, so it shows up in ps as a second run. Terminating one records a chunk as killed
# (exit 143), which is not a test failure and was read as one on 17 Dec. Terminate only the pid
# in $LOCK_DIR/owner, and only after checking that pid's PPID is not the run itself.
LOCK_DIR=/tmp/api-gate-lock
# The lock is claimed by mkdir, which is atomic and fails when the directory already exists, so a
# launch cannot slip through the window between "no lock" and "lock written". That window was real:
# the file-based check could only see a run.txt that already existed, and a launch beginning in the
# microseconds before the first run wrote one found nothing to refuse it and stopped that run's
# cluster. mkdir either creates the directory or tells us someone else has it, with no in-between.
claim_lock() {
  if mkdir "$LOCK_DIR" 2>/dev/null; then
    printf 'pid=%s\nport=%s\n' "$$" "$PORT" > "$LOCK_DIR/owner"
    return 0
  fi
  local held held_data
  held=$(sed -n 's/^pid=//p' "$LOCK_DIR/owner" 2>/dev/null)
  if run_is_alive "$held"; then
    held_data=$(sed -n 's/^data=//p' "$STATE_FILE" 2>/dev/null)
    echo "api gate: REFUSING TO START - another run is in progress (pid $held), cluster ${held_data:-$LOCK_DIR}, port $PORT."
    echo "api gate: one gate at a time is the rule. Two runs in one tree stop each other's database, and every chunk after that goes red for a reason that is not the code."
    echo "api gate: nothing was touched. Wait for pid $held to finish, or stop it yourself if it is wedged (kill $held) and run the gate again."
    exit 3
  fi
  echo "api gate: taking over the lock left by pid ${held:-unknown}, which is gone"
  rm -rf "$LOCK_DIR"
  if ! mkdir "$LOCK_DIR" 2>/dev/null; then
    echo "api gate: REFUSING TO START - lost the race for $LOCK_DIR to another run. Nothing was touched."
    exit 3
  fi
  printf 'pid=%s\nport=%s\n' "$$" "$PORT" > "$LOCK_DIR/owner"
}

cleanup() {
  [ -n "${GATEDB:-}" ] && "$PGBIN/dropdb" -h 127.0.0.1 -p "$PORT" -U postgres --if-exists "$GATEDB" >/dev/null 2>&1
  [ "${STARTED_CLUSTER:-0}" = 1 ] && "$PGBIN/pg_ctl" -D "$DATA" -m immediate stop >/dev/null 2>&1
  rm -rf "$WORK"
  # Only the run that wrote the state file may remove it: a refused run used to delete the
  # live run's record on its way out, which left that run's cluster with no owner on file.
  [ "$(sed -n 's/^pid=//p' "$STATE_FILE" 2>/dev/null)" = "$$" ] && rm -f "$STATE_FILE"
  [ "$(sed -n 's/^pid=//p' "$LOCK_DIR/owner" 2>/dev/null)" = "$$" ] && rm -rf "$LOCK_DIR"
  return 0
}
# Before the orphan sweep, because a live run must be refused before anything is stopped.
claim_lock

# A killed gate cannot run its trap, and a cluster left behind holds a port that the
# next run's staging restores then trip over - which is how this gate first cried
# wolf: a chunk reported a backup failure that would not reproduce. So every run
# records the directory it created, and the next run stops and removes any orphan
# before it does anything else.
if [ -f "$STATE_FILE" ]; then
  ORPHAN_DATA=$(sed -n 's/^data=//p' "$STATE_FILE")
  ORPHAN_DB=$(sed -n 's/^db=//p' "$STATE_FILE")
  ORPHAN_PID=$(sed -n 's/^pid=//p' "$STATE_FILE")
  if run_is_alive "$ORPHAN_PID"; then
    echo "api gate: REFUSING TO START - another run is in progress (pid $ORPHAN_PID), cluster $ORPHAN_DATA on port $PORT, database ${ORPHAN_DB:-none recorded}."
    echo "api gate: one gate at a time is the rule. Two runs in one tree stop each other's database, and every chunk after that goes red for a reason that is not the code."
    echo "api gate: nothing was touched. Wait for pid $ORPHAN_PID to finish, or stop it yourself if it is wedged (kill $ORPHAN_PID) and run the gate again."
    exit 3
  fi
  if [ -n "$ORPHAN_DATA" ] && [ -d "$ORPHAN_DATA" ]; then
    echo "api gate: cleaning an orphaned cluster from a killed run (pid ${ORPHAN_PID:-unknown} is gone; cluster $ORPHAN_DATA)"
    "$PGBIN/pg_ctl" -D "$ORPHAN_DATA" -m immediate stop >/dev/null 2>&1
    rm -rf "$(dirname "$ORPHAN_DATA")"
  fi
  [ -n "$ORPHAN_DB" ] && "$PGBIN/dropdb" -h 127.0.0.1 -p "$PORT" -U postgres --if-exists "$ORPHAN_DB" >/dev/null 2>&1
  rm -f "$STATE_FILE"
fi
# The handler exits: a trap that only cleans up and returns lets the run continue from where the
# signal interrupted it, which is how a "cleaned up" run kept going and wrote a state file for a
# cluster it had already stopped.
# A kill by SIGKILL cannot run a trap at all, so the next run sweeps for the gate's own clusters
# by their directory pattern rather than trusting a state file that a kill may never have written.
# The state-file branch above handles the ordinary case; this handles the one that left a postgres
# holding the port and blocked the next run.
for ORPHAN in /tmp/api-gate-*/data; do
  [ -d "$ORPHAN" ] || continue
  [ "$ORPHAN" = "$DATA" ] && continue
  ORPHAN_PORT=$(sed -n 's/^port=//p' "$ORPHAN/../run.txt" 2>/dev/null)
  ORPHAN_PID=$(sed -n 's/^pid=//p' "$ORPHAN/../run.txt" 2>/dev/null)
  if run_is_alive "$ORPHAN_PID"; then
    echo "api gate: leaving the cluster at $ORPHAN alone - the run that owns it (pid $ORPHAN_PID, port ${ORPHAN_PORT:-unknown}) is still alive"
    continue
  fi
  if [ -f "$ORPHAN/postmaster.pid" ]; then
    echo "api gate: stopping an orphaned cluster left by a killed run ($ORPHAN; owner pid ${ORPHAN_PID:-unknown} is gone)"
    "$PGBIN/pg_ctl" -D "$ORPHAN" -m immediate stop >/dev/null 2>&1
  fi
  # dirname, not "$ORPHAN/..": coreutils refuses to remove a path ending in '..', so the
  # sweep printed a warning and left one stale directory behind on every run.
  rm -rf "$(dirname "$ORPHAN")"
done
trap cleanup EXIT
trap 'cleanup; exit 130' INT TERM HUP

echo "api gate: cluster in $DATA on port $PORT (postgres from $PGBIN, interpreter $("$PY" -c 'import sys; print("%d.%d" % sys.version_info[:2])'))"

# THE CERTIFICATE IS NAMED OR ABSENT, NEVER IMPLIED. scripts/gate-api-last-green.txt names the tree
# the last FULL green run was measured on, and the header above says a commit after it is uncertified.
# On this branch the file has never been written, so no tip is certified - the gate says that at the
# start of the run instead of leaving the absence to be assumed from a green chunk count.
if [ -f "$REPO/apps/api/scripts/gate-api-last-green.txt" ]; then
  echo "api gate: certificate on file for $(head -1 "$REPO/apps/api/scripts/gate-api-last-green.txt") (first line is the commit)"
else
  echo "api gate: NO CERTIFICATE - apps/api/scripts/gate-api-last-green.txt does not exist, so no commit on this branch has a full green run recorded; this run writes one only if every chunk is green"
fi

# The harness contract is the one gate here that needs no database, so it runs first: it
# costs a second and it fails for a reason that has nothing to do with the cluster. The
# web render harness stubs the API routes, and it is held to the response shapes the API
# declares through apps/web/harness/api-contract.json. A stale file there means the web
# fixture guard is comparing against a shape the API no longer has, which is the same
# class of false green as the icon gate that reported zero because nothing rendered.
# DUPLICATE DEFINITIONS, AND THEY BLOCK. pytest cannot see one: a function defined twice at module
# level leaves the earlier definition dead, the later one winning at every call site, and the suite
# green. In an API that is a bug class rather than a style one - a route handler, a serializer or a
# permission check can be replaced by a later copy and the only evidence is a diff nobody reads.
#
# NOT ruff's F811, which is what this step was first written to use: F811 fires on an import shadowed
# by a later binding - in this tree every one of those hits is a fixture imported so pytest can
# resolve it and then named again as a test parameter, and none is a bug (do not put a count here:
# the fixture-sharing pattern spread to more files after a count was written into this comment, and
# a number that goes stale teaches the next reader something false) - and it does NOT fire on two
# functions
# of one name. Measured, not read: a module with `def f()` twice passes `ruff check --select F811`
# clean, while this check reports both line numbers. The rest of ruff's output is style and is waived
# in the record - E501, I001, UP037, S108, F401, ASYNC221, S101 - with a reason each.
# The check lives in apps/api/scripts and its roots are relative to apps/api, so it runs from there.
# The first wiring of this step did not, and the gate went red with "can't open file
# '/tmp/ui/scripts/check_duplicate_definitions.py'" - a red that looked like the guard working while
# the guard had never run at all. So the last line of its output is checked too: a check that cannot
# report is a check that did not run, and that is its own failure with its own message.
# THE THREE ANSWERS ARE NOT TWO. The check exits 0 for a clean tree, 1 for a duplicate it found, and
# 2 when it could not read a file and therefore could not judge the tree at all. The first wiring read
# any non-zero status as "duplicate definitions", which turned an unparseable file into a red that
# named a duplicate that did not exist - the confident wrong answer instead of "I could not tell",
# which is the defect this whole gate exists against, committed by the gate itself. So the status is
# read, and 2 says what it is.
LINT_DEFS_OK=1
DEFS_STATUS=0
( cd "$REPO/apps/api" && "$PY" scripts/check_duplicate_definitions.py src tests ../../tools/catalog-egypt ) > "$WORK/defs.log" 2>&1 || DEFS_STATUS=$?
if [ "$DEFS_STATUS" = 1 ]; then
  LINT_DEFS_OK=0
  LINT_DEFS_REASON="the tree has a duplicate definition"
  FAILED_CHUNKS=$((FAILED_CHUNKS + 1))
  FIRST_FAILURE="duplicate definitions: $(head -1 "$WORK/defs.log")"
  echo "FAIL  api gate: duplicate definitions -> $FIRST_FAILURE"
  sed -n '1,10p' "$WORK/defs.log"
elif [ "$DEFS_STATUS" = 2 ]; then
  LINT_DEFS_OK=0
  LINT_DEFS_REASON="the duplicate check could not parse $(grep -c 'cannot parse: ' "$WORK/defs.log") file(s), so it did not judge the tree"
  FAILED_CHUNKS=$((FAILED_CHUNKS + 1))
  FIRST_FAILURE="duplicate definitions: $(tail -1 "$WORK/defs.log")"
  echo "FAIL  api gate: duplicate check could not read the tree -> $FIRST_FAILURE"
  sed -n '1,10p' "$WORK/defs.log"
elif [ "$DEFS_STATUS" != 0 ]; then
  LINT_DEFS_OK=0
  LINT_DEFS_REASON="the duplicate check exited $DEFS_STATUS, which is neither a verdict nor a parse failure"
  FAILED_CHUNKS=$((FAILED_CHUNKS + 1))
  FIRST_FAILURE="duplicate definitions: the check exited $DEFS_STATUS"
  echo "FAIL  api gate: duplicate definitions -> $FIRST_FAILURE"
  sed -n '1,10p' "$WORK/defs.log"
elif ! grep -q '^duplicate definitions: ' "$WORK/defs.log"; then
  LINT_DEFS_OK=0
  LINT_DEFS_REASON="the duplicate check did not report"
  FAILED_CHUNKS=$((FAILED_CHUNKS + 1))
  FIRST_FAILURE="duplicate definitions: the check did not report, so it did not run"
  echo "FAIL  api gate: duplicate definitions -> $FIRST_FAILURE"
  sed -n '1,10p' "$WORK/defs.log"
else
  echo "PASS  api gate: duplicate definitions - $(tail -1 "$WORK/defs.log")"
fi
# STOP HERE IF IT FAILED. A duplicate definition is a defect in the tree, not in one chunk: every
# chunk's verdict after it is a verdict about code that is already wrong, and a run that spends
# twenty minutes proving 127 chunks before saying so is a run that wastes the one thing it has.
# The drawer rule has no enforcement of its own: since 17 Dec a sale needs an open cash
# session, and a test whose sale is refused usually still passes, so a file can ring a sale
# for a night and never reach it. test_wave1_crash_safety.py did exactly that - its crash
# test asserted a 409 at the sale and the CancelledError that followed looked like the crash
# simulation. This check is static and cheap; it resolves symbols, not mentions, because the
# first version cleared the very file it was built for.
# docs/money-rounding.md forbids the interpreter default by name, and until this check existed nothing
# failed when a code path ignored it: the oversold variance reader rounded its row half EVEN while the
# SQL it was compared against rounded half away from zero, so ten rows of 4.1650 printed 4.16 each under
# a 41.70 total. A rule enforced by nothing is how a defect reaches production with a document that says
# it cannot happen. Static, two seconds, and it caught seven sites the day it was written.
if ! "$PY" "$REPO/apps/api/scripts/check-money-rounding.py"; then
  echo "FAIL  api gate: a money quantize relies on the interpreter default; docs/money-rounding.md requires rounding=ROUND_HALF_UP"
  exit 1
fi

# ONE NUMBER, ONE MIGRATION. Two lanes collided on 20261223000300 and two more on 20261223000600 in
# one night, and both were found by a person reading two patch files side by side. A database at
# version N has to mean one thing; a check that reads the tree costs a tenth of a second.
if ! "$PY" "$REPO/apps/api/scripts/check-migration-ids.py"; then
  echo "FAIL  api gate: two migrations carry the same number, so a version no longer names one migration"
  exit 1
fi

if ! "$PY" "$REPO/apps/api/scripts/check-sale-session.py"; then
  echo "FAIL  api gate: a test file rings a sale without opening a drawer, so its sale is refused and it is not testing what it says"
  exit 1
fi

# The same shape one layer out: a seed helper that can be called without a branch does not fail in the
# seed, it fails later as E-AUTH-006 in whatever the test asserts, and the test measures the branch guard
# instead of its own subject. Two files lost fifteen tests to that in one night. The ratchet in
# scripts/test-seed-branch.ratchet.json names the twenty-five-odd that still can, and may only fall.
if ! "$PY" "$REPO/apps/api/scripts/check-test-seeds-grant-a-branch.py"; then
  echo "FAIL  api gate: a seed helper creates a user who belongs to no branch, so its tests measure E-AUTH-006 rather than what they are named for"
  exit 1
fi

# THE OTHER HALF OF "DID THIS TEST MEASURE WHAT IT SAYS": a seed that grants a branch is not enough if
# the request is answered by a different actor. The client fixture is ONE cookie jar, so a test that
# logs in twice and then sends the first actor's token is talking to itself - measured 30 Dec 2026 on
# chunk 24, where the manager's close was refused because the cashier had logged in after him, and on
# two more tests that were green while proving nothing. Defects fail; bare requests after a switch are
# counted and printed so the weak route stays visible.
if ! "$PY" "$REPO/apps/api/scripts/check-test-sessions.py"; then
  echo "FAIL  api gate: a test carries an actor's token after that actor's session was replaced, so the request is answered by the wrong person"
  exit 1
fi

# The harness-contract pre-check below reports and continues; this one does not, because this one
# can be decided in two seconds and cannot be made true by any chunk passing.
if [ "${LINT_DEFS_OK:-1}" != 1 ]; then
  echo "api gate: INCOMPLETE - ${LINT_DEFS_REASON:-the duplicate check did not pass}, so no chunk verdict would be trustworthy; nothing is recorded"
  exit 1
fi

HARNESS_CONTRACT_OK=1
if ! "$PY" "$REPO/apps/api/scripts/export-harness-contract.py" --check; then
  HARNESS_CONTRACT_OK=0
  FAILED_CHUNKS=$((FAILED_CHUNKS + 1))
  FIRST_FAILURE="harness contract: apps/web/harness/api-contract.json is stale"
  echo "FAIL  api gate: apps/web/harness/api-contract.json does not match the declared response shapes"
fi
# The suite refuses a TEST_DATABASE_URL on any port but the QA port - a guard against
# pointing a test run at something that is not a scratch database. That port defaults to
# 55444 and is PHARMAOS_QA_PORT when set, so a second lane can run the same suite on its
# own cluster. The gate honours it: it starts its own cluster there when the port is free,
# and when a cluster is already listening it creates its own database inside it instead
# of borrowing one.
STARTED_CLUSTER=0
if "$PGBIN/pg_isready" -h 127.0.0.1 -p "$PORT" >/dev/null 2>&1; then
  # A database inside somebody else's cluster is not a disposable database. The gate migrates
  # it and drops it, so if that cluster is an operator's real one a mistake in the teardown is
  # not a test failure, it is their data. So the port being open is not permission: the server
  # itself has to say its data_directory is the scratch cluster this gate is allowed to touch,
  # and the answer comes from the server rather than from a flag we passed to it.
  SCRATCH_DATA="${API_GATE_SCRATCH_DATA:-/tmp/pgdata_icu}"
  SRV_DATA=$(PGPASSWORD=pass "$PGBIN/psql" -h 127.0.0.1 -p "$PORT" -U postgres -d postgres -tAc \
    "select setting from pg_settings where name = 'data_directory'" 2>/dev/null)
  if [ -z "$SRV_DATA" ]; then
    echo "FAIL  api gate: port $PORT is answering but would not say where its data lives, so the gate cannot tell whether it may create and drop a database there. Nothing was touched."
    exit 1
  fi
  if [ "$(readlink -f "$SRV_DATA")" != "$(readlink -f "$SCRATCH_DATA")" ]; then
    echo "FAIL  api gate: port $PORT is held by a cluster whose data_directory is '$SRV_DATA', not the scratch cluster '$SCRATCH_DATA'. The gate will not create, migrate and drop a database inside a cluster it does not own, and it will not stop or clean up whatever is holding the port. Free the port yourself, or set API_GATE_SCRATCH_DATA to the scratch cluster you intend it to use."
    exit 1
  fi
  echo "api gate: port $PORT is the scratch cluster ($SRV_DATA, confirmed by the server); the gate will use a database of its own inside it"
  : > "$LOG"
else
"$PGBIN/initdb" -D "$DATA" -U postgres -A trust -E UTF8 \
  --locale-provider=icu --icu-locale=ar-EG >"$LOG" 2>&1 || {
    echo "FAIL  api gate: initdb with ICU ar-EG failed; its own words:"; tail -20 "$LOG"; exit 1; }
STARTED_CLUSTER=1
fi
mkdir -p "$SOCK"
if [ "$STARTED_CLUSTER" = 1 ]; then
"$PGBIN/pg_ctl" -D "$DATA" -o "-p $PORT -k $SOCK -c listen_addresses=127.0.0.1" -l "$LOG" start >/dev/null 2>&1 || {
    echo "FAIL  api gate: the cluster did not start; its own words:"; tail -20 "$LOG"; exit 1; }
fi
for _ in $(seq 1 40); do "$PGBIN/pg_isready" -h 127.0.0.1 -p "$PORT" >/dev/null 2>&1 && break; sleep 0.25; done

export PGPASSWORD=pass
GATEDB="pharmaos_qa_gate_$$"
printf 'data=%s\ndb=%s\npid=%s\n' "$DATA" "$GATEDB" "$$" > "$STATE_FILE"
"$PGBIN/createdb" -h 127.0.0.1 -p "$PORT" -U postgres -T template0 -E UTF8 \
  --locale-provider=icu --icu-locale=ar-EG --locale=C.UTF-8 "$GATEDB" >/dev/null 2>&1 || {
    echo "FAIL  api gate: could not create the gate database"; exit 1; }

export PYTHONPATH="$REPO/apps/api/src"
export TEST_DATABASE_URL="postgresql://postgres:pass@127.0.0.1:$PORT/$GATEDB"
cd "$REPO/apps/api" || exit 1

# THE SUITE MUST NOT DEPEND ON WHICH CHUNKS SHARE A DATABASE. Every chunk runs against one
# database, so a test that commits a row carrying a fixed identifier is a precondition for whatever
# runs next, and a batch boundary decides the verdict - the same tree green in one pass and red in
# another. Chunk 53 on 2026-12-23 was exactly that. This check is the rule, not a habit: it reads the
# column from the call, so a barcode in a parser test and a barcode on a batch are not a collision.
if ! "$PY" scripts/check-test-isolation.py --tests tests; then
  echo "api gate: REFUSED - two tests share an identifier one of them commits; a batch boundary would decide the verdict (scripts/check-test-isolation.py)"
  exit 1
fi

# The same migrate entry reset-test-db.sh uses, in its own file so a heredoc cannot
# swallow the error handling.
# THE LICENCE TEST'S DEVICE, AND WHY THE MIGRATIONS MUST BE THE ONES THAT MAKE IT. A fresh activation
# writes its clock chain with the `chain_writer` credential the migrations provision, and that
# credential lives in the device's dev store under the data directory the migrations ran with. This gate
# migrated with no data directory at all, so tests/test_license_activation_fresh.py refused with "no
# chain-writer credential under /tmp/qa-data-activation: the cluster on this port was not migrated with a
# data directory" (gate-image run 51735530775, chunk 97) - the one test that exercises a pharmacy's
# first activation could not run in the only place that runs the whole suite. The credential is created
# here, by the same migrate, and the test is told where to look.
export PHARMAOS_ACTIVATION_DATA_DIR="$WORK/activation-data"
mkdir -p "$PHARMAOS_ACTIVATION_DATA_DIR"
# THE CREDENTIAL HAS TO LAND WHERE THE TEST LOOKS, AND THAT MEANS A KEYRING THAT REFUSES. keystore.set_secret
# writes to the OS keyring when it can and falls back to the 0600 dev store only when it cannot; the
# image carries keyrings.alt precisely so the migrate has a working keyring, so the chain_writer
# credential went into that file store and never into the device the licence test inspects. Running
# THIS ONE COMMAND with a failing backend puts the credential in the dev store under the data directory
# the test is told about, which is the same path a headless pharmacy machine takes.
# AND IT HAS TO NAME ITS ENVIRONMENT, BECAUSE A REFUSING KEYRING IS FATAL IN PRODUCTION. keystore.get_secret
# fails closed when PHARMAOS_ENV says production: a failed read raises KeystoreUnavailableError instead of
# falling back to the dev store, so the same command that works here refused in the image with "keystore
# read failed for DB_APP_PASSWORD ... role provisioning failed, so this database is NOT a usable device"
# (gate-image run 51741506893). The image leaves PHARMAOS_ENV unset, which means production. The chunks
# never had that problem because tests/conftest.py sets PHARMAOS_ENV=test (line 148), so the migrate now
# sets it too rather than inheriting whatever the caller's shell happened to hold.
if ! PHARMAOS_ENV=test PHARMAOS_DATA_DIR="$PHARMAOS_ACTIVATION_DATA_DIR" \
  PYTHON_KEYRING_BACKEND=keyring.backends.fail.Keyring \
  "$PY" scripts/gate-api-migrate.py "$TEST_DATABASE_URL" "$REPO" >"$WORK/migrate.log" 2>&1; then
  echo "FAIL  api gate: migrations did not apply; their own words:"
  tail -20 "$WORK/migrate.log"
  # A RED RUN THAT DIES BEFORE THE FIRST CHUNK STILL HAS TO LEAVE ITS REASON BEHIND. On run 51741506893
  # the migrate refused and the run uploaded nothing: "No files were found with the provided path:
  # gate-failures/", because only chunk output was ever written there. The reason was on the console that
  # time by luck, and the next reader would have had a red run and no file. Same directory, same short sha
  # as the chunk logs, and the same rule about a write that fails: say so rather than report success.
  migrate_fail_dir="${API_GATE_FAILURE_DIR:-/tmp/api-gate-failures}/$(git -C "$REPO" rev-parse --short HEAD)"
  mkdir -p "$migrate_fail_dir" 2>/dev/null || true
  migrate_fail_log="$migrate_fail_dir/migrate.log"
  if cp "$WORK/migrate.log" "$migrate_fail_log" 2>/dev/null; then
    echo "api gate: the migrate's whole output is at $migrate_fail_log"
  else
    echo "api gate: COULD NOT WRITE $migrate_fail_log - the migrate's output is only in this log"
  fi
  exit 1
fi
applied=$("$PGBIN/psql" -h 127.0.0.1 -p "$PORT" -U postgres -d "$GATEDB" -tAc \
  "select count(*) from information_schema.tables where table_schema='public'")
echo "api gate: migrated, $applied tables in the gate database"

# The gate SETS the locale and encoding and now also reads them back. Asking the database
# what it is, rather than trusting the flags that were passed, is the difference between
# asserting the install and asserting the intention: a createdb that quietly fell back to
# libc would still migrate and still pass every test that does not need Arabic trigrams.
# This is the assertion the fresh-install manifest used to make once, made on every run.
locale_row=$("$PGBIN/psql" -h 127.0.0.1 -p "$PORT" -U postgres -d "$GATEDB" -tAc \
  "select pg_encoding_to_char(encoding) || '|' || datcollate || '|' || datlocprovider::text from pg_database where datname = current_database()")
case "$locale_row" in
  'UTF8|C.UTF-8|i') echo "api gate: database locale read back as $locale_row (UTF8, ctype C.UTF-8, ICU provider)" ;;
  *) echo "FAIL  api gate: the gate database reports '$locale_row', not 'UTF8|C.UTF-8|i' - the Arabic trigram and collation proof does not hold on it"; exit 1 ;;
esac

# The Arabic search install assertion, on this database. Two questions, because a fresh
# database has no catalog and the layers check needs one to look at:
#  1. Data-free, and this is the install question: does the key function exist here, and does
#     Arabic survive the ctype this database was created with? The string is built with chr()
#     so the test does not depend on how a shell or a heredoc handles Arabic. Measured on the
#     ICU + C.UTF-8 scratch database, pharmaos_search_key gives 14 trigrams for this name; a
#     libc database gives none, which is why the count is asserted rather than printed.
#  2. Data-dependent: check-arabic-search.sh --layers asks whether a known misspelling is found
#     in the medications table. It needs a seeded catalog, so on a fresh database it reports
#     0 rows for a reason that has nothing to do with the search. The gate runs it when the
#     table has rows and says plainly, in its own words, that it did not run when it does not.
#     A step that silently does not run is how this assertion went stale in the first place.
key_row=$("$PGBIN/psql" -h 127.0.0.1 -p "$PORT" -U postgres -d "$GATEDB" -tAc \
  "select length(pharmaos_search_key(chr(1576)||chr(1575)||chr(1606)||chr(1575)||chr(1583)||chr(1608)||chr(1604)))" 2>&1)
case "$key_row" in
  ''|*[!0-9]*) echo "FAIL  api gate: the Arabic key function did not answer on the gate database; psql said: $key_row"; exit 1 ;;
esac
if [ "$key_row" -lt 8 ]; then
  echo "FAIL  api gate: pharmaos_search_key gave $key_row trigrams for a 7-letter Arabic name on this database (expected 14 on ICU + C.UTF-8); the install would ship a search that cannot match"
  exit 1
fi
echo "api gate: arabic key function gives $key_row trigrams on the gate database (ICU + C.UTF-8)"

if [ ! -x "$REPO/apps/api/scripts/check-arabic-search.sh" ]; then
  echo "FAIL  api gate: apps/api/scripts/check-arabic-search.sh is missing or not executable"
  exit 1
fi
# The script seeds one fixture row inside a transaction and rolls it back when the table is
# empty, so this runs on a fresh database and leaves it a fresh database. It asserts the
# medication count is unchanged afterwards, which is what makes the rolled-back seed safe.
if ! PATH="$PGBIN:$PATH" "$REPO/apps/api/scripts/check-arabic-search.sh" "$TEST_DATABASE_URL" --layers >"$WORK/arabic.log" 2>&1; then
  echo "FAIL  api gate: the Arabic search layers check failed on the gate database; its own words:"
  tail -20 "$WORK/arabic.log"
  exit 1
fi
grep -E '^(medications|whole-key layer|word layer)' "$WORK/arabic.log" | sed 's/^/api gate: arabic /'
echo "api gate: arabic search layers pass on the gate database"

# EVERY XFAIL MARKER MUST BE EARNED, AND THIS STEP IS WHAT CHECKS IT.
# Two strict markers on this tree named two real product defects and stayed after both were fixed,
# because the tests were dying in a fixture helper and never reached a route. "xfailed" reads the
# same either way, so nothing in the suite could tell the difference. The check runs each marked
# test with --runxfail and requires it to fail INSIDE its own body, and this step runs the checker's
# own self-test first: a checker that has never been seen to fail is not a checker.
# BUDGET: ${XFAIL_BUDGET}s - one pytest run per marked test, plus one collection of the whole suite.
# Generous for the usual case (no markers at all) and stated rather than assumed.
XFAIL_BUDGET="${API_GATE_XFAIL_BUDGET:-300}"
echo "api gate: xfail markers must be earned (budget ${XFAIL_BUDGET}s)"
if ! timeout "$XFAIL_BUDGET" "$PY" scripts/check-xfail-reaches-assertion.py --self-test >"$WORK/xfail-selftest.log" 2>&1; then
  echo "FAIL  api gate: the xfail checker's own self-test failed, so its verdict on a marker means nothing; its own words:"
  tail -20 "$WORK/xfail-selftest.log"
  exit 1
fi
tail -1 "$WORK/xfail-selftest.log" | sed 's/^/api gate: /'
if ! timeout "$XFAIL_BUDGET" "$PY" scripts/check-xfail-reaches-assertion.py >"$WORK/xfail.log" 2>&1; then
  echo "FAIL  api gate: an xfail marker is not earned - the test never reached its own assertion; its own words:"
  tail -30 "$WORK/xfail.log"
  exit 1
fi
tail -2 "$WORK/xfail.log" | sed 's/^/api gate: /'

# Chunks are files grouped to about 20 tests: small enough that a slow file shows up
# as its own chunk rather than hiding in a 40-minute run.
# COLLECTION IS A GATE STEP, NOT A CONVENIENCE. pytest exits 2 when one module cannot be
# imported, and it still prints the id lines for every file that DID collect - so a plan
# built from that output looks complete while a file has silently dropped out of it. On
# 17 Dec the e-receipt suite sat outside the plan for three hours exactly that way: a bare
# `from receipt_png import ...` in tests/test_ereceipt_m10.py could not resolve from
# apps/api, pytest exited 2, the filter below took the 250 files that collected, and the
# gate printed a number that looked whole. So: the exit status is checked, the plan's file
# count is compared with the number of test files in the tree, and any file in the tree and
# not in the plan is named rather than skipped.

#
# The two decoders the receipt tests import at module scope come from the api dev extra,
# and this script installs nothing. It cannot provision them, so it says so by name instead
# of letting the failure arrive as a collection error the plan would drop.
for mod in zxingcpp numpy pdfplumber; do
  if ! "$PY" -c "import $mod" >/dev/null 2>&1; then
    echo "FAIL  api gate: this interpreter cannot import $mod. apps/api's dev extra pins it and the tests import it at module scope, so the suite cannot be collected. Install it into $PY (see tools/qa-env.ps1) before running the gate."
    exit 1
  fi
done

COLLECT_OUT="$WORK/collect.out"
# THE CONTRACT IS `tests/path.py: count`, AND THE GATE ASKS THE COLLECTOR FOR IT INSTEAD OF READING
# PYTEST'S RENDERING. Until 25 Dec 2026 this was `"$PY" -m pytest tests -q --co` and a sed for
# `^tests/...: [0-9]*$`. That per-file listing existed in pytest 8; in 9.1.1 - the version
# apps/api/pyproject.toml pins - `-q --co` prints a node tree (<Dir>, <Package>, <Module>, <Function>)
# and no per-file count at all, so FILES came back empty and the gate declared "pytest could not
# collect the suite (exit 0)" on a suite that collected 3,507 tests in 471 files. Measured twice on
# 25 Dec 2026: in the design-gates log for gate-image run 51684218581, and reproduced on this tree.
# A parser tied to a renderer is a gate that goes red when the renderer changes and reports it as a
# collection failure. This asks session.items, so the contract is the gate's own and pytest's output
# format cannot move it. pytest's own words still go to collect.log, which the FAIL branch prints.
"$PY" - >"$COLLECT_OUT" 2>"$WORK/collect.log" <<'PYCOLLECT'
import os
import sys
from contextlib import redirect_stdout

import pytest

lines = []


class PerFile:
    def pytest_collection_finish(self, session):
        counts = {}
        for item in session.items:
            path = getattr(item, "path", None) or getattr(item, "fspath", None)
            rel = os.path.relpath(str(path), str(session.config.rootdir))
            counts[rel] = counts.get(rel, 0) + 1
        for rel in sorted(counts):
            lines.append(f"{rel}: {counts[rel]}")


with redirect_stdout(sys.stderr):
    rc = pytest.main(["tests", "--co", "-q"], plugins=[PerFile()])
for line in lines:
    print(line)
sys.exit(rc)
PYCOLLECT
COLLECT_RC=$?
FILES=$(sed -n 's/^\(tests\/.*\): [0-9]*$/\1/p' "$COLLECT_OUT")
if [ "$COLLECT_RC" -ne 0 ] || [ -z "$FILES" ]; then
  echo "FAIL  api gate: pytest could not collect the suite (exit $COLLECT_RC); its own words:"
  # A collection error is written to STDOUT, not stderr: a message that printed only the log
  # showed an empty line and sent the reader hunting for the module by hand. Both streams, and
  # the missing module named outright when pytest named one.
  grep -E 'Error|error|ERROR' "$COLLECT_OUT" | head -20 | sed 's/^/  /'
  tail -20 "$WORK/collect.log" | sed 's/^/  /'
  missing_module=$(sed -n "s/.*No module named '\([^']*\)'.*/\1/p" "$COLLECT_OUT" | head -1)
  if [ -n "$missing_module" ]; then
    echo "FAIL  api gate: the suite needs the module '$missing_module', which $PY does not have. The gate installs nothing - install apps/api's dev extra into that interpreter (see tools/qa-env.ps1)."
  fi
  exit 1
fi
find tests -name 'test_*.py' | sort > "$WORK/tree-files.txt"
printf '%s\n' "$FILES" | sort > "$WORK/plan-files.txt"
MISSING=$(comm -23 "$WORK/tree-files.txt" "$WORK/plan-files.txt")
if [ -n "$MISSING" ]; then
  echo "FAIL  api gate: test files in the tree that are not in the plan, so nothing in them would run:"
  printf '%s\n' "$MISSING" | sed 's/^/  /'
  # A file that collects zero items prints no "path: N" line at all, so the plan drops it and
  # nothing anywhere says why. The usual cause is `pytest.importorskip` at module scope: a
  # missing module turns the whole file into a silent skip and pytest still exits 0, which is
  # how tests/catalog/test_integration_pipeline.py and test_review_queue.py sat outside a plan
  # on a box without psycopg2. Collect each one alone and print its own words rather than the
  # path a reader then has to investigate by hand.
  while IFS= read -r missing_file; do
    [ -n "$missing_file" ] || continue
    echo "api gate: why $missing_file is not in the plan - its own words collected alone:"
    "$PY" -m pytest "$missing_file" -q --co 2>&1 | sed -n '1,6p' | sed 's/^/    /'
  done <<< "$MISSING"
  echo "api gate: a file that collects nothing here is a missing module or a broken import, not a file with nothing to test."
  exit 1
fi
echo "api gate: collection complete - $(wc -l < "$WORK/tree-files.txt") test files in the tree, $(wc -l < "$WORK/plan-files.txt") in the plan"

PLAN="$WORK/plan.txt"
# AN EXCLUSION IS ALLOWED, AND IT IS LOUD. One file in this tree (tests/test_catalog_io.py) has
# never produced a byte of output on any host, and a sweep that can never pass one chunk never
# produces a number at all. Excluding it by name is honest only if the number is stated with the
# exclusion in the same sentence, so the exclusion is printed where the plan is built and it names
# the files it dropped. It is not a silent skip: an excluded file is a chunk nobody measured.
# THE SLOW FILE'S OWN TEST IDS, COLLECTED SO IT CAN BE SPLIT RATHER THAN MEASURED OUTSIDE THE SWEEP.
# Chunk 1 is tests/test_catalog_io.py: 45 tests, 106s on a fresh database, against a 119-second ceiling on
# the call that runs a batch - so it has been measured outside the sweep since the sweep existed, and a
# number measured outside the sweep is a number the sweep cannot certify. The file is not unmeasurable; it
# is too big for one call. Collecting its ids costs a few seconds (collection imports the app, it does not
# touch the database) and lets the plan carry three node-id chunks instead of one file chunk.
SPLIT_IDS="$WORK/slow-ids.txt"
: > "$SPLIT_IDS"
if [ -n "${SLOW_CHUNK_FILES:-}" ] && [ "${API_GATE_SPLIT_SLOW:-1}" = 1 ]; then
  # shellcheck disable=SC2086 # the list is a space-separated set of files, by design
  "$PY" -m pytest $SLOW_CHUNK_FILES --collect-only -q -p no:cacheprovider 2>/dev/null \
    | grep -E '^tests/.*::' > "$SPLIT_IDS" || true
  echo "api gate: collected $(wc -l < "$SPLIT_IDS" | tr -d ' ') test id(s) from ${SLOW_CHUNK_FILES} for the split"
fi

"$PY" - "$PLAN" "$COLLECT_OUT" "${API_GATE_EXCLUDE:-}" "$SLOW_CHUNK_FILES" "$SPLIT_IDS" <<'PYEOF'
import sys, pathlib
plan_path, collect_out = sys.argv[1], sys.argv[2]
# The excluded files STAY in the plan: the plan's bytes are the resume key (sha256 of this file),
# so dropping one here would discard every green chunk measured so far. What changes is the chunk's
# verdict - see run_chunk, where an excluded chunk is recorded as "excluded" and never run.
excluded = {e.strip() for e in (sys.argv[3] if len(sys.argv) > 3 else "").split(",") if e.strip()}
rows = pathlib.Path(collect_out).read_text()
files = []
for line in rows.splitlines():
    if line.startswith("tests/") and ": " in line:
        f, c = line.rsplit(": ", 1)
        if c.strip().isdigit():
            files.append((f, int(c)))
if excluded:
    print("EXCLUDED BY NAME, NOT MEASURED: " + ", ".join(sorted(excluded)))
slow = {e.strip() for e in (sys.argv[4] if len(sys.argv) > 4 else "").split(",") if e.strip()}
# THE SPLIT, WHEN THE IDS WERE COLLECTED. A slow file becomes ceil(ids/SPLIT_AT) chunks of node ids, so no
# single call carries the whole file's cost. SPLIT_AT is 15 against a 45-test file whose 106s is mostly
# test time: 15 tests is about a third of the cost, comfortably inside the ceiling that one file is not.
# If the ids could not be collected the file stays one chunk, exactly as before - a failed collection must
# not silently shrink what the sweep measures.
SPLIT_AT = 15
split_ids = {}
ids_path = sys.argv[5] if len(sys.argv) > 5 else ""
if ids_path and pathlib.Path(ids_path).exists():
    for line in pathlib.Path(ids_path).read_text().splitlines():
        line = line.strip()
        if "::" not in line:
            continue
        owner = line.split("::", 1)[0]
        if owner in slow:
            split_ids.setdefault(owner, []).append(line)
chunks, slow_chunks, cur, n = [], [], [], 0
for f, c in files:
    if f in slow:
        # Its own chunk: a budget is a statement about one file's cost, and it is only that
        # file's cost if nothing else shares the chunk.
        if cur:
            chunks.append(cur); cur, n = [], 0
        ids = split_ids.get(f) or []
        if len(ids) > SPLIT_AT:
            for i in range(0, len(ids), SPLIT_AT):
                slow_chunks.append(ids[i : i + SPLIT_AT])
        else:
            slow_chunks.append([f])
        continue
    if n + c > 20 and cur:
        chunks.append(cur); cur, n = [], 0
    cur.append(f); n += c
if cur: chunks.append(cur)
if slow_chunks:
    # FIRST, WHILE THE DATABASE IS STILL THE ONE THE MIGRATIONS MADE. The file's cost climbs with
    # every row the chunks before it leave behind (20,090 medications took it past 600s), which is
    # a defect in the file's isolation and is on the list after the reds - it must not decide
    # whether the sweep can measure it at all.
    chunks = slow_chunks + chunks
    print(
        "SLOW, FIRST IN THE PLAN: "
        + ", ".join(c[0].split("::", 1)[0] for c in slow_chunks)
        + f" in {len(slow_chunks)} chunk(s)"
    )
pathlib.Path(sys.argv[1]).write_text("\n".join(" ".join(c) for c in chunks) + "\n")
print(f"{len(chunks)} chunks over {sum(c for _, c in files)} tests in {len(files)} files")
PYEOF

# The fast subset: which test files cover the source files this branch changed.
# A test covers a source file when it names it, by module path or by file name, which
# is how this suite imports the product anyway.
SELECTED_PLAN="$WORK/plan.txt"
if [ "${API_GATE_FAST:-0}" = 1 ]; then
  # Against the last commit that had a FULL green run, not the merge base with main: the merge
  # base makes every commit this branch merged from main count as "changed by this branch",
  # which selected 86 of 115 chunks - historically true, practically useless. The file records
  # the commit a full green run ended on; it is written by this script at the end of one, and
  # it is seeded with the pushed tip so the first run has something to compare against.
  GREEN_FILE="$REPO/apps/api/scripts/gate-api-last-green.txt"
  # The record now carries the reasoning under its first line, so the commit is the FIRST line and
  # nothing else. Reading the whole file would concatenate the notes into a sha that cannot resolve.
  BASE=$(head -1 "$GREEN_FILE" 2>/dev/null | tr -d '[:space:]' || true)
  if [ -z "$BASE" ] || ! git -C "$REPO" cat-file -e "$BASE^{commit}" 2>/dev/null; then
    echo "api gate: fast subset - no usable record of a full green run, so the subset is the whole plan"
    BASE=$(git -C "$REPO" rev-parse HEAD)
  fi
  CHANGED=$(git -C "$REPO" diff --name-only "$BASE"..HEAD -- apps/api/src | sed 's#apps/api/src/##')
  SELECTED_PLAN="$WORK/plan-fast.txt"
  : > "$SELECTED_PLAN"
  if [ -n "$CHANGED" ]; then
    while read -r chunk; do
      hit=0
      for f in $chunk; do
        for src in $CHANGED; do
          mod=$(echo "$src" | sed 's#/#.#g; s#\.py$##')
          if grep -qE "($src|$mod)" "$f" 2>/dev/null; then hit=1; break; fi
        done
        [ "$hit" = 1 ] && break
      done
      [ "$hit" = 1 ] && echo "$chunk" >> "$SELECTED_PLAN"
    done < "$PLAN"
    echo "api gate: fast subset - $(wc -l < "$SELECTED_PLAN") of $(wc -l < "$PLAN") chunks cover the changed source files"
    echo "api gate: changed: $(echo $CHANGED | cut -c1-120)"
  else
    echo "api gate: fast subset - no source files changed against $BASE, so nothing to run"
  fi
fi
PLAN="$SELECTED_PLAN"
# A way to run named chunks, for testing the resume machinery and for continuing a run by hand
# without pretending the result is a whole run: the aggregate still refuses to say COMPLETE.
if [ -n "${API_GATE_ONLY_CHUNKS:-}" ]; then
  awk -v want=" ${API_GATE_ONLY_CHUNKS} " 'BEGIN { n = 0 } { n += 1; if (index(want, " " n " ") > 0) print }' "$PLAN" > "$WORK/plan-only.txt"
  PLAN="$WORK/plan-only.txt"
  echo "api gate: running only chunks ${API_GATE_ONLY_CHUNKS} - this is not a full run"
fi
PLAN_HASH=$(sha256sum "$PLAN" | cut -d' ' -f1)

# STRAY PATCH ARTEFACTS. `patch` leaves a `.orig` beside the file it shadowed and a `.rej` beside
# the hunk it could not place. Three `.orig` files reached the tree in f335bec and nothing noticed:
# a `.orig` is silent, it sits next to the file it shadows, and it disappears into a `git add -A`
# file list that scrolls. A pre-commit hook would be the check a person can skip - with --no-verify,
# from another tool, or by never installing it - so it lives here, where it runs whether or not
# anyone remembers. Committed AND worktree, because the three that happened were committed.
STRAY_COMMITTED=$(git -C "$REPO" ls-files | grep -E '\.(orig|rej)$' || true)
if [ -n "$STRAY_COMMITTED" ]; then
  echo "api gate: stray patch artefacts are COMMITTED in the tree:"
  echo "$STRAY_COMMITTED" | sed 's/^/  /'
  echo "api gate: a .orig is a stale copy beside the file it shadows. Delete it and commit the deletion."
  exit 1
fi
STRAY_WORKTREE=$(git -C "$REPO" status --porcelain | grep -E '\.(orig|rej)$' || true)
if [ -n "$STRAY_WORKTREE" ]; then
  echo "api gate: stray patch artefacts in the worktree:"
  echo "$STRAY_WORKTREE" | sed 's/^/  /'
  exit 1
fi
COMMIT_NOW=$(git -C "$REPO" rev-parse HEAD)
TREE_NOW=$(git -C "$REPO" rev-parse 'HEAD^{tree}')
"$PY" - "$RESUME_FILE" "$PLAN_HASH" "$COMMIT_NOW" "$(wc -l < "$PLAN")" "$TREE_NOW" <<'PYEOF'
import json, os, sys
path, plan_hash, commit, total = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
tree = sys.argv[5]
state = None
if os.path.exists(path):
    try:
        with open(path) as fh:
            state = json.load(fh)
    except Exception:
        state = None
_previous = state or {}
if not state or state.get("plan_hash") != plan_hash or state.get("commit") != commit or state.get("tree") != tree:
    # A green chunk is a statement about a tree. Inheriting one across a changed tree would be a
    # claim nobody can check - the sandbox restarts, the worktree is edited between batches, and a
    # resumed run would carry greens measured against something that no longer exists. So a moved
    # tree discards them and re-runs them, loudly, rather than trusting them quietly.
    if _previous.get("tree") and _previous.get("tree") != tree:
        was = sum(1 for c in (_previous.get("chunks") or {}).values() if c.get("status") == "green")
        print(
            f"api gate: the tree moved since this state file was written "
            f"({str(_previous.get('tree'))[:12]} -> {tree[:12]}): discarding {was} recorded "
            f"green chunk(s) and re-running them"
        )
    state = {"plan_hash": plan_hash, "commit": commit, "tree": tree, "total": total, "chunks": {}}
tmp = path + ".tmp"
with open(tmp, "w") as fh:
    json.dump(state, fh, indent=1, sort_keys=True)
os.replace(tmp, path)  # atomic: a kill mid-write leaves the previous state, not a truncated file
done = sum(1 for c in state["chunks"].values() if c.get("status") == "green")
print(f"api gate: resuming from {path} - {done} of {total} chunks already green at {commit[:7]}")
PYEOF

# One chunk, run once, its result written immediately. A function rather than a loop body because
# the pass now runs twice - forward over everything that is not green, then again over the reds -
# and a loop body cannot be called from two places without being copied, which is how a gate ends
# up with two behaviours that drift apart.
run_chunk() {
  local index="$1" chunk="$2" status attempt rc out first fail_log
  # THE STATE FILE IS READ AND WRITTEN BY SEVERAL CHUNKS AT ONCE when workers > 1, and every writer
  # rewrites the whole document: an unlocked read-modify-write loses the other workers' rows. The lock
  # is the file's own, taken shared for a read and exclusive for a write, so the serial path pays one
  # flock and nothing else changes.
  status=$(flock -s "${RESUME_FILE}.lock" "$PY" - "$RESUME_FILE" "$index" <<'PYEOF'
import json, sys
state = json.load(open(sys.argv[1]))
c = state["chunks"].get(sys.argv[2], {})
print(c.get("status", "pending"))
PYEOF
)
  if [ "$status" = "green" ] || [ "$status" = "excluded" ] || [ "$status" = "measured_externally" ]; then
    echo "api gate: chunk $index already ${status} in this run's state file; skipped"
    return 0
  fi
  # AN EXCLUDED CHUNK IS NOT A PASS AND NOT A FAILURE. A file that has never produced a byte of
  # output on any host is a thing nobody has measured, and the instrument has to be able to say so
  # or it says something false: the environment bucket said "not our problem" for a file that had
  # never run anywhere. Named by API_GATE_EXCLUDE, recorded as "excluded", printed in the summary
  # and in the record beside the count.
  if [ -n "${API_GATE_EXCLUDE:-}" ]; then
    local all_excluded=1 f
    for f in $chunk; do
      case ",${API_GATE_EXCLUDE}," in
        *",$f,"*) ;;
        *) all_excluded=0 ;;
      esac
    done
    if [ "$all_excluded" = 1 ]; then
      "$PY" - "$RESUME_FILE" "$index" "$chunk" <<'PYEOF'
import json, sys
path, index, chunk = sys.argv[1], sys.argv[2], sys.argv[3]
state = json.load(open(path))
previous = state["chunks"].get(index, {})
history = list(previous.get("history") or [])
history.append({"attempt": len(history) + 1, "status": "excluded", "exit": None,
                "first_failure": "excluded by API_GATE_EXCLUDE: " + chunk})
state["chunks"][index] = {
    "status": "excluded",
    "exit": None,
    "attempts": len(history),
    "first_failure": "excluded by API_GATE_EXCLUDE: " + chunk,
    "output": None,
    "history": history,
}
with open(path + ".tmp", "w") as fh:
    json.dump(state, fh, indent=1, sort_keys=True)
import os
os.replace(path + ".tmp", path)
PYEOF
      echo "api gate: EXCLUDED chunk $index ($chunk) - never measured, not green and not red"
      return 0
    fi
  fi
  # A red chunk is re-run at the END of the pass, not in the middle of it. Re-running it inline
  # meant a genuine failure spent a minute of every invocation and the chunks behind it never ran:
  # the gate told us one true thing and nothing about the other hundred. The verdict is unchanged -
  # a chunk still red at the end makes the gate red - but the pass now actually reports.
  if [ "$status" = "red" ] && [ "$GATE_PHASE" = "forward" ]; then
    echo "api gate: chunk $index is red; it will be re-run at the end of the pass"
    return 0
  fi
  if [ "$status" = "pending" ] && [ "$GATE_PHASE" = "final" ]; then
    return 0
  fi
  # A CHUNK MUST NEVER OUTLIVE THE CALL THAT STARTED THE BATCH. The budget used to be checked only
  # at a chunk boundary, so one slow chunk ran past the caller's wall clock and the whole batch was
  # killed inside it - three times in one night, each time losing the chunk in flight. The cap is
  # the smaller of the configured chunk timeout and what is left of the batch, so a batch always
  # returns on its own terms and the chunk it was inside is recorded as killed (retryable, never
  # green, never red): a chunk that did not finish says nothing about the code.
  local chunk_cap="$CHUNK_TIMEOUT"
  if [ "$BATCHED" = 1 ]; then
    # THE CAP IS THE CALLER'S WALL CLOCK, NOT WHAT IS LEFT OF THE BATCH. Capping at budget_left meant
    # a chunk that needs 70s could never finish inside a 60s batch: it was killed at the boundary
    # every time and the batch made no progress at all (chunk 40, then another). A batch now gives
    # its current chunk up to CHUNK_CAP seconds - under the caller's own limit - and stops at the
    # boundary afterwards, so a slow chunk costs one batch instead of blocking the sweep for ever.
    local chunk_cap="${API_GATE_CHUNK_CAP:-100}"
    [ "$CHUNK_TIMEOUT" -lt "$chunk_cap" ] && chunk_cap="$CHUNK_TIMEOUT"
  fi
  # IS THIS THE SLOW CHUNK? Its cap is its own, above what it costs, and its duration is recorded
  # rather than inferred from the summary's shape.
  local is_slow=0 f
  for f in $chunk; do
    case " ${SLOW_CHUNK_FILES} " in *" $f "*) is_slow=1 ;; esac
  done
  if [ "$is_slow" = 1 ] && [ "$SLOW_CHUNK_CAP" -gt "$chunk_cap" ]; then
    chunk_cap="$SLOW_CHUNK_CAP"
    echo "api gate: chunk $index carries ${SLOW_CHUNK_FILES} and gets its own ${chunk_cap}s cap"
  fi
  attempt=0
  rc=1
  while :; do
    attempt=$((attempt + 1))
    local chunk_t0 chunk_t1
    chunk_t0=$(date +%s%N)
    out=$(timeout "$chunk_cap" "$PY" -m pytest $chunk -q --tb=line -rf -rs 2>&1)
    rc=$?
    chunk_t1=$(date +%s%N)
    CHUNK_MS=$(( (chunk_t1 - chunk_t0) / 1000000 ))
    if [ "$rc" -eq 124 ] && [ "$attempt" -lt 2 ] && [ "$BATCHED" = 0 ]; then
      echo "api gate: chunk $index timed out at ${chunk_cap}s; retrying once (this is attempt $attempt)"
      continue
    fi
    if [ "$rc" -eq 124 ]; then
      echo "api gate: RETRY chunk $index hit the ${chunk_cap}s cap (batch budget); recorded as killed, not red and not green - the next batch re-runs it"
    fi
    break
  done
  first=""
  fail_log=""
  if [ "$rc" -ne 0 ]; then
    # The chunk's output is the only place the assertion lives, and it used to die with the
    # scratch directory: the gate could name the test and not quote the line. Kept per commit, so
    # a later run reads what failed instead of reproducing it.
    # WHERE THE OUTPUT GOES IS THE CALLER'S, BECAUSE /tmp DIES WITH THE CONTAINER. Inside gate-image
    # this used to write /tmp/api-gate-failures/<sha>/chunk-N.log - a path that is inside the container,
    # so the run named the failing test, printed the path, and then threw the file away when the
    # container exited. Measured 25 Dec 2026 on run 51722248505: six red chunks, one of which (92) had
    # no FAILED line and was printed in full, and four whose reasons existed only in a file nobody could
    # reach. The default is unchanged for a local run; the workflow sets API_GATE_FAILURE_DIR to a path
    # it mounts and uploads.
    local fail_dir="${API_GATE_FAILURE_DIR:-/tmp/api-gate-failures}/$(git -C "$REPO" rev-parse --short HEAD)"
    mkdir -p "$fail_dir" 2>/dev/null || true
    fail_log="$fail_dir/chunk-$index.log"
    # A WRITE THAT FAILS SILENTLY IS THE SAME AS NOT WRITING. Inside the image the gate runs as the
    # unprivileged `gate` user and this directory is mounted from the runner's workspace, so the write
    # can be refused by permissions - and on run 51729478575 it was: the gate printed "output kept at
    # /gate-failures/b6430198/chunk-89.log" and the uploaded artifact came back empty ("No files were
    # found with the provided path: gate-failures/"). The line below is printed whether or not the
    # write worked, so the log can never again claim to have kept something it did not.
    if ! printf '%s\n' "$out" > "$fail_log" 2>/dev/null; then
      echo "api gate: COULD NOT WRITE $fail_log - the failing chunk's output is only in this log"
      fail_log=""
    fi
    # AND THE REASON GOES IN THE LOG TOO, NOT ONLY IN THE FILE. An artifact is the better home and a
    # file that cannot be written is not a plan: the first failing test and its own lines are printed
    # here for EVERY red chunk, so a red run explains itself even when the upload is empty.
    if echo "$out" | grep -q '^FAILED'; then
      echo "api gate: chunk $index, the failing test and its own lines:"
      echo "$out" | grep -n -A 12 '^FAILED' | head -20 | sed 's/^/    /'
    fi
    case "$rc" in
      124) fallback="chunk hit the ${chunk_cap}s cap (exit 124)" ;;
      137|143) fallback="chunk was KILLED by a signal (exit $rc) - not evidence about the code" ;;
      *) fallback="chunk exited $rc with no FAILED line" ;;
    esac
    first=$(echo "$out" | grep -m1 '^FAILED' || echo "$fallback")
    # A chunk that exits non-zero without a FAILED line used to print one generic sentence and
    # nothing else - "chunk timed out or errored (exit 1)" - which reads like a verdict and is not
    # one, and which is why the 77-to-133 stretch on 17 Dec could not be diagnosed for hours. The
    # tail goes under the header every time, so that sentence can never stand alone.
    if ! echo "$out" | grep -q '^FAILED'; then
      # THE FIRST ERROR IS THE ONE THAT MATTERS, AND THIS USED TO PRINT ONLY THE LAST 40 LINES. A guard
      # that fires at setup of every test after a leak turns one real defect into a page of identical
      # errors, so the tail showed the last four victims and none of them was the cause: chunk 76 at
      # defffda2 printed four "a session was opened and not closed" errors and the test that opened the
      # session was above the cut. The first error block and the test ids around it are printed here, and
      # the last block after them, because a tail answers "did it end badly" and not "who did it".
      first_err=$(echo "$out" | grep -n -m1 -E '^_{5,}.*(ERROR|FAILED)|^E   ' | cut -d: -f1)
      if [ -n "$first_err" ]; then
        from=$(( first_err > 6 ? first_err - 6 : 1 ))
        echo "api gate: chunk $index produced no FAILED line; first error at line $first_err, with the tests around it:"
        echo "$out" | sed -n "${from},$(( first_err + 12 ))p" | sed 's/^/    /'
      else
        echo "api gate: chunk $index produced no FAILED line and no error block; its last 40 lines:"
      fi
      echo "api gate: chunk $index, its last 40 lines:"
      echo "$out" | tail -40 | sed 's/^/    /'
    fi
    # A KILL IS NOT A RED. The state writer has treated 124/137/143 as "killed" for a while, and
    # this counter did not: it incremented on every non-zero exit, so a chunk the gate itself cut
    # short printed FAIL and counted as a failure the pass was going to report. The two now agree.
    if [ "$rc" -ne 124 ] && [ "$rc" -ne 137 ] && [ "$rc" -ne 143 ]; then
      FAILED_CHUNKS=$((FAILED_CHUNKS + 1))
      echo "FAIL  api gate: chunk $index -> $first (attempt $attempt)"
      [ -z "$FIRST_FAILURE" ] && FIRST_FAILURE="chunk $index: $first"
    else
      echo "api gate: chunk $index did not finish (exit $rc) - not counted as red, not counted as green"
    fi
    echo "api gate: output kept at $fail_log"
  fi
  # WHAT THE CHUNK EXECUTED, NOT ONLY WHETHER IT EXITED 0. A chunk whose every test skipped exits 0,
  # and in a verdict that counts chunks it is indistinguishable from a chunk where every test passed.
  # The live example: tests/test_financial_immutability.py:151 skips with "purchase_items is empty for
  # this fixture; the trigger is asserted below" - one table's immutability trigger not asserted on
  # that path, in a file about money - and the chunk reports green, so "228 of 228 chunks pass" carries
  # no way for a reader to learn it happened. The counts are read from the chunk's own tail, which the
  # gate already captures; nothing is re-derived and nothing is assumed.
  # FORTY LINES, NOT SIX, BECAUSE -rs MOVED THE COUNTS. Adding the skip-name capture put pytest's
  # "short test summary info" block (one line per skipped test) between the run and its own counts
  # line, so a six-line tail held the SKIPPED lines and no "N skipped" at all: the sweep of 61960b1
  # printed "4 skipped" over a names line carrying fifteen. The counts are read from a window wide
  # enough to contain the summary line whatever pytest puts above it.
  chunk_tail=$(printf '%s\n' "$out" | tail -40)
  # THE NAMES, NOT ONLY THE COUNT. -rs makes pytest print "SKIPPED [1] tests/x.py:151: reason", and a
  # certificate that says "15 skipped" without naming them answers a narrower question than the one it
  # is read as answering: the reader can see that something did not run and cannot see what.
  chunk_skips=$(printf '%s\n' "$out" | grep -E '^SKIPPED \[' | sed -E 's/^SKIPPED \[[0-9]+\] //' | tr '\n' '|')
  flock -x "${RESUME_FILE}.lock" "$PY" - "$RESUME_FILE" "$index" "$rc" "$attempt" "$first" "$fail_log" "$CHUNK_MS" "$chunk" "$is_slow" "$chunk_tail" "$chunk_skips" <<'PYEOF'
import json, os, re, sys
path, index, rc, attempt, first, fail_log = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), sys.argv[5], sys.argv[6]
chunk_ms, chunk_files, is_slow = int(sys.argv[7]), sys.argv[8], sys.argv[9] == "1"
chunk_tail = sys.argv[10] if len(sys.argv) > 10 else ""
chunk_skips = sys.argv[11] if len(sys.argv) > 11 else ""


def _tail_count(word):
    """How many tests the chunk's own tail says it <word>.

    Two shapes are read: this repository's suite line ("SUITE: collected 18, executed 18, passed 16,
    failed 2, errored 0, skipped 0, NOT EXECUTED 0") and pytest's own tail ("16 passed, 2 skipped in
    22.90s"). A word with no count is a zero: pytest does not print a count it does not have.
    """
    found = re.findall(rf"\b{word} (\d+)", chunk_tail)
    if not found:
        # PYTEST'S OWN ORDER IS "N skipped", NOT "skipped N". The suite line prints "skipped 0" and
        # pytest prints "2 skipped in 22.90s", and only the first shape was read - so a chunk whose
        # tail happened to end with pytest's line counted zero. The sweep of 61960b1 is the proof:
        # its names line carried fifteen tests and its count said four, because -rs pushed the suite
        # line out of the six-line window for the two chunks that skip most.
        found = re.findall(rf"(\d+) {word}\b", chunk_tail)
    return int(found[-1]) if found else 0


chunk_passed = _tail_count("passed")
chunk_skipped = _tail_count("skipped")
chunk_xfailed = _tail_count("xfailed")
state = json.load(open(path))
status = "green" if rc == 0 else ("retryable" if rc == 124 else
          ("killed" if rc in (124, 137, 143) else "red"))
# 124 is the timeout the gate itself imposed and 137/143 are signals: SIGKILL and SIGTERM.
# A killed chunk says nothing about the code - it says something interrupted the runner - so
# it is not counted as a red, it is not counted as a green, and the pass cannot be COMPLETE
# while one exists. The first version of this printed "chunk timed out or errored (exit 143)"
# and counted it as a failure, which sent the queue investigating its own kill as a defect.
# THE ATTEMPTS ARE A HISTORY, NOT A COUNTER. This used to write one entry per chunk, so a chunk that
# failed its first attempt and passed on the re-run at the end of the pass read afterwards as
# attempts 1, exit 0, no failure - as if it had passed first time - while the run log still carried
# the FAIL line, and the summary printed "0 chunk(s) needed more than one attempt" over a pass in
# which two chunks had needed one. A verdict that overwrites its own history is not a verdict.
previous = state["chunks"].get(index, {})
history = list(previous.get("history") or [])
if not history and previous.get("attempts"):
    # A state file from before this change recorded only the last attempt. Keep what it said.
    history.append(
        {
            "attempt": previous["attempts"],
            "status": previous.get("status"),
            "exit": previous.get("exit"),
            "first_failure": previous.get("first_failure") or "",
        }
    )
history.append({"attempt": len(history) + 1, "status": status, "exit": rc, "first_failure": first})
state["chunks"][index] = {
    "status": status,
    "exit": rc,
    "attempts": len(history),
    "first_failure": first,
    "output": fail_log or None,
    "history": history,
    # WHAT THE CHUNK COST, not what it was expected to cost. A slow chunk's budget is only honest
    # if the run says what the chunk actually took.
    "milliseconds": chunk_ms,
    "seconds": round(chunk_ms / 1000.0, 1),
    "files": chunk_files,
    "slow": is_slow,
    # WHAT THE CHUNK EXECUTED. Without these three a chunk that skipped every test and a chunk that
    # passed every test produce the same record, which is how a skip becomes invisible in a
    # certificate that counts chunks.
    "passed": chunk_passed,
    "skipped": chunk_skipped,
    "xfailed": chunk_xfailed,
    # WHICH tests skipped, when pytest named them. A count is a number a reader cannot act on.
    "skipped_tests": [t for t in chunk_skips.split("|") if t],
}
tmp = path + ".tmp"
with open(tmp, "w") as fh:
    json.dump(state, fh, indent=1, sort_keys=True)
os.replace(tmp, path)
PYEOF
}

# CHUNKS MEASURED OUTSIDE THE SWEEP, RECORDED BEFORE ANY CHUNK RUNS. One test file costs 106s on a
# database rebuilt from zero and this sweep pays a cold setup per invocation under a call ceiling
# shorter than that, so it cannot run inside a chunk here. It is NOT dropped from the plan: a row that
# carries its own number, its own command and its own cause is recorded in the state, so the plan
# still accounts for every chunk and the certificate can say that no chunk is unmeasured. The
# evidence file is committed beside this script, and scripts/gate-external-chunks.py refuses a record
# without tests/passed/seconds/command/database/why, one that did not all pass, or one that names a
# chunk this plan does not contain.
EXTERNAL_FILE="$REPO/apps/api/scripts/gate-external.json"
if [ -f "$EXTERNAL_FILE" ]; then
  if ! "$PY" scripts/gate-external-chunks.py --plan "$PLAN" --state "$RESUME_FILE" \
        --external "$EXTERNAL_FILE" --record; then
    echo "api gate: INCOMPLETE - the external-measurement file was refused (see above); nothing is recorded"
    exit 1
  fi
fi

for GATE_PHASE in forward final; do
  [ "$GATE_PHASE" = "final" ] && FAILED_CHUNKS=0
  index=0
  if [ "$WORKERS" -gt 1 ] && [ "$BATCHED" = 0 ]; then
    # N CHUNKS AT ONCE. The pool is deliberately the smallest thing that can answer the question: the
    # same plan, the same per-chunk function, the same state rows - only the waiting changes. What is
    # NOT safe to leave implicit is the state file, so every write takes an exclusive flock and every
    # read a shared one (see run_chunk), and the counters the workers would have set in their own
    # subshells are rebuilt from the state they wrote rather than from a variable that never came back.
    while read -r chunk; do
      index=$((index + 1))
      while [ "$(jobs -rp | wc -l)" -ge "$WORKERS" ]; do
        wait -n 2>/dev/null || true
      done
      run_chunk "$index" "$chunk" &
    done < "$PLAN"
    wait
    if [ "$GATE_PHASE" = "final" ]; then
      mapfile -t _reds < <("$PY" - "$RESUME_FILE" <<'PYEOF'
import json, sys
state = json.load(open(sys.argv[1]))
reds = sorted(
    (int(i), str(c.get("first_failure") or "")) for i, c in state["chunks"].items() if c["status"] == "red"
)
print(len(reds))
for i, first in reds:
    print(f"chunk {i}: {first}")
PYEOF
)
      FAILED_CHUNKS="${_reds[0]:-0}"
      FIRST_FAILURE="${_reds[1]:-}"
    fi
  else
    while read -r chunk; do
      index=$((index + 1))
      run_chunk "$index" "$chunk"
      if [ "$BATCHED" = 1 ] && [ $((SECONDS - BATCH_START)) -ge $((UNTIL_MINUTES * 60)) ]; then
        break 2   # out of the chunk loop AND the phase loop, at a chunk boundary, never mid-chunk
      fi
    done < "$PLAN"
  fi
done

# THE WORKER COUNT IS PRINTED BECAUSE IT IS A PROPERTY OF THE MEASUREMENT, not a preference: two runs
# of the same plan that differ here are not comparable, and a run that says nothing about it invites
# exactly that comparison. A batched run says one, because it is serial by construction.
echo "api gate: workers=$WORKERS$([ "$WORKERS" -gt 1 ] && [ "$BATCHED" = 1 ] && echo ' (a batched run is serial)')"

if [ "$BATCHED" = 1 ]; then
  "$PY" - "$RESUME_FILE" "$SECONDS" <<'PYEOF'
import json, os, sys
state = json.load(open(sys.argv[1]))
# HOW MANY BATCHES THIS SWEEP TOOK, counted in the state the run itself writes. "Ran in eleven
# batches on one tree" is a true sentence about a sweep chopped by a call ceiling; "ran once" would
# not be, and a reader is entitled to know which one it was.
state["batches"] = int(state.get("batches") or 0) + 1
tmp = sys.argv[1] + ".tmp"
with open(tmp, "w") as fh:
    json.dump(state, fh, indent=1, sort_keys=True)
os.replace(tmp, sys.argv[1])
chunks = state["chunks"]
green = sum(1 for c in chunks.values() if c["status"] == "green")
red = sorted(int(i) for i, c in chunks.items() if c["status"] == "red")
left = state["total"] - len(chunks)
print(
    f"api gate: BATCH - {green} green, {len(red)} red, {left} chunk(s) not yet measured, "
    f"{len(chunks)} of {state['total']} with a result at {state['commit'][:7]} "
    f"tree {state['tree'][:12]}, stopped after {sys.argv[2]}s at a chunk boundary"
)
if red:
    print("api gate: red chunks so far: " + ", ".join(str(i) for i in red))
print("api gate: a batch is not a proof; the record is written only by a run whose every chunk is green")
PYEOF
  exit 0
fi

# THE SUMMARY IS A FUNCTION BECAUSE IT IS PRINTED TWICE. Once for the run's own verdict, and once
# again after the last-green arm re-runs its chunk against the record this run just wrote - a chunk
# whose verdict changes from red to green there, which makes the first summary stale. One composer,
# so the two can never disagree; the recorder reads the LAST summary line in the log.
summarise() {
  SLOW_CHUNK_CAP="$SLOW_CHUNK_CAP" "$PY" - "$RESUME_FILE" <<'PYEOF'
import json, os, sys
state = json.load(open(sys.argv[1]))
chunks = state["chunks"]
green = sum(1 for c in chunks.values() if c["status"] == "green")
red = sum(1 for c in chunks.values() if c["status"] == "red")
retryable = sum(1 for c in chunks.values() if c["status"] == "retryable")
excluded = sorted(int(i) for i, c in chunks.items() if c["status"] == "excluded")
external = sorted(int(i) for i, c in chunks.items() if c["status"] == "measured_externally")
# Derived from the history rather than from a counter beside it: two facts recorded separately
# drift, one derived from the other cannot. A retry that repaired an operator error and a retry that
# re-ran a designed failure are both retries, so this counts attempts, not intentions.
def attempts_of(chunk):
    return len(chunk.get("history") or []) or chunk.get("attempts", 1)


attempts = sum(attempts_of(c) for c in chunks.values())
retried = sorted(int(i) for i, c in chunks.items() if attempts_of(c) > 1)
line = (
    f"{green} green, {red} red, {retryable} retryable, {len(excluded)} excluded, "
    f"{len(external)} measured outside the sweep, "
    f"{len(chunks)} of {state['total']} chunks with a result, "
    f"{len(retried)} chunk(s) needed more than one attempt, {attempts} attempts total"
)
if retried:
    line += f": chunk(s) {', '.join(str(i) for i in retried)} - a retry is a repair, not a proof"
# THE COUNTS THAT WERE INVISIBLE. A verdict that counts chunks says nothing about what the chunks
# executed, so "228 of 228 chunks pass" could hide a chunk where every test skipped. These are totals
# over the final state, like every other number on this line.
def _total(field):
    return sum(int(c.get(field) or 0) for c in chunks.values())


passed_total = _total("passed")
skipped_total = _total("skipped")
xfailed_total = _total("xfailed")
line += f", {passed_total} passed, {skipped_total} skipped, {xfailed_total} xfailed"
print(line)
# A CHUNK THAT SKIPPED IS A CHUNK THAT MEASURED LESS THAN ITS COUNT SAYS, and it is named rather than
# folded into a number: the reader of a certificate has to be able to see it without the state file.
skipped_chunks = sorted(int(i) for i, c in chunks.items() if int(c.get("skipped") or 0) > 0)
if skipped_chunks:
    print(
        f"api gate: SKIPPED, NOT MEASURED: {skipped_total} test(s) in chunk(s) "
        + ", ".join(str(i) for i in skipped_chunks)
        + " - a chunk that skipped is a chunk that measured less than its count says"
    )
    skipped_names = [t for c in chunks.values() for t in (c.get("skipped_tests") or [])]
    if skipped_names:
        print("api gate: THE TESTS THAT DID NOT RUN: " + "; ".join(skipped_names))
# THE RED CHUNKS ARE NAMED ON A COMPLETED SWEEP TOO, NOT ONLY ON AN INCOMPLETE ONE. This list was printed
# only under "INCOMPLETE - re-run the same command", so a sweep that finished and ended red printed its
# counts and no list of which chunks failed. record_gate_verdict.py reads these lines and nothing else, so
# it wrote "red: none" into a record whose own second line says "verdict: red". Measured 29 Dec 2026 on
# d4f08aa4: "209 green, 10 red, 220 of 220 chunks with a result" over the same sweep that produced
# gate-verdicts/d4f08aa....txt reading "red: none" - the announced number not being the real number, in the
# certificate the register reads. Derived from the final state, like every other line the gate prints
# about itself, so it cannot describe an earlier attempt.
red_chunks = sorted(int(i) for i, c in chunks.items() if c.get("status") in ("red", "killed"))
if red_chunks:
    noun = "chunk is" if len(red_chunks) == 1 else "chunks are"

    # A RED MUST CARRY ITS NAME. "red: 146" is honest and useless: this file exists so a person who was
    # not there can act on it, and a number cannot be acted on. Measured 30 Dec 2026 on 63e2038, where
    # the verdict read "red: 146, 178" and nothing in the artifact said what 146 was. The first FAILED
    # line of each red chunk is already in the state - it is what the run printed when the chunk
    # failed - so the name costs nothing and travels into the record with this line.
    def _name(i):
        first = (chunks[str(i)].get("first_failure") or "").strip() or "no FAILED line"
        return f"{i} ({first})"

    print(f"api gate: {len(red_chunks)} {noun} red: {', '.join(_name(i) for i in red_chunks)}")
# EXCLUDED IS TERMINAL AND IT IS NAMED. A run is complete when every chunk is green or excluded,
# and a complete run that excluded anything says so on its own line, because a number whose
# exclusion is only in the state file is a number that reads as full coverage.
if excluded:
    print(
        "EXCLUDED, NEVER MEASURED: chunk(s) "
        + ", ".join(str(i) for i in excluded)
        + " - excluded by name; this run does not cover them"
    )
# A CHUNK MEASURED OUTSIDE THE SWEEP IS PRINTED WITH ITS EVIDENCE, NOT COUNTED QUIETLY. Its number is
# real - every test in it passed - and its cause is named, so a reader can tell it from a chunk the
# sweep ran without opening the state file.
for i in external:
    c = chunks[str(i)]
    ev = c.get("external") or {}
    print(
        f"MEASURED OUTSIDE THE SWEEP: chunk {i} ({c.get('files')}) - {ev.get('passed')} of "
        f"{ev.get('tests')} passed in {c.get('seconds')}s on {ev.get('database')}; why: {ev.get('why')}"
    )
    print(f"  command: {ev.get('command')}")
# A SLOW CHUNK'S COST IS PART OF THE NUMBER, NOT A FOOTNOTE TO IT. Printed from the state file's own
# measurement, so a budget can never be reported as a cost.
slow = sorted((int(i), c) for i, c in chunks.items() if c.get("slow"))
for i, c in slow:
    print(
        f"SLOW CHUNK {i} ({c.get('files')}): took {c.get('seconds')}s of its "
        f"{os.environ.get('SLOW_CHUNK_CAP')}s budget, status {c['status']}"
    )
# WHAT THE RUN COST AND WHICH CHUNKS IT WAS. The sweep is 40 minutes and the plan to shorten it has
# been argued about twice with no numbers: a total with no tail says "make it faster" and not where.
# Printed from the state's own seconds - the same measurement the per-chunk record carries - sorted,
# with the share the slowest ten hold, so the next change is aimed at a chunk rather than a guess.
timed = sorted(
    ((float(c.get("seconds") or 0.0), int(i), str(c.get("files") or "")) for i, c in chunks.items()),
    key=lambda row: row[0],
)
timed = [row for row in timed if row[0] > 0]
if timed:
    total_s = sum(row[0] for row in timed)
    slowest = timed[-10:][::-1]
    slow_total = sum(row[0] for row in slowest)
    share = round(100.0 * slow_total / total_s) if total_s > 0 else 0
    print(
        f"COST: {round(total_s)}s measured across {len(timed)} chunk(s); the slowest "
        f"{len(slowest)} hold {round(slow_total)}s of it ({share}%)"
    )
    for seconds, i, files in slowest:
        print(f"  {seconds}s  chunk {i}  {files}")
# THE DENOMINATOR, PRINTED WITH THE POPULATION IT DESCRIBES. "214 of 214 chunks pass" and "215 chunks
# in the plan" were both true of different things and neither sentence said which, so the next reader
# could not tell a complete sweep from a complete sweep of the wrong population. Measured means a chunk
# a run of this sweep actually ran: a killed chunk is not measured, and a chunk measured outside the
# sweep says so on its own line above.
measured = green + red + retryable
print(
    f"PLAN: {state['total']} chunk(s) declared in this plan; {len(chunks)} with a result in this state "
    f"file; {measured} measured by a run of a chunk, {len(external)} measured outside the sweep, "
    f"{len(excluded)} excluded by name - the verdict below counts {green + len(excluded) + len(external)} "
    f"of {state['total']}"
)
print(
    "COMPLETE"
    if green + len(excluded) + len(external) == state["total"]
    else "INCOMPLETE"
)
PYEOF
}
SUMMARY=$(summarise)
# A FAILED PRE-CHECK ENDS THE RUN BEFORE ANY CHUNK SENTENCE IS PRINTED, AND THAT IS THE FIX FOR A RECORD
# THAT CONTRADICTED ITSELF. On 5e2ef4d9 (run 52641915592, 30 Dec 2026) the closing block printed
# "208 green, 16 red, ..., 225 of 225 chunks with a result" AND "the run is INCOMPLETE - a pre-check failed
# before any chunk ran ... nothing is recorded". Both cannot be true of one run, and the first was the more
# misleading of the two: those 225 chunks were the state file's, and a reader had no way to tell which
# sentence described the run in front of them - the same defect as "red: none" printed under "10 red",
# one column over. The pre-check does not stop the loop, so the chunks in the state file here WERE
# measured by this attempt; what the failure takes away is their standing as a verdict, not their
# existence. Say that, and nothing more: a sentence that claims the loop did not run is false on the
# run it was written for (52659367553 measured 228 of 228 and refused only to print a closing line).
#
# The pre-checks are not chunks, so the state file cannot speak for them, and the counts cannot be trusted
# to mean "this run" - so they are printed ATTRIBUTED, under a prefix the recorder cannot read as a
# verdict, and the sentence above them says what the failure took away.
if [ "${LINT_DEFS_OK:-1}" != 1 ] || [ "${HARNESS_CONTRACT_OK:-1}" != 1 ]; then
  # NOTHING IS RECORDED, AND WHAT THE STATE FILE HOLDS IS STILL SAID - WITH ITS PROVENANCE. The first
  # version of this guard printed the sentence and nothing else, which on run 52659367553 hid a sweep
  # that had measured all 228 chunks: the log carried no counts and no red list, the recorder found no
  # closing line, and a step named "Carry the completed verdict back, red or green" reported success over
  # a run with nine red chunks. The two sentences that contradicted each other were "N of N chunks with a
  # result" and "a pre-check failed before any chunk ran"; the fix is not to delete the numbers but to say
  # whose they are. The counts are prefixed so the recorder cannot read them as this run's verdict, and
  # the indented lines below them carry the red chunk names for whoever reads the log.
  echo "api gate: NOTHING IS RECORDED BY THIS RUN - a pre-check failed (see the FAIL above), so the chunks this attempt measured are not a verdict and nothing is written to the record. What this attempt measured, from the state file it wrote:"
  echo "api gate: state file: $(echo "$SUMMARY" | head -1)"
  echo "$SUMMARY" | sed '$d' | tail -n +2 | sed 's/^/  /'
  exit 1
fi
echo "api gate: $(echo "$SUMMARY" | head -1)"
# THE REST OF THE SUMMARY IS PRINTED, NOT JUST THE COUNT. Everything under the first line - the
# exclusions, the chunks measured outside the sweep, each slow chunk's cost, the run's own tail and
# the COMPLETE/INCOMPLETE verdict - was computed into a shell variable and dropped, so the log
# carried a count and the evidence for it lived nowhere a reader could see. A log that cannot show
# why a run is incomplete is the same defect as a gate that reports a verdict without its evidence.
# The verdict line is NOT printed here. The summary's own COMPLETE counts the chunks in the plan it
# was given, so a run of 3 selected chunks prints COMPLETE beside a line saying it is partial - and a
# reader who sees both believes the wrong one. The verdict is printed below, with the full/partial
# context beside it.
# THE RED NAMES REACH THE RECORDER UNINDENTED, WHATEVER THE SWEEP'S LENGTH, AND FROM THE FINAL
# STATE. record_gate_verdict.py anchors at line start and the summary body is printed indented, so a
# completed sweep with ONE red chunk printed "  api gate: 1 chunks are red: 52" and the recorder
# matched nothing: step 9 failed with "the log named none" on run 52676959541 (f6651e3, 30 Dec
# 2026). The nine-red sweep before it could be recorded only because a second, unindented list was
# printed when len(reds) > 1. So the list is printed here, from the state as it stands when the run
# is about to say its verdict - which is also what makes the last-green re-run coherent: that arm
# turns its chunk green after the summary was computed, and a list derived from the final state
# cannot contradict the verdict printed beside it.
print_red_names() {
  "$PY" - "$RESUME_FILE" <<'PYEOF'
import json, sys
state = json.load(open(sys.argv[1]))
reds = sorted(
    int(i) for i, c in state["chunks"].items() if c.get("status") in ("red", "killed")
)
if reds:
    noun = "chunk is" if len(reds) == 1 else "chunks are"

    # THE NAME TRAVELS WITH THE NUMBER, for the reason the summary's copy of this line gives: a verdict
    # that names chunks 146 and 178 and nothing else cannot be acted on by anyone who was not there.
    def _name(i):
        first = (state["chunks"][str(i)].get("first_failure") or "").strip() or "no FAILED line"
        return f"{i} ({first})"

    print(f"api gate: {len(reds)} {noun} red: {', '.join(_name(i) for i in reds)}")
PYEOF
}
{ echo "$SUMMARY" | sed '$d' | tail -n +2 \
  | grep -vE '^api gate: [0-9]+ chunks? (is|are) red:' | sed 's/^/  /'; } || true
if ! echo "$SUMMARY" | grep -qx 'COMPLETE'; then
  echo "api gate: the run is INCOMPLETE (see the lines above for which chunks are missing or red)"
fi
# The pre-checks are decided above, before the counts are printed: a stale harness contract prints FAIL and
# would otherwise leave the run COMPLETE and record the commit as green - a check that reports without
# failing, which is the exact defect this gate exists for.
if [ "$index" -eq 0 ]; then
  echo "api gate: nothing was selected, so there is nothing to call complete; a run of zero chunks is not a proof"
  exit 1
fi
# WHICH CHUNK CARRIES THE LAST-GREEN TEST. It cannot pass before the record is written, and the
# record is written by a run whose every chunk is green, so a fresh commit is red here by
# construction: the run that would write the record is INCOMPLETE because of this test, and the
# record therefore never gets written. That bootstrap never closed, and a celery error in the same
# chunk hid it. Read from the plan rather than hardcoded, so a re-chunked suite keeps working.
LASTGREEN_FILE="tests/test_gate_last_green.py"
LASTGREEN_CHUNK=$(awk -v want="$LASTGREEN_FILE" '{ for (i = 1; i <= NF; i++) if ($i == want) { print NR; exit } }' "$PLAN")
# The run may write the record only when this test is the ONLY thing still red: then every other
# chunk was green in this run, and the record is written from this run's own verdict rather than
# from a belief about an earlier one.
ONLY_LASTGREEN_RED=no
if [ -n "$LASTGREEN_CHUNK" ]; then
  ONLY_LASTGREEN_RED=$("$PY" - "$RESUME_FILE" "$LASTGREEN_CHUNK" "$LASTGREEN_FILE" <<'PYEOF'
import json, sys
state = json.load(open(sys.argv[1]))
chunk_index, test_file = sys.argv[2], sys.argv[3]
reds = [i for i, c in state["chunks"].items() if c.get("status") == "red"]
pending = [i for i, c in state["chunks"].items() if c.get("status") in {"pending", "retryable"}]
chunk = state["chunks"].get(chunk_index, {})
names_it = test_file in (chunk.get("first_failure") or "") or test_file in (chunk.get("output") or "")
print("yes" if reds == [chunk_index] and not pending and names_it else "no")
PYEOF
)
fi
if ! echo "$SUMMARY" | grep -q '^COMPLETE$' && [ "$ONLY_LASTGREEN_RED" != yes ]; then
  echo "api gate: INCOMPLETE - re-run the same command to continue from here; the state file is $RESUME_FILE"
  # Derived from the verdict, not from history. FIRST_FAILURE is set the first time a chunk goes
  # red and is never cleared when that chunk later goes green, so a run whose only remaining red is
  # chunk 53 could print "first failure: chunk 19" - a chunk that passed. A reader chasing that
  # would investigate the wrong thing, and every line the gate prints about itself has to come from
  # the final state or it is a historical fact wearing a current one's clothes.
  "$PY" - "$RESUME_FILE" <<'PYEOF'
import json, sys
state = json.load(open(sys.argv[1]))
reds = sorted(
    (int(index), chunk) for index, chunk in state["chunks"].items()
    if chunk.get("status") in ("red", "killed")
)
if reds:
    index, chunk = reds[0]
    print(f"api gate: first remaining red: chunk {index}: {chunk.get('first_failure') or 'no assertion captured'}")
PYEOF
  print_red_names
  exit 1
fi
# A full green run is the new baseline for the fast subset, so the next fast run measures the
# work since the last proof rather than since the branch diverged.
if [ "$PARTIAL" = 1 ]; then
  echo "api gate: PARTIAL - $index of $index selected chunks pass; this is not a full run, so nothing is recorded as the last green run and the fast subset will not treat it as one"
  exit 0
fi
# THE RECORD IS WRITTEN BY THE RUN IT CERTIFIES, and then the check that reads it is re-run against
# it. A reader who assumes the record predates the run would be wrong, so the record says so itself
# under its first line. The first line is the commit and nothing else: the test reads head -1, and
# the notes below it are not part of the sha. Written in one redirect so there is still exactly one
# line of this script that writes the record.
# THE CERTIFIED TREE IS THE TREE THE RECORD NAMES, and a certificate is a claim about a commit. A run
# over a worktree carrying changes that HEAD does not have would put HEAD's sha on a tree nobody can
# fetch - the one kind of error that survives into a release, because everything downstream would be
# green for the wrong reason. So the worktree is checked here, and a dirty one is refused rather than
# certified. The record file itself is excluded: the run is about to write it, and a previous run
# leaving it modified is not a dirty tree in the sense that matters.
RECORD_REL="apps/api/scripts/gate-api-last-green.txt"
GATE_DIRTY="$(git -C "$REPO" status --porcelain --untracked-files=normal 2>/dev/null | grep -vF "$RECORD_REL" || true)"
if [ -n "$GATE_DIRTY" ]; then
  echo "api gate: this worktree is not the commit the record would name. Not in HEAD:"
  printf '%s\n' "$GATE_DIRTY" | sed -n '1,20p'
  echo "api gate: INCOMPLETE - a certificate is a claim about a commit, and this tree carries changes that commit does not have; nothing is recorded"
  exit 1
fi
# What the new certificate would add coverage for: everything between the commit the record names now
# and HEAD. Printed rather than judged - the rule above says how to read it, and a reader who wants
# to know whether the gap is confined to the record file has the list in front of them.
RECORD_NOW="$(head -1 "$REPO/apps/api/scripts/gate-api-last-green.txt" 2>/dev/null | tr -d '[:space:]')"
HEAD_NOW="$(git -C "$REPO" rev-parse HEAD)"
if [ -n "$RECORD_NOW" ] && [ "$RECORD_NOW" != "$HEAD_NOW" ]; then
  echo "api gate: the record names $RECORD_NOW and this run certifies ${HEAD_NOW:0:12}; the paths in between:"
  GATE_GAP="$(git -C "$REPO" diff --name-only "$RECORD_NOW".."$HEAD_NOW" 2>/dev/null || true)"
  if [ -n "$GATE_GAP" ]; then
    printf '%s\n' "$GATE_GAP" | sed -n '1,20p'
  else
    echo "  (no diff could be computed - the recorded commit is not in this history)"
  fi
fi
# The slow chunk's cost goes into the record, not only into the log: a certificate that says "every
# chunk green" and does not say that one of them costs a hundred seconds is a certificate a reader
# cannot budget against.
SLOW_NOTE=$(SLOW_CHUNK_CAP="$SLOW_CHUNK_CAP" "$PY" - "$RESUME_FILE" <<'PYEOF'
import json, os, sys
state = json.load(open(sys.argv[1]))
rows = sorted((int(i), c) for i, c in state["chunks"].items() if c.get("slow"))
batches = state.get("batches")
parts = []
for i, c in rows:
    if c["status"] == "measured_externally":
        ev = c.get("external") or {}
        parts.append(
            f"chunk {i} ({c.get('files')}) was MEASURED OUTSIDE THE SWEEP: {ev.get('passed')} of "
            f"{ev.get('tests')} passed in {c.get('seconds')}s on {ev.get('database')}, because "
            f"{ev.get('why')} - command: {ev.get('command')}"
        )
    else:
        parts.append(
            f"chunk {i} ({c.get('files')}) took {c.get('seconds')}s of its "
            f"{os.environ.get('SLOW_CHUNK_CAP')}s budget and was {c['status']}"
        )
print("; ".join(parts) if parts else "no chunk in this run was marked slow")
print(f"this sweep ran in {batches or 1} batch(es) on one tree and one cluster")
PYEOF
)
RECORD_BEFORE="$(mktemp)"
if [ -f "$REPO/apps/api/scripts/gate-api-last-green.txt" ]; then
  cp "$REPO/apps/api/scripts/gate-api-last-green.txt" "$RECORD_BEFORE"
fi
{
  git -C "$REPO" rev-parse HEAD
  printf '%s\n' \
    "# Recorded by the run that certified this commit, at $(date -u +%Y-%m-%dT%H:%M:%SZ)." \
    "# Every other chunk was green in that run, and this record test was re-run against this file immediately after it was written - so the record is written BY the run it certifies, not before it." \
    "# The first line is the commit and nothing else. The notes below it are not part of the sha; a reader that takes the whole file as a sha is reading prose as a commit." \
    "# Slow and external chunks, measured rather than excluded: $SLOW_NOTE"
} > "$REPO/apps/api/scripts/gate-api-last-green.txt"
echo "api gate: recorded $(git -C "$REPO" rev-parse --short HEAD) as the last full green run"
# Writing a file is not proving it parses. The check that reads this record is a test in this
# suite, so it is re-run here, and a record the test rejects is put back the way it was.
if ! "$PY" -m pytest "$LASTGREEN_FILE" -q --tb=line -rf > "$WORK/last-green-recheck.log" 2>&1; then
  if [ -s "$RECORD_BEFORE" ]; then
    cp "$RECORD_BEFORE" "$REPO/apps/api/scripts/gate-api-last-green.txt"
  else
    rm -f "$REPO/apps/api/scripts/gate-api-last-green.txt"
  fi
  echo "api gate: INCOMPLETE - the record was written for this commit and the record test rejected it; the previous record was restored"
  tail -20 "$WORK/last-green-recheck.log"
  # AND THE RED CHUNK IS STILL NAMED. This exit skips the INCOMPLETE branch above, so without this
  # line the log would carry "1 red" and no list of which chunk - the shape that made a completed
  # sweep unrecordable on run 52676959541. A run that ends red names its reds however it ends.
  print_red_names
  exit 1
fi
rm -f "$RECORD_BEFORE"
if [ "$ONLY_LASTGREEN_RED" = yes ]; then
  # The chunk was red because the record did not yet name this commit. It does now, and the test
  # has just passed against it, so the chunk's verdict is green - recorded as a re-run, not erased.
  "$PY" - "$RESUME_FILE" "$LASTGREEN_CHUNK" "$WORK/last-green-recheck.log" <<'PYEOF'
import json, os, sys
path, index, log = sys.argv[1], sys.argv[2], sys.argv[3]
state = json.load(open(path))
chunk = state["chunks"][index]
history = list(chunk.get("history") or [])
history.append(
    {
        "attempt": len(history) + 1,
        "status": "green",
        "exit": 0,
        "first_failure": "",
        "recheck": f"re-run after the record was written for this commit; passed ({log})",
    }
)
chunk["status"] = "green"
chunk["attempts"] = len(history)
chunk["first_failure"] = ""
chunk["history"] = history
chunk["recheck"] = f"re-run after the record was written for this commit; passed ({log})"
tmp = path + ".tmp"
with open(tmp, "w") as fh:
    json.dump(state, fh, indent=1, sort_keys=True)
os.replace(tmp, path)
PYEOF
  echo "api gate: chunk $LASTGREEN_CHUNK re-run against the record this run wrote: green"
  # THE SUMMARY WAS COMPUTED BEFORE THAT RE-RUN TURNED THE CHUNK GREEN, so it still says "1 red" and
  # the recorder would read a red verdict beside a COMPLETE line. Recomposed from the state as it
  # stands now, and printed here: the last summary line in the log is the run's verdict.
  SUMMARY=$(summarise)
  echo "api gate: $(echo "$SUMMARY" | head -1)"
fi
print_red_names
# ALWAYS, INCLUDING ZERO. A field that appears only when it is non-zero is a field a reader has to
# know to look for, and the recorder refuses to write a verdict whose sweep did not say the number.
# Printing it every time is what makes "skipped: 0" a measurement rather than a default.
skipped_total=$(echo "$SUMMARY" | head -1 | sed -n 's/.*, \([0-9][0-9]*\) skipped,.*/\1/p')
echo "api gate: COMPLETE - $index of $index chunks pass, ${skipped_total:-unknown} skipped"
