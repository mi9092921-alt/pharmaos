#!/usr/bin/env bash
# Provision the PostgreSQL the API gate needs, or say exactly what is missing.
#
# Why this exists: the gate image is not defined anywhere in this tree. `gate-api.sh`
# expects a PostgreSQL 17 with ICU at /tmp/pgb17/bin, and the QA machine has one
# because somebody built it there by hand. On 2026-12-16 that showed up as four red
# restore tests and six red backup tests whose reasons had nothing to do with the code:
# the PostgreSQL build had no ICU, and the system pg_dump was 14 against a 17 server.
#
# The gate needs ONE build that is:
#   * PostgreSQL 17 or newer,
#   * compiled --with-icu, with the ICU library carrying ar-EG (initdb
#     --locale-provider=icu --icu-locale=ar-EG is the product's own contract),
#   * shipped with client tools of the same major (pg_dump refuses a newer server).
# Plus the `cloud` extra (celery, redis) so the nightly backup task can be executed
# instead of read.
#
# Two ways, because the runner is not always root:
#   provision-gate-postgres.sh apt     [PREFIX]   # root: apt-get install postgresql-17
#   provision-gate-postgres.sh extract [PREFIX]   # no root: fetch the .debs, unpack them
#
# `extract` produces a build that runs only where the distribution's ICU is installed
# (Ubuntu 22.04: libicu70) and where the PostgreSQL data files can be found relative to
# the binaries - a Debian package is not relocatable, so on a machine where
# /usr/share/postgresql/17 does not exist, initdb will refuse. It is a stopgap for a
# container without root, not a substitute for installing the package in the image.
#
# Usage:
#   apps/api/scripts/provision-gate-postgres.sh extract /tmp/pgb17
#   PG_BIN_DIR=/tmp/pgb17/bin tests/test_gate_environment.py   # then prove it
#
set -uo pipefail

MODE="${1:-}"
PREFIX="${2:-/tmp/pgb17}"
SUITE="jammy-pgdg"
BASE="https://apt.postgresql.org/pub/repos/apt"

usage() {
    sed -n '2,32p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
    exit 2
}

[ -z "$MODE" ] && usage

case "$MODE" in
    apt)
        command -v apt-get >/dev/null || { echo "FAIL: apt-get not found; use 'extract'"; exit 1; }
        apt-get update -qq || { echo "FAIL: apt-get update"; exit 1; }
        # One command, one build: the server package pulls the client of the same major.
        DEBIAN_FRONTEND=noninteractive apt-get install -y -qq postgresql-17 postgresql-client-17 \
            || { echo "FAIL: apt-get install postgresql-17"; exit 1; }
        BIN_DIR="/usr/lib/postgresql/17/bin"
        ;;
    extract)
        command -v dpkg-deb >/dev/null || { echo "FAIL: dpkg-deb not found; use 'apt'"; exit 1; }
        work="$(mktemp -d)"
        index="$(mktemp)"
        curl -fsSL "$BASE/dists/$SUITE/main/binary-amd64/Packages.gz" | gunzip >"$index" \
            || { echo "FAIL: cannot fetch the package index from $BASE"; exit 1; }
        for pkg in postgresql-17 postgresql-client-17; do
            path="$(awk -v p="$pkg" '$1=="Package:" && $2==p {found=1} found && $1=="Filename:" {print $2; exit}' "$index")"
            [ -n "$path" ] || { echo "FAIL: $pkg is not in the $SUITE index"; exit 1; }
            curl -fsSL -o "$work/$pkg.deb" "$BASE/$path" || { echo "FAIL: cannot fetch $pkg"; exit 1; }
            dpkg-deb -x "$work/$pkg.deb" "$work/root" || { echo "FAIL: cannot unpack $pkg"; exit 1; }
        done
        rm -rf "$PREFIX"
        mkdir -p "$PREFIX"
        # Real files in bin/ (a symlink would make initdb look for its data files beside
        # the symlink's target), and share/ and lib/ where the binaries expect them.
        cp -L "$work/root/usr/lib/postgresql/17/bin" -r "$PREFIX/bin"
        ln -sfn "$work/root/usr/share/postgresql/17" "$PREFIX/share"
        ln -sfn "$work/root/usr/lib/postgresql/17/lib" "$PREFIX/lib"
        BIN_DIR="$PREFIX/bin"
        ;;
    *)
        usage
        ;;
esac

echo "postgres: $("$BIN_DIR/postgres" --version 2>&1)"
echo "pg_dump:  $("$BIN_DIR/pg_dump" --version 2>&1)"
echo "bin dir:  $BIN_DIR"
echo
echo "Next, and this is the part that has to be green before the gate means anything:"
echo "  export PG_BIN_DIR=$BIN_DIR"
echo "  export LD_LIBRARY_PATH=$(dirname "$BIN_DIR")/lib:\${LD_LIBRARY_PATH:-}"
echo "  python -m pytest apps/api/tests/test_gate_environment.py"
echo "  pip install -e 'apps/api[cloud]'   # celery + redis, for the nightly task"
