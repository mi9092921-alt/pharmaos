#!/usr/bin/env python
"""Record the chunks that were measured OUTSIDE the sweep, with their evidence, in the gate's state.

WHY THIS EXISTS. One test file costs 106 seconds on a database rebuilt from zero, and this harness
pays a cold setup per gate invocation (scratch cluster, 131-table migration, locale and arabic
checks) under a 119-second call ceiling. The file is not unmeasurable - it passes 45 of 45 in 106
seconds - it just cannot be measured inside a chunk of that sweep.

The wrong answer is to drop it from the plan: then the plan accounts for 191 chunks and the
certificate cannot say that no chunk is unmeasured. The right answer is a row that carries its own
result and its own cause, in a file that is committed beside the gate, so the evidence travels with
the sha it describes and shows up in a diff when someone changes it.

AND AN UNMEASURED CHUNK MUST NOT BE ABLE TO LOOK MEASURED. A record without tests, passed, seconds,
command and why is refused here rather than recorded, and a record that names a chunk the plan does
not contain is refused too - the same rule as every other check this week: the population has to
contain the subject.

Usage:
    gate-external-chunks.py --plan PLAN --state STATE --external JSON [--record]
Exit 0 when every record is complete and every one names a chunk in the plan. Without --record it
only validates and prints what it would record.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REQUIRED = ("tests", "passed", "seconds", "command", "why", "database")


def _fail(message: str) -> int:
    print(f"FAIL  api gate: {message}")
    return 2


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True, help="the gate's plan file, one chunk per line")
    ap.add_argument("--state", required=True, help="the gate's resume/state file")
    ap.add_argument("--external", required=True, help="the committed evidence file")
    ap.add_argument("--record", action="store_true", help="write the rows into the state file")
    args = ap.parse_args()

    plan = [
        line.split()
        for line in Path(args.plan).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    raw = json.loads(Path(args.external).read_text(encoding="utf-8"))
    records = raw.get("chunks") or []
    if not records:
        print("api gate: no chunk was measured outside the sweep")
        return 0

    problems: list[str] = []
    for record in records:
        files = record.get("files") or []
        if not files:
            problems.append("a record names no files, so it cannot be matched to a chunk")
            continue
        missing = [field for field in REQUIRED if not record.get(field)]
        if missing:
            problems.append(f"{', '.join(files)}: missing {', '.join(missing)}")
            continue
        if int(record["passed"]) != int(record["tests"]):
            problems.append(
                f"{', '.join(files)}: {record['passed']} of {record['tests']} passed, and a chunk "
                "measured outside the sweep is only recorded when every test in it passed"
            )
            continue
        if files not in plan:
            problems.append(
                f"{', '.join(files)}: no chunk in this plan is exactly {files}, so this record "
                "describes a population the sweep does not have"
            )
    if problems:
        print("FAIL  api gate: the external-measurement file cannot be recorded as it stands:")
        for problem in problems:
            print(f"  {problem}")
        return 2

    state = json.loads(Path(args.state).read_text(encoding="utf-8"))
    for record in records:
        index = str(plan.index(list(record["files"])) + 1)
        state["chunks"][index] = {
            "status": "measured_externally",
            "exit": None,
            "attempts": 1,
            "first_failure": None,
            "output": None,
            "history": [],
            "milliseconds": int(round(float(record["seconds"]) * 1000)),
            "seconds": float(record["seconds"]),
            "files": " ".join(record["files"]),
            "slow": True,
            "external": {
                "tests": int(record["tests"]),
                "passed": int(record["passed"]),
                "database": record["database"],
                "command": record["command"],
                "why": record["why"],
            },
        }
        print(
            f"api gate: chunk {index} ({' '.join(record['files'])}) was measured OUTSIDE the "
            f"sweep - {record['passed']} of {record['tests']} passed in {record['seconds']}s; "
            f"why: {record['why']}"
        )
    if args.record:
        tmp = args.state + ".tmp"
        Path(tmp).write_text(json.dumps(state, indent=1, sort_keys=True), encoding="utf-8")
        Path(tmp).replace(args.state)
        print(f"api gate: recorded {len(records)} external chunk(s) in {args.state}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
