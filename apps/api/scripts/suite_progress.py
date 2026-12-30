"""Record every test result as it happens, so a chunk can be walked in pieces.

The shell ceiling in this environment is two minutes and a chunk can take longer than that, so a
chunk used to be all-or-nothing: a run cut short by the ceiling left no row, and the row it did leave
once was a stale junit counted as a measurement. A per-test record makes a resumed chunk a
first-class thing: the next step deselects what is already here and carries on, and the chunk is
complete when every test it collects has a result.

Loaded with `-p suite_progress` and PYTHONPATH pointing at this directory. Silent unless
SUITE_PROGRESS names a file.
"""

import json
import os


def pytest_runtest_logreport(report):
    path = os.environ.get("SUITE_PROGRESS")
    if not path:
        return
    # The call phase carries a test's verdict. A setup or teardown failure belongs to the test too,
    # and a skip is a result: a test that skipped has been measured, and re-running it would not
    # change that.
    # A SKIP IS A RESULT. A test that skipped in its setup phase was never recorded, so a chunk whose
    # last eleven tests skip could not complete: the runner kept re-running it, saw the same eleven
    # missing, and wrote nothing - measured 22 Dec on chunk 0, 229 of 240 for four steps running.
    record = report.when == "call" or report.outcome in ("failed", "error", "skipped")
    if not record:
        return
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"nodeid": report.nodeid, "when": report.when, "outcome": report.outcome}) + "\n")


def pytest_collection_modifyitems(session, config, items):
    """Record the population this run collected, so "is every test recorded" has a denominator.

    `pytest --collect-only -q` prints per-file counts rather than node ids on this version, so the
    runner could not read the population from it: it saw zero ids, and a chunk with three real
    failures was reported NOT MEASURED - the guard against a vacuous green firing on a real red.
    The ids come from pytest itself instead, unioned across steps because a resumed step collects
    only what has not been deselected yet.
    """
    path = os.environ.get("SUITE_COLLECTED")
    if not path:
        return
    seen = set()
    try:
        with open(path, encoding="utf-8") as fh:
            seen = {line.strip() for line in fh if line.strip()}
    except FileNotFoundError:
        pass
    seen.update(item.nodeid for item in items)
    with open(path, "w", encoding="utf-8") as fh:
        for nodeid in sorted(seen):
            fh.write(nodeid + "\n")
