"""Carry a green container-gate verdict back to the record the register reads.

THE DEFECT THIS CLOSES, measured 27 Dec 2026: the API gate passed "COMPLETE - 214 of 214 chunks
pass" on af9ee765 (run 52073997396) and `apps/api/scripts/gate_last_green.py` still answered RED on
the tip, because the gate writes the record from INSIDE the container and `docker run --rm` throws
that write away with the container. Nothing ever committed it back, so every green container verdict
since 26 Dec was invisible to the register, and the register's own api-gate-fresh row could never go
green however green the gate was. A verdict nobody can read is the same as no verdict - the number
the owner is told and the number the register believes have to be the same number.

WHAT THIS IS NOT. It does not decide whether the gate passed: it reads the gate's own closing line
and refuses anything else. It cannot turn a partial run, a bounded run, an excluded chunk or a run
that never started into a certificate, because those never print `api gate: COMPLETE - N of N`. And
it will not certify a commit the checkout is not on: a certificate is a claim about a commit, and
the one error that survives into a release is a green verdict about a tree nobody can fetch.

The record's first line is the certified commit and nothing else, because two readers parse this
file: `gate_last_green.py` takes line 1 as the sha, and the notes below it are prose.

    python apps/api/scripts/record_gate_verdict.py --log gate-log.txt --sha "$GITHUB_SHA" \\
        --record apps/api/scripts/gate-api-last-green.txt --repo .
    ... --check     print what it would write, write nothing
"""

from __future__ import annotations

import argparse
import datetime as dt
import re
import shutil
import subprocess
import sys
from pathlib import Path

SHA = re.compile(r"^[0-9a-f]{40}$")
# The gate's own closing line, and the only shape that certifies anything.
# THE CLOSING LINE NOW CARRIES THE SKIP TOTAL. "N of N chunks pass" counts CHUNKS, so a chunk whose
# every test skipped at runtime is indistinguishable from a chunk where every test passed - the
# import-time skip is guarded in gate-api.sh but a pytestmark.skipif evaluated at runtime is
# invisible. Measured 30 Dec 2026: tests/test_financial_immutability.py:151 skips with
# "purchase_items is empty for this fixture; the trigger is asserted below", so one table's
# immutability trigger is not asserted on that path, in a file about money, and the certificate said
# nothing. The field is OPTIONAL in this regex so an older log still parses - and the refusal below
# is what stops this script writing "skipped: 0" for a sweep that never said it.
COMPLETE = re.compile(r"^api gate: COMPLETE - (\d+) of (\d+) chunks pass(?:, (\d+) skipped)?$")
# The gate's own line naming the chunks that skipped, printed after the summary.
SKIPPED = re.compile(r"^api gate: SKIPPED, NOT MEASURED: (\d+) test\(s\) in chunk\(s\) (.+?) - ")
# AND THE NAMES. The chunk ids say where to look; the names say what did not run, and the names were
# only in the run log - a reader with the repository could see "15 skipped" and nothing else. The
# record carries them so the certificate is self-describing.
SKIPPED_NAMES = re.compile(r"^api gate: THE TESTS THAT DID NOT RUN: (.+)$")
# What the sweep measured outside itself, carried into the record because a number whose exclusions
# are not stated is a number a reader will over-read.
SLOW = re.compile(r"^api gate: chunk \d+ \(.+\) was measured OUTSIDE the sweep.*$")
# THE SWEEP'S OWN SUMMARY, for the verdict record. It says how many chunks were green and red and
# how many had a result, and it is printed whether the sweep passed or failed - which is the whole
# point: a red sweep is a verdict, and refusing to record it is what deadlocked the record.
# THE COUNTS ARE FOUND WHEREVER THEY SIT ON THE LINE, NOT IMMEDIATELY AFTER THE PREFIX. Run
# 52709068560 measured every one of its 231 chunks and found five red, and gate-api.sh printed that
# summary as "api gate: state file: 226 green, 5 red, ... 231 of 231 chunks with a result". The
# anchor
# required the counts to begin right after "api gate: ", so a COMPLETE measured sweep read as no
# sweep
# at all: the recorder printed "no completed sweep ... so there is no verdict to record" and NOTHING
# was carried back for 6a6b2b7. Every red sweep was invisible that way, and only green ones could
# ever
# produce a verdict - the gate could not report the failures it exists to report.
SUMMARY = re.compile(
    r"^api gate: .*?(\d+) green, (\d+) red, .* (\d+) of (\d+) chunks with a result"
)
# THE SKIP TOTAL ON THE SUMMARY LINE. A red verdict never sees a COMPLETE line, so its skip count
# comes
# from the summary's own tail: "... 344 passed, 2 skipped, 0 xfailed". Absent means the sweep did
# not
# say, and the recorder refuses rather than writing a zero it did not measure.
SUMMARY_SKIPPED = re.compile(r"^api gate: .*, (\d+) passed, (\d+) skipped, (\d+) xfailed")
# BOTH NUMBERS. The gate prints "1 chunk is red: 52" for a single red chunk and "9 chunks are
# red: ..." for more, and this parser only knew the plural: a one-red sweep's own line was
# unreadable here even when it reached the log unindented (run 52676959541, 30 Dec 2026).
REDS = re.compile(r"^api gate: (\d+) chunks? (?:is|are) red: (.+)$")


