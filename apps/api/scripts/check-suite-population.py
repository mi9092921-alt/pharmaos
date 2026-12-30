#!/usr/bin/env python3
"""Fail when the manifest's files and the tree's test files are not the same set.

Why this exists: `tests/suite-manifest.json` is the membership of the suite runner
(`scripts/run-suite-manifest.sh`) and the index every measurement is recorded
against (`scripts/measure-suite.py`). Nothing compared it to the tree, so it
drifted - 57 test files on disk were not in it - and every aggregate produced
through the harness was an aggregate over the manifest's population. A suite that
stops running is silent by construction: nothing is red, because the thing that
would go red is the file that is no longer run.

This job asserts the population and NOTHING ELSE. It does not run pytest, it does
not need a database, and it does not check a count, a threshold or a badge - a
gate that also checks something else can pass for the wrong reason.

Exit 0 when the two sets are identical; exit 1 with both lists otherwise.

THE POPULATION, stated so it can be checked rather than agreed with: every file
matching `test_*.py` anywhere under `tests/`, walked recursively. Two reasons, both
measured. The manifest itself is built recursively - its entries carry
`licensing/...` paths - so a top-level population would report 31 real files as "in
the manifest, not on disk", and the way that gets silenced is somebody widening a
glob. And the harness runs whatever the manifest names, wherever it lives, so the
population the gate guards is the one the harness can actually run.

At f2dc1fc5 and at 3e4d99d that population is 370 files against a manifest of 307.
The counts are printed on every run - disk, listed, missing, stale - so a reader
never has to trust a verdict without its denominators.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

TESTS = Path(__file__).resolve().parent.parent / "tests"
MANIFEST = TESTS / "suite-manifest.json"


def manifest_files() -> set[str]:
    """Every test file the manifest names, as a path relative to tests/."""
    raw = json.loads(MANIFEST.read_text("utf-8"))
    # THE FILE LIST, READ AS A FILE LIST. This used to walk every string in the
    # document, so any metadata a writer put at the top level - `packed_by:
    # measured-time`, the measurements path - was counted as a test file. The
    # manifest says which key is the population; this reads that key and nothing else,
    # and falls back to the old walk only for a document that predates it.
    if isinstance(raw, dict) and isinstance(raw.get("files"), list):
        return {str(name).split("::")[0] for name in raw["files"]}
    found: set[str] = set()

    def walk(node: object) -> None:
        if isinstance(node, str):
            found.add(node.split("::")[0])
        elif isinstance(node, dict):
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(raw)
    return found


def tracked_files() -> set[str]:
    """Every test file GIT TRACKS under tests/, as a path relative to tests/.

    GIT, NOT A WALK. A walk is a guess about what is there, and it was wrong twice
    tonight: the first glob was flat and missed 31 nested files, and a walk of the
    directory cannot tell a file that is tracked from a file that is a leftover. What
    the harness runs is what the manifest names, and what ships is what git tracks, so
    the population the gate compares against is git's list - the only one that cannot
    miss a tracked file and cannot invent an untracked one. A gate whose population is
    a walk is a gate that agrees with itself.
    """
    # NOT ["/usr/bin/env", "git", ...]: /usr/bin/env does not exist on Windows, so the guard
    # this test holds to the writer could not run there at all - FileNotFoundError, not a
    # population. git is resolved from PATH on both platforms, which is what the prefix was
    # there to do.
    out = subprocess.run(
        ["git", "ls-files", "--", "tests"],
        cwd=TESTS.parent,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    names: set[str] = set()
    for line in out.splitlines():
        if not line.startswith("tests/"):
            continue
        rel = line[len("tests/") :]
        if rel.rsplit("/", 1)[-1].startswith("test_") and rel.endswith(".py"):
            names.add(rel)
    return names


def duplicate_files() -> list[str]:
    """Names the manifest lists more than once.

    A file named twice is a file the runner can run twice, and a suite that runs a test
    twice reports a count nobody can compare to anything. The manifest is a set; this
    asserts it is one.
    """
    raw = json.loads(MANIFEST.read_text("utf-8"))
    names = [str(name).split("::")[0] for name in raw.get("files", [])]
    seen: set[str] = set()
    dupes: set[str] = set()
    for name in names:
        (dupes if name in seen else seen).add(name)
    return sorted(dupes)


def main() -> int:
    if not MANIFEST.exists():
        print(f"FAIL: no manifest at {MANIFEST}", file=sys.stderr)
        return 1
    listed = manifest_files()
    on_disk = tracked_files()
    dupes = duplicate_files()
    missing = sorted(on_disk - listed)
    stale = sorted(listed - on_disk)
    if dupes:
        print(
            f"FAIL: {len(dupes)} test file(s) named more than once in the manifest.",
            file=sys.stderr,
        )
        for name in dupes:
            print(f"  listed twice: {name}", file=sys.stderr)
        return 1
    if not missing and not stale:
        print(f"OK: the manifest and git name the same {len(on_disk)} test files")
        return 0
    print(
        f"FAIL: {len(on_disk)} test files tracked by git, {len(listed)} in the manifest.",
        file=sys.stderr,
    )
    for name in missing:
        print(f"  on disk, not in the manifest: {name}", file=sys.stderr)
    for name in stale:
        print(f"  in the manifest, not on disk: {name}", file=sys.stderr)
    print(
        "Add each missing file to tests/suite-manifest.json by hand, in the chunk that holds "
        "files of similar cost. `run-suite-manifest.sh --write` refuses (exit 78) rather "
        "than partition from a file count, and there is no measurement mode to ask for.",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
