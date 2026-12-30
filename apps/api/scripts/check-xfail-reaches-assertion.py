#!/usr/bin/env python3
"""Every xfail marker must be earned: the test has to reach its own assertion and fail there.

Why this exists. `@pytest.mark.xfail` is a claim about a test - "this fails, and here is why" -
and nothing checked the claim. Two failures hide behind a marker that nobody audits:

  * A test that dies in a fixture, before its body runs, and is marked xfail. The marker is true
    in the narrow sense (the test does fail) and false in the only sense that matters: the test
    never reached its subject. tests/test_scenario_role_route_sweep.py was written to find this
    class; two scenario tests died in a fixture helper and read as xfailed for as long as anyone
    looked at the count.
  * A test that PASSES and is marked xfail. Under a non-strict marker pytest reports it as
    XPASS and the suite stays green, so a test that has been silently switched off looks exactly
    like a test that is known to fail. This is the cheapest possible lie and the most expensive
    to find later.

How a marker is judged. The test is run with `--runxfail`, which makes pytest ignore the marker
and report what actually happens. Then:

  earned        it failed in its own body (<failure> in the JUnit report): the assertion it is
                named for ran and said no. The marker is doing its job.
  fixture-death it failed before the body (<error>, i.e. setup or teardown). The test never
                reached its subject; the marker is hiding that.
  switched-off  it passed. The marker is on a working test.
  not-collected the node id no longer collects - a marker on a test that no longer exists is
                a note about nothing.

THE POPULATION IS WHAT COLLECTION CAN SEE. Tests are selected with `-m xfail`, so a marker added
at runtime by a hook or a fixture is not in this population, and neither is a test that is
skipped before collection. That is stated here rather than implied to be covered: this check
finds markers written in the source, which is where they are written in this tree.

--self-test builds one test per case above and requires the checker to give the right verdict on
each, including the negative ones. A checker that cannot tell a fixture death from a real
assertion failure has no verdict to offer on a real marker, so the self-test runs first in the
gate and its failure stops the gate.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

EARNED = "earned"
FIXTURE_DEATH = "fixture-death"
SWITCHED_OFF = "switched-off"
NOT_COLLECTED = "not-collected"

CONFTEST = '''\
import pytest


@pytest.fixture
def broken_fixture():
    """Dies before any test body that asks for it runs."""
    raise RuntimeError("this fixture dies before the body runs")
'''

THREE_CASES = '''\
"""Three tests, one per case the checker has to tell apart. Not collected by the suite."""
import pytest


@pytest.mark.xfail(strict=True, reason="case 1: the body reaches its assertion and fails there")
def test_fails_in_its_own_body():
    assert 1 == 2, "the body ran and its assertion failed - the marker is earned"


@pytest.mark.xfail(strict=True, reason="case 2: the fixture dies before the body")
def test_dies_in_a_fixture(broken_fixture):
    assert 1 == 2, "unreachable: the fixture raised first"


@pytest.mark.xfail(strict=True, reason="case 3: this test passes, so the marker switched it off")
def test_passes_under_runxfail():
    assert 1 == 1
'''


def _pytest(args: list[str], cwd: Path, junit: Path | None = None) -> subprocess.CompletedProcess:
    cmd = [sys.executable, "-m", "pytest", *args, "-p", "no:cacheprovider"]
    if junit is not None:
        cmd.append(f"--junitxml={junit}")
    return subprocess.run(  # noqa: S603 - sys.executable, argv we build, no shell
        cmd, cwd=cwd, capture_output=True, text=True, timeout=600
    )


PLUGIN = '''\
"""Collects the node ids that carry an xfail marker, without reading pytest's output text."""
import json
import os


def pytest_collection_modifyitems(session, config, items):
    nodes = [item.nodeid for item in items if item.get_closest_marker("xfail") is not None]
    with open(os.environ["XFAIL_COLLECT_OUT"], "w", encoding="utf-8") as handle:
        json.dump(nodes, handle)