def skipped_line(log: str) -> str | None:
    """The gate's own line naming the chunks that skipped, or None when it printed none."""
    for line in reversed([row.strip() for row in log.splitlines() if row.strip()]):
        if SKIPPED.match(line):
            return line
    return None


def skipped_names_line(log: str) -> str | None:
    """The gate's own line naming the TESTS that skipped, or None when it printed none."""
    for line in reversed([row.strip() for row in log.splitlines() if row.strip()]):
        if SKIPPED_NAMES.match(line):
            return SKIPPED_NAMES.match(line).group(1)
    return None


def complete_line(log: str) -> str | None:
    """The gate's last COMPLETE line, or None.

    Last, because a resumed sweep prints more than one verdict-shaped line and the run's own is the
    final one.
    """
    for line in reversed([row.strip() for row in log.splitlines() if row.strip()]):
        if COMPLETE.match(line):
            return line
    return None


def slow_line(log: str) -> str | None:
    for line in log.splitlines():
        if SLOW.match(line.strip()):
            return line.strip()
    return None


def head_of(repo: Path) -> str | None:
    git = shutil.which("git")
    if git is None:
        return None
    result = subprocess.run(  # noqa: S603 - resolved path, fixed arguments
        [git, "-C", str(repo), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    return result.stdout.strip() if result.returncode == 0 else None


def _git(repo: Path, *args: str) -> tuple[int, str]:
    git = shutil.which("git")
    if git is None:
        return 1, ""
    result = subprocess.run(  # noqa: S603 - resolved path, fixed arguments
        [git, "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    return result.returncode, result.stdout.strip()


def unresolvable_record_verdicts(repo: Path, ref: str = "refs/heads/api-gate-record") -> list[str]:
    """Every verdict on the record ref whose sha this clone cannot resolve.

    THE DEFECT THIS CLOSES, measured 30 Dec 2026 (chunk 102, run 52769215121): the record carried a
    verdict for c5194489db26, the probe branch it was measured on was deleted, and the record then
    named a commit that does not exist in the repository - so `test_the_record_is_a_commit_this_
    repository_knows` went red and the whole sweep read as a product failure. The branch
    deletion was
    right; what was missing is that the record DEPENDS on the sha staying reachable.

    So the recorder checks the whole record every time it writes to it, not just the verdict it is
    about to add: a verdict whose tree nobody can fetch is a claim about a tree that does not exist,
    and the cheapest moment to say so is while the person who could anchor it is still here. The
    answer is an anchor tag (`record-anchor-<sha>`), never a re-pointed ref - re-pointing would make
    the verdict name a different tree, which is the defect one level up.
    """
    code, _ = _git(repo, "rev-parse", "--verify", "--quiet", ref)
    if code != 0:
        return []
    code, listing = _git(repo, "ls-tree", "--name-only", ref, "gate-verdicts/")
    if code != 0:
        return []
    missing: list[str] = []
    for path in listing.splitlines():
        if not path.endswith(".txt"):
            continue
        code, body = _git(repo, "show", f"{ref}:{path}")
        if code != 0 or not body:
            continue
        sha = body.splitlines()[0].strip()
        if not SHA.match(sha):
            continue
        code, _ = _git(repo, "rev-parse", "--verify", "--quiet", f"{sha}^{{commit}}")
        if code != 0:
            missing.append(f"{sha} ({path})")
    return missing


def never_green_summary(repo: Path, ref: str = "refs/heads/api-gate-record") -> str:
    """The tests that have been red in every sweep they appear in, printed with every verdict.

    WHY THIS IS HERE AND NOT IN A GATE OF ITS OWN. Chunk 24 spent a day being red on every sweep,
    and when it was finally read the failure was `relation "audit_log" does not exist` - behind a
    403 four lines earlier that had stopped the test before the assertion it is NAMED for had ever
    run. A test that has always been red looks like an instrument that is working; it may be an
    instrument whose question has never been asked. The record already carries every verdict and
    every failing node id, so the list costs one read of a ref this script is already touching, and
    it lands in the run log of the job that writes the record.

    IT CANNOT FAIL THIS SCRIPT. A verdict that was recorded is recorded; the list is a question for
    a person, and a broken reader must say so out loud rather than either failing the recording or
    vanishing.
    """
    import importlib.util

    path = Path(__file__).with_name("check-never-green.py")
    try:
        spec = importlib.util.spec_from_file_location("check_never_green", path)
        if spec is None or spec.loader is None:
            raise ImportError(f"cannot load {path}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        verdicts = module.from_ref(repo, ref)
        if verdicts is None:
            return module.unreadable(f"{ref} in {repo}")
        candidates, read, ever_red = module.never_green(verdicts)
        return module.render(candidates, read, ever_red)
    except Exception as error:  # noqa: BLE001 - the recording must survive a broken reader
        return f"api gate: NEVER GREEN - could not be computed: {error}\n"


def already_recorded(record: Path, sha: str) -> bool:
    if not record.is_file():
        return False
    lines = record.read_text(encoding="utf-8").splitlines()
    return bool(lines) and lines[0].strip() == sha


def record_text(
    sha: str,
    line: str,
    slow: str | None,
    now: dt.datetime,
    skipped: int = 0,
    skipped_named: str | None = None,
    skipped_tests: str | None = None,
    failed_tests: list[str] | None = None,
) -> str:
    notes = [
        sha,
        "# Recorded by the CI run that certified this commit, at "
        f"{now.strftime('%Y-%m-%dT%H:%M:%SZ')}.",
        f"# The gate's own closing line, verbatim: {line}",
        "# The first line is the commit and nothing else. The notes below it are not part of the",
        "# sha; a reader that takes the whole file as a sha is reading prose as a commit.",
    ]
    if slow:
        notes.append(f"# Measured outside the sweep, and not excluded from the count: {slow}")
    if skipped:
        notes.append(
            f"# {skipped} test(s) skipped at runtime in this sweep - counted green by chunk "
            "and not run by test."
        )
        # THE NAMES, IN THE RECORD AND NOT ONLY IN THE LOG. A certificate committed to the tree that
        # says
        # "15 skipped" without naming them answers a narrower question than the one it is read as
        # answering, and the names were reachable only through an artifact that needs a token.
        if skipped_named:
            notes.append(f"# The chunks that skipped: {skipped_named}")
        if skipped_tests:
            notes.append("# The tests that did not run, named by the gate itself:")
            for name in skipped_tests.split("; "):
                notes.append(f"#   {name}")
    return "\n".join(notes) + "\n"


# THE ID COMES OUT OF THE RED LINE THE RECORDER ALREADY PARSED, NOT OUT OF A SECOND READ OF THE LOG.
# Measured 30 Dec 2026 on d28e7dab: the record said "red: 24 (FAILED
# tests/test_a_reversal_is_dated...)" on line 3 and "red tests: none named in the log" on line 4, in
# one file, two lines apart. The cause was this regex, anchored at line start with MULTILINE: a
# pytest FAILED line reaches the job log
# indented under its chunk ("    17:FAILED tests/...") or behind the gate's own prefix ("FAIL  api
# gate: chunk 24 -> FAILED tests/..."). So the second parser matched nothing while the first had the
# name in its hand. Two parsers over one log disagree; one source cannot. The ids are read out of
# the reds string, which is the gate's own final-state line.
# The closing paren of "24 (FAILED tests/x.py::y)" is not part of the id, so the id stops at any
# bracket or whitespace: the gate wraps the name in parentheses and a greedy \S+ kept the paren.
FAILED_NODE = re.compile(r"FAILED\s+([^\s()]+::[^\s()]+)")
# A red chunk the gate could not name: it reports "no FAILED line" for a chunk that was killed or
# that died before pytest printed one, and that absence is a fact about the chunk, not the sweep.
UNNAMED_CHUNK = re.compile(r"(\d+) \(no FAILED line\)")


def verdict_line(log: str) -> tuple[str, int, int, int, int, str, list[str], list[str]] | None:
    """The sweep's summary and its red list, or None when the run never completed a sweep."""
    green = red = with_result = plan = 0
    reds = ""
    found = False
    for line in log.splitlines():
        match = SUMMARY.match(line)
        if match:
            green, red = int(match.group(1)), int(match.group(2))
            with_result, plan = int(match.group(3)), int(match.group(4))
            found = True
            continue
        match = REDS.match(line)
        if match:
            reds = match.group(2).strip()
    if not found or with_result != plan or plan == 0:
        return None
    colour = "green" if red == 0 else "red"
    # A CHUNK NUMBER IS A SCHEDULING UNIT; A TEST NAME IS A FACT. Measured 30 Dec 2026: "chunk 24"
    # meant three different assertions across one day
    # (test_a_reversal_is_the_only_row_a_closed_month_accepts on c5194489,
    # test_a_cash_reversal_of_a_closed_month_needs_a_drawer_that_is_open_now on 2c146d23,
    # test_a_cashier_cannot_sign_a_month_and_the_close_is_in_the_audit_trail on 17c35d98)
    # one defect persisted when three different ones came and went. So the verdict names the tests.
    failed = []
    for match in FAILED_NODE.finditer(reds):
        node = match.group(1)
        if node not in failed:
            failed.append(node)
    unnamed = UNNAMED_CHUNK.findall(reds)
    return colour, green, red, with_result, plan, reds, failed, unnamed


def verdict_text(
    sha: str,
    colour: str,
    green: int,
    red: int,
    plan: int,
    reds: str,
    written: dt.datetime,
    skipped: int,
    skipped_named: str | None = None,
    skipped_tests: str | None = None,
    failed_tests: list[str] | None = None,
    unnamed_chunks: list[str] | None = None,
) -> str:
    """The verdict record: what the gate SAID about a commit, which is not the same as passing it.

    Line 1 is the sha and nothing else, the same shape the green record keeps, because two readers
    parse these files. The colour is on line 2 as `verdict:` so a reader that only wants the fact
    can stop there, and the red chunks are on line 3 so a fresh-but-red record cannot be mistaken
    for a green one by a reader in a hurry.
    """
    lines = [
        sha,
        f"verdict: {colour}",
        # "red: none" IS A CLAIM, AND IT WAS FALSE ON EVERY RED VERDICT THIS REPOSITORY HAS
        # PRODUCED.
        # A completed sweep printed its counts and no list of which chunks were red, so this line
        # said
        # "none" on a record whose own second line says "red" - measured 30 Dec 2026 on d4f08aa4 and
        # 9fba6da, ten red chunks each and "red: none" in both. There is one source for the names
        # now: the
        # sweep prints them from its final state (gate-api.sh, after the summary), and the writer
        # below
        # REFUSES to record a red verdict whose log names none - so this line cannot be reached with
        # red > 0
        # and an empty list, which is what keeps "none" honest.
        f"red: {reds}" if reds else "red: none",
        # THE TESTS, NOT ONLY THE CHUNKS. The chunk list says where to look; this says what
        # it is the line a reader can compare across two verdicts to see whether the red is the same
        # red. Capped, because a verdict is a record and not a report - the artifact has every line.
        (
            "red tests: "
            + "; ".join(failed_tests[:12])
            + (
                f"; +{len(failed_tests) - 12} more in the run's artifact"
                if len(failed_tests) > 12
                else ""
            )
            # A CHUNK CAN BE RED WITH NO TEST NAME, AND THAT IS A DIFFERENT FACT FROM "NOBODY NAMED
            # ONE". The gate prints "no FAILED line" for a chunk it killed or one that died before
            # pytest printed a failure; the chunks are named here so the absence is scoped to them
            # instead of being reported as a property of the whole sweep.
            + (
                f"; chunk(s) {', '.join(unnamed_chunks)} named no test (no FAILED line)"
                if unnamed_chunks
                else ""
            )
            if failed_tests
            else (
                "red tests: none named; chunk(s) "
                f"{', '.join(unnamed_chunks)} reported no FAILED line, so the chunk is red "
                "without a test id"
                if unnamed_chunks
                else "red tests: none named in the log"
            )
        ),
        # A SKIP IS A MEASUREMENT THAT DID NOT HAPPEN, and it is on its own line beside the verdict
        # so
        # a reader cannot take "green" for "everything ran". It is only ever written from a number
        # the
        # sweep printed: main() refuses a log whose closing line does not say it.
        f"skipped: {skipped}",
        "",
        f"# Written {written.isoformat()} by the run that completed the sweep on this commit: "
        f"{green} green, {red} red, {plan} of {plan} chunks with a result.",
        "# THIS IS NOT A CERTIFICATE. A red verdict is a completed verdict - the gate ran and said",
        "# something - and it is what the suite's freshness test reads, because that test asks",
        "# whether the gate ran recently, not whether it passed. The register's stricter question",
        "# (is the certified sha HEAD) stays with gate-api-last-green.txt, which only a full green",
        "# sweep can write.",
    ]
    if reds:
        lines.append(f"# The chunks that were red in that run: {reds}.")
    if skipped:
        lines.append(
            f"# {skipped} test(s) skipped at runtime in that run. A skipped test is not a passed "
            "test: the chunk counts green and the assertion inside it did not run."
        )
        if skipped_named:
            lines.append(f"# The gate named the chunks: {skipped_named}")
        if skipped_tests:
            lines.append("# The tests that did not run, named by the gate itself:")
            for name in skipped_tests.split("; "):
                lines.append(f"#   {name}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", required=True, type=Path, help="the gate's whole output")
    parser.add_argument("--sha", required=True, help="the commit this run tested")
    parser.add_argument("--record", required=True, type=Path, help="the record file to write")
    parser.add_argument("--repo", default=Path("."), type=Path, help="the checkout the run tested")
    parser.add_argument("--check", action="store_true", help="print, do not write")
    parser.add_argument(
        "--verdict",
        action="store_true",
        help="record what the gate SAID (green or red), not a certificate",
    )
    args = parser.parse_args(argv)

    if not SHA.match(args.sha):
        print(f"refusing: {args.sha!r} is not a 40-character lowercase sha", file=sys.stderr)
        return 1

    log = args.log.read_text(encoding="utf-8", errors="replace") if args.log.is_file() else ""

    if args.verdict:
        # A RED SWEEP IS A VERDICT. The sweep prints its summary whether it passed or failed, and
        # this mode records that summary - colour and red chunks included - because the freshness
        # test asks whether the gate COMPLETED, and refusing to record a red run is exactly what
        # deadlocked it: the record could only be written by a green sweep, and one of the red
        # chunks was the test that fails when the record is stale.
        verdict = verdict_line(log)
        if verdict is None:
            print(
                "refusing: the gate's output has no completed sweep (no 'api gate: N green, M red' "
                "summary with every chunk accounted for), so there is no verdict to record",
                file=sys.stderr,
            )
            return 1
        colour, green, red, with_result, plan, reds, failed_tests, unnamed_chunks = verdict
        if red > 0 and not reds:
            # A RED VERDICT THAT CANNOT NAME ITS REDS IS A DOCUMENT THAT WILL BE MISQUOTED, AND TWO
            # OF THEM
            # EXIST. d4f08aa4 and 9fba6da both read "verdict: red" on line 2 and "red: none" on line
            # 3,
            # because the recorder parsed a red list the gate never printed and then wrote "none"
            # for the
            # absence. The three states are green, red and not measured with a reason; "red: none"
            # printed
            # under "10 red" is a fourth, and it must not exist. So this refuses rather than writing
            # it,
            # and the sweep prints the names from its own final state - one source of truth, with
            # this
            # refusal as the check that the source is still there.
            print(
                f"refusing: the sweep completed with {red} red chunk(s) and the log names none "
                "of them, so the verdict would say 'red: none' under 'verdict: red'. A red "
                "verdict either names its reds or is not written; gate-api.sh prints that list "
                "from the final state, so a log without it means the gate changed under this "
                "recorder.",
                file=sys.stderr,
            )
            return 2
        head = head_of(args.repo)
        if head is None or head != args.sha:
            print(
                f"refusing: this checkout is {head} and the run tested {args.sha}; a verdict is a "
                "claim about a commit",
                file=sys.stderr,
            )
            return 1
        if already_recorded(args.record, args.sha):
            print(f"the verdict record already names {args.sha}; nothing to do")
            return 0
        summary = next(
            (row.strip() for row in reversed(log.splitlines()) if SUMMARY.match(row.strip())), None
        )
        skip_match = SUMMARY_SKIPPED.match(summary) if summary else None
        if skip_match is None:
            print(
                "refusing: the sweep's summary does not say how many tests skipped, so this "
                "verdict cannot carry a skip count. A verdict that writes 'skipped: 0' for a "
                "sweep that never said it is the defect wearing the fix's clothes.",
                file=sys.stderr,
            )
            return 1
        named = skipped_line(log)
        text = verdict_text(
            args.sha,
            colour,
            green,
            red,
            plan,
            reds,
            dt.datetime.now(dt.UTC),
            int(skip_match.group(2)),
            named,
            skipped_names_line(log),
            failed_tests,
            unnamed_chunks,
        )
        if args.check:
            print(f"would write {args.record}:")
            print(text, end="")
            return 0
        args.record.parent.mkdir(parents=True, exist_ok=True)
        args.record.write_text(text, encoding="utf-8")
        print(f"recorded the {colour} verdict for {args.sha[:12]} in {args.record}")
        sys.stdout.write(never_green_summary(args.repo))
        # THE WHOLE RECORD IS CHECKED WHILE SOMEBODY WHO CAN FIX IT IS STILL HERE. A verdict whose
        # sha
        # cannot be resolved is a claim about a tree nobody can fetch, and the moment to say so is
        # now -
        # not days later, when a sweep's chunk 102 discovers it and the sweep reads as a product
        # red.
        missing = unresolvable_record_verdicts(args.repo)
        if missing:
            print(
                f"refusing to call this record sound: {len(missing)} verdict(s) name a commit "
                f"this repository cannot resolve - {'; '.join(missing)}. Anchor each one with a "
                f"tag (`git tag record-anchor-<sha> <sha> && git push origin record-anchor-<sha>`)"
                f" before the branch that carried it is deleted; a re-pointed record would name a "
                f"different tree.",
                file=sys.stderr,
            )
            return 3
        return 0

    line = complete_line(log)
    if line is None:
        print(
            "refusing: the gate's output has no 'api gate: COMPLETE - N of N chunks pass' line, so "
            "this run is not a full green sweep. A partial, bounded, excluded or unfinished run is "
            "NOT a certificate, and recording one would make the register believe a tree nobody "
            "measured.",
            file=sys.stderr,
        )
        return 1
    match = COMPLETE.match(line)
    if match is None:  # the regex matched a moment ago; this is here so no assert carries the check
        print(f"refusing: {line!r} is not the gate's closing line", file=sys.stderr)
        return 1
    skipped_text = match.group(3)
    if skipped_text is None:
        print(
            f"refusing: {line!r} does not say how many tests skipped. A verdict that writes "
            "'skipped: 0' for a sweep that never said it is the defect wearing the fix's clothes: "
            "the number has to come from the gate's own closing line, not from a default here.",
            file=sys.stderr,
        )
        return 1
    if match.group(1) != match.group(2):
        print(
            f"refusing: {line!r} does not certify the whole plan ({match.group(1)} of "
            f"{match.group(2)} chunks); a certificate says every chunk has a result",
            file=sys.stderr,
        )
        return 1

    head = head_of(args.repo)
    if head is None:
        print(
            f"refusing: cannot read HEAD in {args.repo} - a certificate is a claim about a commit, "
            "and one that cannot name the commit it certifies is not one",
            file=sys.stderr,
        )
        return 1
    if head != args.sha:
        print(
            f"refusing: this checkout is {head} and the run tested {args.sha}; a record written "
            "for one commit from a checkout of another puts a sha on a tree nobody can fetch",
            file=sys.stderr,
        )
        return 1

    if already_recorded(args.record, args.sha):
        print(f"the record already names {args.sha}; nothing to do")
        return 0

    text = record_text(
        args.sha,
        line,
        slow_line(log),
        dt.datetime.now(dt.UTC),
        int(skipped_text),
        skipped_line(log),
        skipped_names_line(log),
    )
    if args.check:
        print(f"would write {args.record}:")
        print(text, end="")
        return 0
    args.record.parent.mkdir(parents=True, exist_ok=True)
    args.record.write_text(text, encoding="utf-8")
    print(f"recorded {args.sha[:12]} in {args.record}: {line}")
    sys.stdout.write(never_green_summary(args.repo))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
