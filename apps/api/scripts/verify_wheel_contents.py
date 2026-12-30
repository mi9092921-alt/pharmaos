#!/usr/bin/env python
"""Prove the built wheel carries the breached-password list (F-08).

The API installs editable in CI, so a test that reads the list from the source
tree proves nothing about what a pharmacy device gets: if the wheel is missing
`security/data/common_passwords.txt`, `common_passwords()` falls back to its small
core set and the policy quietly weakens. That is a security regression no test in
the tree can see, so it is checked on the artifact itself.

Usage: python scripts/verify_wheel_contents.py dist/pharmaos_api-*.whl
"""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path

MEMBER = "pharmaos_api/security/data/common_passwords.txt"
MIN_ENTRIES = 9000


def main(wheel: Path) -> int:
    if not wheel.is_file():
        print(f"FAIL: no wheel at {wheel}", file=sys.stderr)
        return 1
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        if MEMBER not in names:
            print(
                f"FAIL: {wheel.name} does not contain {MEMBER} — the policy would "
                "fall back to the core list on a real device",
                file=sys.stderr,
            )
            return 1
        record_name = next((n for n in names if n.endswith(".dist-info/RECORD")), None)
        if record_name is None:
            print(f"FAIL: {wheel.name} has no RECORD", file=sys.stderr)
            return 1
        record = archive.read(record_name).decode("utf-8", errors="replace")
        if MEMBER not in record:
            # In the zip but not installed: present-but-not-shipped is the same
            # failure as absent, so it is not accepted.
            print(f"FAIL: {MEMBER} is not in RECORD, so it is not installed", file=sys.stderr)
            return 1
        entries = {
            line.strip().casefold()
            for line in archive.read(MEMBER).decode("utf-8", errors="replace").splitlines()
            if line.strip()
        }
    if len(entries) < MIN_ENTRIES:
        print(
            f"FAIL: {MEMBER} has {len(entries)} entries, expected >= {MIN_ENTRIES}",
            file=sys.stderr,
        )
        return 1
    print(f"OK: {wheel.name} ships {len(entries)} common passwords in {MEMBER}")
    return 0


if __name__ == "__main__":
    args = sys.argv[1:]
    if len(args) != 1:
        print(__doc__, file=sys.stderr)
        raise SystemExit(2)
    raise SystemExit(main(Path(args[0])))
