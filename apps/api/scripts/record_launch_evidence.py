"""The producer: run a part's proofs and write the evidence file the launch gate reads.

WHY A PROGRAM AND NOT A TEMPLATE. The gate's whole value is that a row cannot read green
without evidence. A hand-written evidence file destroys that in one keystroke: the gate would be
reading a claim about a run rather than the run. So the file is produced by executing the proofs,
and it carries what makes it checkable:

    part, measured_at          from pytest's own junit, not from this script's clock
    command                    the exact argv that ran
    passed / failed            read out of the junit, never typed
    junit_sha256               the hash of the junit file left beside it
    git_sha, pytest_version    which tree, which instrument

The gate re-reads the junit, re-derives the passed list and compares the hash, so an edited
evidence file stops matching the run it names. The limit is stated rather than implied: this
proves the file is the one a run produced in this tree at this sha. It cannot prove the run was
honest, and nothing that runs on the same machine can.

A FAILED RUN IS NOT A SILENT ONE. If any proof fails, the evidence file is still written - with
the failures in it, which the gate turns RED - and the exit code is non-zero. Writing nothing on
failure would leave yesterday's green file standing, which is the worst of the three options.

    python3 apps/api/scripts/record_launch_evidence.py --part 3
    python3 apps/api/scripts/record_launch_evidence.py --part 2 --part 5
    python3 apps/api/scripts/record_launch_evidence.py --list     # what is runnable today

Needs a database only for the parts whose proofs need one (they are the same tests that always
did); the script itself is stdlib and imports the gate's map so the two cannot drift.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import launch_gate as gate  # noqa: E402 - a sibling script, not an installed package

API_DIR = gate.REPO / "apps" / "api"


def _pytest_version() -> str:
    try:
        out = subprocess.run(
            [sys.executable, "-m", "pytest", "--version"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:  # pragma: no cover - a box without pytest
        return "unknown"
    return out.stdout.strip() or "unknown"


def _git_sha() -> str:
    out = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=gate.REPO, capture_output=True, text=True, check=False
    )
    return out.stdout.strip() or "unknown"


def _read_junit(path: Path) -> tuple[list[str], list[str], str]:
    """(passed, failed, measured_at) out of pytest's own file - never out of this script."""
    tree = ET.parse(path)
    # THE TIMESTAMP IS ON THE INNER <testsuite>. The root is <testsuites>, which carries none, so
    # reading it from the root wrote an empty string into every evidence file in the tree and
    # nothing noticed because nothing read the field.
    root = tree.getroot()
    inner = None if root.tag == "testsuite" else root.find("testsuite")
    suite = root if inner is None else inner
    passed: list[str] = []
    failed: list[str] = []
    for case in tree.iter("testcase"):
        name = case.get("name") or ""
        if case.find("failure") is not None or case.find("error") is not None:
            failed.append(name)
        elif case.find("skipped") is None:
            passed.append(name)
    return sorted(passed), sorted(failed), (suite.get("timestamp") or "")


def record(part: str, *, evidence_dir: Path, extra_pytest_args: list[str] | None = None) -> int:
    """Run the part's proofs and write its evidence file. Returns the run's exit code."""
    proofs = gate.PROOFS.get(part)
    if not proofs:
        raise SystemExit(
            f"record_launch_evidence: no proofs are defined for part {part}. "
            "Nothing was run, so nothing is written - an empty evidence file would read as a "
            "measurement that happened."
        )

    evidence_dir.mkdir(parents=True, exist_ok=True)
    junit = gate.junit_path(evidence_dir, part)
    junit.unlink(missing_ok=True)

    argv = [sys.executable, "-m", "pytest", *proofs, f"--junitxml={junit}", "-q"]
    if extra_pytest_args:
        argv.extend(extra_pytest_args)
    printable = " ".join(["python -m pytest", *proofs, f"--junitxml={junit}", "-q"])
    print(f"[part {part}] {printable}", flush=True)
    completed = subprocess.run(argv, cwd=API_DIR, check=False, env=os.environ.copy())

    if not junit.is_file():
        # pytest could not even write its report: a collection error, a missing dependency, a
        # database that refused the session. Nothing is claimed, and yesterday's file is gone.
        (evidence_dir / f"part-{part}.json").unlink(missing_ok=True)
        print(f"[part {part}] no junit was written: nothing is measured", flush=True)
        return completed.returncode or 1

    passed, failed, measured_at = _read_junit(junit)
    payload = {
        "part": part,
        "measured_at": measured_at,
        "kind": "test-run",
        "command": printable,
        "git_sha": _git_sha(),
        "pytest_version": _pytest_version(),
        "junit": junit.name,
        "junit_sha256": hashlib.sha256(junit.read_bytes()).hexdigest(),
        "passed": passed,
        "failed": failed,
        "source": (
            f"{printable} — {len(passed)} passed, {len(failed)} failed, "
            f"{measured_at or 'no timestamp'} (git {_git_sha()[:12]})"
        ),
    }
    (evidence_dir / f"part-{part}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    verdict = "RED (failures recorded)" if failed else "written"
    print(f"[part {part}] evidence {verdict}: {len(passed)} passed, {len(failed)} failed")
    return completed.returncode


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Produce launch evidence from a real run.")
    parser.add_argument("--part", action="append", default=[])
    parser.add_argument("--evidence-dir", default=str(gate.EVIDENCE_DIR))
    parser.add_argument("--list", action="store_true", help="which parts have runnable proofs")
    parser.add_argument("--pytest-arg", action="append", default=[], help="passed through to pytest")
    args = parser.parse_args(argv)

    if args.list:
        for part in sorted(gate.PROOFS):
            print(f"part {part}: {', '.join(gate.PROOFS[part])}")
        missing = sorted(set(gate.BINDINGS) - set(gate.PROOFS))
        if missing:
            print(f"bound but with no proofs to run: {', '.join(missing)}")
        return 0

    if not args.part:
        parser.error("name at least one --part, or pass --list")

    worst = 0
    for part in args.part:
        worst = max(worst, record(part, evidence_dir=Path(args.evidence_dir),
                                  extra_pytest_args=args.pytest_arg))
    return worst


if __name__ == "__main__":  # pragma: no cover - the CLI itself
    raise SystemExit(main())