'''


def collect(root: Path, target: str, workdir: Path) -> list[str]:
    """The xfail-marked node ids collection can see, in collection order.

    The marker is read off the collected item (`get_closest_marker`), not off pytest's printed
    output: --collect-only prints node ids in one tree and one count line per file in another,
    and the first version of this check parsed the count line and reported 0 markers on a tree
    that had one.
    """
    plugin = workdir / "xfail_collect_plugin.py"
    plugin.write_text(PLUGIN, encoding="utf-8")
    out = workdir / "collected.json"
    out.unlink(missing_ok=True)
    existing = os.environ.get("PYTHONPATH", "")
    # Prepend, never replace: replacing it made the collection import nothing, collect 0 items
    # and report "no marker in this tree" on a tree that has one - the empty population reading
    # as a pass, again.
    env_extra = {
        "XFAIL_COLLECT_OUT": str(out),
        "PYTHONPATH": f"{workdir}{os.pathsep}{existing}" if existing else str(workdir),
    }
    proc = subprocess.run(  # noqa: S603 - sys.executable, argv we build, no shell
        [sys.executable, "-m", "pytest", "--collect-only", "-p", "xfail_collect_plugin", target],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=600,
        env={**os.environ, **env_extra},
    )
    if proc.returncode not in (0, 5):
        raise SystemExit(
            "xfail check: collection exited "
            f"{proc.returncode}, so the population is unknown:\n"
            + (proc.stdout or proc.stderr)[-2000:]
        )
    if not out.exists():
        raise SystemExit(
            "xfail check: collection failed, so the population is unknown:\n"
            + (proc.stdout or proc.stderr)[-2000:]
        )
    return json.loads(out.read_text(encoding="utf-8"))


def verdict_for(node: str, root: Path, workdir: Path) -> tuple[str, str]:
    """Run one node with --runxfail and say what happened, with one line of its own words."""
    junit = workdir / "one.xml"
    junit.unlink(missing_ok=True)
    proc = _pytest([node, "--runxfail", "-q", "--tb=line"], cwd=root, junit=junit)
    if not junit.exists():
        if "no tests ran" in proc.stdout or proc.returncode == 5:
            return NOT_COLLECTED, "the node id no longer collects"
        words = (proc.stdout or proc.stderr).strip().splitlines()
        return NOT_COLLECTED, words[-1] if words else "pytest produced no report"

    tree = ET.parse(junit)  # noqa: S314 - pytest's own report, written by the run above
    for case in tree.iter("testcase"):
        failure = case.find("failure")
        error = case.find("error")
        if error is not None:
            text = (error.get("message") or "").strip().splitlines()
            return FIXTURE_DEATH, text[0] if text else "failed in setup or teardown"
        if failure is not None:
            text = (failure.get("message") or "").strip().splitlines()
            return EARNED, text[0] if text else "failed in its own body"
        skipped = case.find("skipped")
        if skipped is not None:
            return NOT_COLLECTED, "skipped when run: " + (skipped.get("message") or "").strip()
        return SWITCHED_OFF, "passed with the marker ignored"
    return NOT_COLLECTED, "no testcase in the report"


def self_test(verbose: bool) -> int:
    """The three cases, and the verdict each must get. A checker that fails here is not one."""
    with tempfile.TemporaryDirectory(prefix="xfail-selftest-") as tmp:
        root = Path(tmp)
        (root / "conftest.py").write_text(CONFTEST, encoding="utf-8")
        (root / "test_three_cases.py").write_text(THREE_CASES, encoding="utf-8")
        workdir = root / ".reports"
        workdir.mkdir()
        nodes = collect(root, ".", workdir)
        expected = {
            "test_fails_in_its_own_body": EARNED,
            "test_dies_in_a_fixture": FIXTURE_DEATH,
            "test_passes_under_runxfail": SWITCHED_OFF,
        }
        if len(nodes) != len(expected):
            print(
                f"FAIL self-test: expected {len(expected)} xfail-marked tests, "
                f"collected {len(nodes)}"
            )
            return 1
        wrong = 0
        for node in nodes:
            name = node.rsplit("::", 1)[-1].split("[")[0]
            got, why = verdict_for(node, root, workdir)
            want = expected.get(name)
            if want is None:
                print(f"FAIL self-test: unexpected test {node} in the population")
                wrong += 1
                continue
            mark = "ok  " if got == want else "FAIL"
            if got != want or verbose:
                print(f"  {mark} {name}: expected {want}, got {got} ({why})")
            if got != want:
                wrong += 1
        if wrong:
            print(
                f"FAIL self-test: {wrong} of {len(nodes)} cases got the wrong verdict - "
                "the checker cannot tell a fixture death, a real assertion failure and a "
                "passing test apart, so its verdict on a real marker means nothing"
            )
            return 1
        print(
            f"OK self-test: {len(nodes)} cases - an earned marker, a fixture death and a "
            "test switched off are told apart"
        )
        return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--self-test", action="store_true", help="prove the checker's three cases")
    parser.add_argument(
        "--verbose", action="store_true", help="name every marker, not just offenders"
    )
    parser.add_argument(
        "--target", default="tests", help="what to collect (default: tests, from the api dir)"
    )
    args = parser.parse_args()

    if args.self_test:
        return self_test(args.verbose)

    root = Path.cwd()
    with tempfile.TemporaryDirectory(prefix="xfail-collect-") as collect_tmp:
        nodes = collect(root, args.target, Path(collect_tmp))
    if not nodes:
        print("xfail markers: 0 collected - there is no marker in this tree to judge")
        return 0

    with tempfile.TemporaryDirectory(prefix="xfail-check-") as tmp:
        workdir = Path(tmp)
        offenders = []
        for node in nodes:
            got, why = verdict_for(node, root, workdir)
            if got == EARNED:
                if args.verbose:
                    print(f"  ok   {node}: {why}")
            else:
                offenders.append((node, got, why))
                print(f"  {got.upper()}  {node}: {why}")

    earned = len(nodes) - len(offenders)
    print(
        f"xfail markers: {len(nodes)} collected, {earned} earned, {len(offenders)} not; "
        "population = markers written in the source (a marker added at runtime is not seen here)"
    )
    return 1 if offenders else 0


if __name__ == "__main__":
    sys.exit(main())
