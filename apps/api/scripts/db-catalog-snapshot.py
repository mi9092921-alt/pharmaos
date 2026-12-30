#!/usr/bin/env python3
"""Compare what a database is, object by object, before and after a restore.

The comparison itself lives in pharmaos_api.services.catalog_snapshot, which is also
what tests/test_restore_catalog_fidelity.py runs, so the check an operator runs by
hand and the check the suite runs are the same check.

Usage:
  db-catalog-snapshot.py <dsn> source.json
  db-catalog-snapshot.py <dsn> restored.json
  db-catalog-snapshot.py --compare source.json restored.json [--verbose]

Exit status: 0 when the two catalogs agree, 1 when anything differs (each difference
named with its category and key), 2 when a snapshot could not be taken.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pharmaos_api.services.catalog_snapshot import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
