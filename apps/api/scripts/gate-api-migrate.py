"""Migrate the gate's own database from THIS checkout, or refuse.

Same guard as reset-test-db.sh: if pharmaos_api or the migrations resolve outside
the repo the gate was started from, the database would be migrated by another
copy of the product and the result would describe that copy, not this tree.
"""
import sys
from pathlib import Path

import pharmaos_api
from pharmaos_api.migrations_runner import default_migrations_dir, run_migrations

dsn, repo = sys.argv[1], Path(sys.argv[2]).resolve()
module = Path(pharmaos_api.__file__).resolve()
if repo not in module.parents:
    sys.exit(f"refusing: pharmaos_api resolved to {module}, outside {repo}")
migrations_dir = default_migrations_dir().resolve()
if migrations_dir != (repo / "supabase" / "migrations").resolve():
    sys.exit(f"refusing: migrations dir is {migrations_dir}")
on_disk = len(sorted(migrations_dir.glob("*.sql")))
out = run_migrations(dsn)
applied, skipped = out.get("applied", []), out.get("skipped", [])
print(f"applied {len(applied)}, skipped {len(skipped)}, on disk {on_disk}")
if len(applied) + len(skipped) != on_disk:
    sys.exit("refusing: the count does not account for every migration on disk")
