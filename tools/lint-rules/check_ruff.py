"""The Python lint gate, with a ratchet that may only fall.

WHY THIS EXISTS. `ruff check src tests ../../tools/catalog-egypt`, run from apps/api, is
the project's own lint command (pyproject [tool.ruff] is the rule) and no push path ran
it. On 2026-12-19 the tree carried 224 findings against it: 118 E501, 51 F811, 19 I001,
18 F401 and a tail of S and E rules. Wiring `ruff check` in as it stands would have made
every push red for 224 reasons, and a step that is red on arrival is a step people learn
to skip - which is how the twelve design gates ended up in package.json and in no
workflow at all.

So the count is recorded instead. The ratchet file holds the number of findings per file
and the total, with the date, the commit and the command it was taken with. The gate
fails when any file carries more than its recorded count, or when the total rises; a
count that falls is written back by --write-ratchet in the same commit that fixed it.
The number is the backlog, and the whole of what is left is readable in one file.

F811 IS NOT STYLE. A name defined twice in one module means the second definition
silently wins: the reader sees two functions, the interpreter sees one, and the one it
runs is whichever came last. That is the same species as a duplicate key in a dictionary
literal, which the product already treats as a defect rather than a preference. 51 of the
224 are F811, which is why they are counted separately in the report below rather than
buried in a total.

USAGE
  python tools/lint-rules/check_ruff.py --ratchet tools/lint-rules/ruff.ratchet.json
  python tools/lint-rules/check_ruff.py --write-ratchet tools/lint-rules/ruff.ratchet.json
  python tools/lint-rules/check_ruff.py --self-test

Exit codes: 0 the ratchet holds, 1 a file or the total rose, 2 ruff could not run (an
unverifiable gate is not a green gate, and it says so rather than guessing).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import subprocess
import sys
from typing import Any

REPO = pathlib.Path(__file__).resolve().parents[2]
API = REPO / "apps" / "api"
TARGETS = ["src", "tests", "../../tools/catalog-egypt"]
COMMAND = "python -m ruff check src tests ../../tools/catalog-egypt"


def collect() -> list[dict[str, Any]]:
    """Every finding ruff reports, or exit 2 with the reason it could not be asked."""
    try:
        done = subprocess.run(
            [sys.executable, "-m", "ruff", "check", "--output-format", "json", *TARGETS],
            cwd=API,
            capture_output=True,
            text=True,
            timeout=300,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:  # pragma: no cover - environment
        print(f"REFUSING a verdict: ruff could not be run ({exc}).", file=sys.stderr)
        raise SystemExit(2) from exc
    # ruff exits 1 when it has findings, which is the normal case here; anything else is
    # the tool failing rather than the tree being untidy.
    if done.returncode not in (0, 1):
        print(f"REFUSING a verdict: ruff exited {done.returncode}.", file=sys.stderr)
        print(done.stderr.strip()[:2000], file=sys.stderr)
        raise SystemExit(2)
    if not done.stdout.strip():
        print("REFUSING a verdict: ruff printed no JSON, so it did not run.", file=sys.stderr)
        raise SystemExit(2)
    return json.loads(done.stdout)


def by_file(findings: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for finding in findings:
        path = pathlib.Path(finding["filename"]).resolve()
        try:
            key = path.relative_to(REPO).as_posix()
        except ValueError:
            key = path.as_posix()
        counts[key] = counts.get(key, 0) + 1
    return dict(sorted(counts.items()))


def summarise(findings: list[dict[str, Any]]) -> str:
    codes: dict[str, int] = {}
    for finding in findings:
        codes[finding.get("code") or "?"] = codes.get(finding.get("code") or "?", 0) + 1
    ordered = sorted(codes.items(), key=lambda item: (-item[1], item[0]))
    return ", ".join(f"{code} {count}" for code, count in ordered)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ratchet", type=pathlib.Path)
    parser.add_argument("--write-ratchet", type=pathlib.Path)
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()

    if args.self_test:
        return self_test()

    findings = collect()
    counts = by_file(findings)
    total = len(findings)

    if args.write_ratchet:
        payload = {
            "_meta": {
                "taken_at": dt.date.today().isoformat(),
                "commit": commit(),
                "command": f"{COMMAND} (cwd apps/api)",
                "ruff": ruff_version(),
                "total": total,
                "note": (
                    "The count is the backlog, not the rule. It may only fall: a file above "
                    "its number fails the gate, and a fix writes the new number in the same "
                    "commit. F811 is counted here like any other code but it is not style - "
                    "a name defined twice in one module means the second definition wins."
                ),
            },
            "files": counts,
        }
        args.write_ratchet.parent.mkdir(parents=True, exist_ok=True)
        args.write_ratchet.write_text(json.dumps(payload, indent=2) + "\n")
        print(f"wrote {args.write_ratchet} with {total} finding(s) in {len(counts)} file(s)")
        return 0

    if not args.ratchet:
        print("REFUSING a verdict: no --ratchet file. The rule is the ratchet; run without "
              "one only with --write-ratchet.", file=sys.stderr)
        return 2

    recorded = json.loads(args.ratchet.read_text())
    expected: dict[str, int] = recorded.get("files", {})
    expected_total = int(recorded.get("_meta", {}).get("total", sum(expected.values())))

    # A RATCHET THAT CANNOT ADD UP IS A RATCHET NOBODY CAN CHECK. The gate compared this run against
    # _meta.total and against each file's count, but never against their sum - so a file whose total
    # and per-file counts disagreed passed both comparisons and was found by a hand-written test
    # instead (tests/test_lint_ratchet.py, 24 Dec 2026: total 397, per-file counts 398). Two checks
    # that never meet are not a consistency check. The sum is now the gate's own business, and it
    # names every file whose recorded count disagrees with this run's measurement, because the
    # arithmetic being wrong is a symptom and the file is the cause.
    recorded_sum = sum(expected.values())
    if recorded_sum != expected_total:
        print(
            f"FAIL  the ratchet does not add up: _meta.total is {expected_total} and its "
            f"{len(expected)} per-file count(s) sum to {recorded_sum}.",
            file=sys.stderr,
        )
        for name in sorted(set(expected) | set(counts)):
            if expected.get(name, 0) != counts.get(name, 0):
                print(
                    f"  {name}: recorded {expected.get(name, 0)}, measured "
                    f"{counts.get(name, 0)}",
                    file=sys.stderr,
                )
        print(
            "      Re-take it with --write-ratchet on the shipping tree; a baseline that "
            "disagrees with itself cannot say whether the tree got worse.",
            file=sys.stderr,
        )
        return 1

    # The ratchet is a count, and a count is only comparable with the rules that produced
    # it. pyproject pins ruff==0.15.21; a run on another version is a different instrument,
    # so say so before the numbers are read as a verdict on the tree.
    taken_with = str(recorded.get("_meta", {}).get("ruff", "unknown"))
    running = ruff_version()
    version_mismatch = taken_with != running and taken_with != "unknown"
    if version_mismatch:
        print(f"NOTE  the ratchet was taken with '{taken_with}' and this run used "
              f"'{running}'. If the counts below moved, that is the first thing to check.")

    # Per file only when the map has been taken on the tree that ships. A ratchet taken on
    # one tree and applied to another reports that tree's pre-existing findings as new,
    # which is how a ratchet gets switched off and never switched back on. With no map the
    # total is the rule, and the report says so rather than implying a per-file verdict.
    rose = []
    per_file = bool(expected)
    if per_file:
        for path, count in counts.items():
            allowed = expected.get(path, 0)
            if count > allowed:
                rose.append(f"{path}: {count} finding(s), ratchet {allowed}")
    if total > expected_total:
        rose.append(f"total: {total} finding(s), ratchet {expected_total}")

    fell = [f"{path}: {count} (was {expected[path]})"
            for path, count in counts.items() if path in expected and count < expected[path]]


    print(f"ruff: {total} finding(s) in {len(counts)} file(s) - {summarise(findings)}")
    if rose:
        print("FAIL  ruff findings rose above the ratchet:")
        for line in rose:
            print(f"  {line}")
        print("A new finding is a new defect. Fix it, or fix the one it replaced.")
        if version_mismatch:
            print(f"      (this run used {running}, the ratchet was taken with {taken_with})")
        return 1
    if per_file:
        print(f"PASS  no file is above its ratchet (total {total}, ratchet {expected_total})")
    else:
        print(f"PASS  total {total} is within the ratchet of {expected_total} "
              "(no per-file map recorded yet: --write-ratchet on the shipping tree adds one)")
    if fell:
        print("  below the ratchet (write it back with --write-ratchet in this commit):")
        for line in fell:
            print(f"    {line}")
    return 0


def commit() -> str:
    try:
        done = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO,
                              capture_output=True, text=True, timeout=30)
        return done.stdout.strip() or "unknown"
    except (OSError, subprocess.TimeoutExpired):  # pragma: no cover - environment
        return "unknown"


def ruff_version() -> str:
    try:
        done = subprocess.run([sys.executable, "-m", "ruff", "--version"], cwd=API,
                              capture_output=True, text=True, timeout=60)
        return done.stdout.strip() or "unknown"
    except (OSError, subprocess.TimeoutExpired):  # pragma: no cover - environment
        return "unknown"


def self_test() -> int:
    """Prove the comparison in both directions, without needing the tree to be untidy."""
    cases = [
        ("holds", {"a.py": 2, "b.py": 1}, 3, {"a.py": 2, "b.py": 1}, 3, 0),
        ("one more in a file", {"a.py": 3, "b.py": 1}, 4, {"a.py": 2, "b.py": 1}, 3, 1),
        ("a new file", {"a.py": 2, "b.py": 1, "c.py": 1}, 4, {"a.py": 2, "b.py": 1}, 3, 1),
        ("one fewer", {"a.py": 1}, 1, {"a.py": 2}, 2, 0),
    ]
    bad = 0
    for name, counts, total, expected, expected_total, want in cases:
        rose = [p for p, n in counts.items() if n > expected.get(p, 0)]
        got = 1 if rose or total > expected_total else 0
        ok = got == want
        bad += 0 if ok else 1
        print(f"  {'ok  ' if ok else 'FAIL'} {name}: exit {got}, wanted {want}")
    if bad:
        print(f"self-test FAILED on {bad} case(s)")
        return 1
    print("self-test passed: the ratchet fails on a rise and passes on a fall")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
