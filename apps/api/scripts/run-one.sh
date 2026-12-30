#!/usr/bin/env bash
# Run one test file (or a single node id) alone, from a known database.
#
# Why this exists: the suite shares one QA database (TEST_DATABASE_URL). Earlier
# runs leave state behind - a probe migration left applied made
# tests/test_wave1_upgrade_gate.py fail three tests with "DID NOT RAISE", which
# read as a product failure and cost two false alarms. A file that has to be run
# on its own (because it exceeds the per-file timeout, or because it failed in a
# batch) therefore rebuilds the database first, always.
#
# Usage:  apps/api/scripts/run-one.sh tests/test_catalog_io.py
#         apps/api/scripts/run-one.sh tests/test_wave1_upgrade_gate.py::test_x
#
# Requires TEST_DATABASE_URL to name the isolated QA database, exactly as the
# suite does; the rebuild script refuses any other name.
set -u

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
db_name="${PHARMAOS_QA_DB:-pharmaos_qa_utf8}"

if [ -z "${TEST_DATABASE_URL:-}" ]; then
    echo "TEST_DATABASE_URL is not set; source the environment first (see apps/api/README.md)." >&2
    exit 2
fi

echo "rebuilding ${db_name} so this run starts from a known database"
if ! bash "${repo_root}/packages/db/scripts/rebuild-qa-db.sh" "${db_name}"; then
    echo "rebuild failed; refusing to run tests against an unknown database" >&2
    exit 1
fi

cd "${repo_root}/apps/api" || exit 1
exec python -m pytest "$@" -q -p no:cacheprovider
