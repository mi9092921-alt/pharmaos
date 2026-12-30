#!/usr/bin/env python3
"""A seed helper that creates a user must grant a branch, and must not be able to forget it.

WHY THIS EXISTS. Under the strict branch world - the default in the QA conftest and in the API
gate -
a user holds exactly the branches a test grants. A seed that creates the user and no membership does
not fail in the seed: it fails later, in whatever the test asserts, as E-AUTH-006 "this account
has no
branch assigned yet". The test then measures the branch guard instead of the thing it is named
for, and
because the assertion is usually about a status code the failure reads like a product defect. Two
files
lost fifteen tests to this in one night (test_financial_cost_gate, test_numbering_idempotency).

THE RULE, and why it is about the seed helper rather than about every user. Not every test user
belongs
to a branch: a lockout test, a login refusal and the branch-isolation suite all need a user with
none,
and a rule over every `User(` flags fifty-seven of them and is wrong about most. The shape that
causes
the silent failure is narrower - a seed helper that TAKES a branch and lets the caller omit it:

    async def _seed_user(db_session, role_code, branch_id: UUID | None = None)   # the defect
    async def _seed_user(db_session, role_code)                                  # the other defect

So the population is the `_seed*` helpers that construct a `User`, and the requirement is that
each one
names a branch and requires it. tests/scenario_support.py::user_with_role is the shape to copy.

THE RATCHET. The helpers that still carry the defect are listed in scripts/test-seed-
branch.ratchet.json
with the reason, and the list may only fall: an entry that is no longer an offender fails, and an
offender that is not listed fails. Fixing one means deleting its entry in the same commit, which
is how
a ratchet stays a count of work rather than a permission.

THE POPULATION IS ASSERTED. A scan that finds no seed helpers has found nothing to check, and says
so
rather than reporting success - the failure mode this repository keeps producing.
"""

from __future__ import annotations

import ast
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve()
TESTS = HERE.parents[1] / "tests"
RATCHET = HERE.parent / "test-seed-branch.ratchet.json"


def _declared_branch_free(path: pathlib.Path, node: ast.AST) -> bool:
    """A seed that says, on the line above it, why it needs no branch.

    NOT EVERY SEED BELONGS TO A BRANCH. A login, a lockout and a TOTP challenge are about the
    account, and the tests that use them never reach a branch-scoped route - forcing a branch there
    would be ceremony, and a rule with ceremony in it is a rule people work around. So a helper may
    declare itself branch-free in place:

        # no-branch seed: the login and TOTP tests never reach a branch-scoped route

    The declaration lives with the code it is about rather than in a list somewhere else, and it is
    printed on every run, so a reader sees the population rather than a number.
    """
    lines = path.read_text(encoding="utf-8").splitlines()
    index = node.lineno - 2
    while index >= 0:
        line = lines[index].strip()
        if line.lower().startswith("# no-branch seed:"):
            return True
        # the declaration is a block above the DEF, so walk up through its comment lines and through
        # any decorators in between (a fixture's @pytest.fixture sits between comment and def).
        if line.startswith("@"):
            index -= 1
            continue
        if not line.startswith("#"):
            return False
        index -= 1
    return False


def seed_helpers(
    path: pathlib.Path,
) -> tuple[list[tuple[str, int, str]], list[str], int]:
    """(offenders as function/line/reason, declared branch-free, seed helpers considered).

    The third value is the POPULATION and it is counted separately from the offenders. The first
    version counted only offenders, so a tree where every seed helper requires a branch looked
    exactly like a tree with no seed helpers in it, and the check refused - correctly refusing to
    pass on an empty population, but unable to tell an empty population from a fully adopted rule.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: list[tuple[str, int, str]] = []
    declared: list[str] = []
    considered = 0
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if _declared_branch_free(path, node):
            declared.append(f"{path.name}::{node.name}")
            continue
        name = node.name.lstrip("_")
        # A SEED HELPER, not every helper that makes a user. The narrower name is deliberate: a
        # `_user(...)` in a lockout or login-refusal test is a user with NO branch on purpose, and
        # a rule
        # that flagged those would be wrong about most of them. A `_seed*` helper is the thing
        # callers
        # reach for when they want a working user, which is exactly the one that must not be
        # forgettable.
        if not name.startswith("seed"):
            continue
        calls = {
            call.func.id
            for call in ast.walk(node)
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
        }
        if "User" not in calls:
            continue
        considered += 1
        # A SEED THAT MAKES ITS OWN BRANCH AND GRANTS IT is not the defect: the membership is
        # written in the same function that creates both rows, so no caller can omit it. That is
        # the shape
        # test_backup_restore_cluster's _seed_sale has - it provisions a scratch cluster's sale.
        source = ast.unparse(node)
        if "Branch" in calls and ("UserBranch" in calls or "user_branches" in source):
            continue
        args = [a.arg for a in node.args.args]
        if "branch_id" not in args:
            found.append((node.name, node.lineno, "creates a user and takes no branch"))
            continue
        names = [a.arg for a in node.args.args[-len(node.args.defaults):]]
        defaults = dict(zip(names, node.args.defaults, strict=True)) if node.args.defaults else {}
        default = defaults.get("branch_id")
        if default is not None and isinstance(default, ast.Constant) and default.value is None:
            found.append((node.name, node.lineno, "branch_id defaults to None"))
    return found, declared, considered


def main() -> int:
    if not TESTS.is_dir():
        print(
            f"REFUSING: {TESTS} does not exist, so this check has nothing to read",
            file=sys.stderr,
        )
        return 2
    files = sorted(TESTS.glob("*.py"))
    if not files:
        print(f"REFUSING: no test files under {TESTS}", file=sys.stderr)
        return 2

    helpers = 0
    offenders: dict[str, str] = {}
    declared: list[str] = []
    for path in files:
        found, declared_here, considered = seed_helpers(path)
        declared.extend(declared_here)
        helpers += considered
        for fn_name, line, reason in found:
            offenders[f"{path.name}::{fn_name}"] = f"line {line}: {reason}"

    if helpers == 0:
        print(
            f"REFUSING: scanned {len(files)} test file(s) and found no seed helper that creates a "
            "user. A check whose population is empty has not passed, it has abstained.",
            file=sys.stderr,
        )
        return 2

    pinned = json.loads(RATCHET.read_text(encoding="utf-8"))["exempt"] if RATCHET.is_file() else {}
    new = sorted(k for k in offenders if k not in pinned)
    stale = sorted(k for k in pinned if k not in offenders)

    # THE DECLARED COUNT IS ITS OWN NUMBER, every run, because a self-granted declaration is how a
    # rule quietly stops covering its population. It should stay at one or two with a reason each; a
    # declared count that rises is a finding about the rule, not progress, and the answer to five is
    # that the rule needs narrowing rather than that five helpers are exceptions.
    print(
        f"seed helpers that create a user: {helpers} in {len(files)} file(s); "
        f"{len(offenders)} without a required branch ({len(pinned)} pinned, {len(new)} new); "
        f"{len(declared)} DECLARED branch-free ({', '.join(declared) if declared else 'none'})"
    )
    # AND THE DECLARATION COVERS THE HELPER, NOT ITS CALLERS. A genuinely branch-free helper
    # can still be called from a test that reaches a branch-scoped route, and that test is the
    # defect.
    # This check does not follow call sites into test bodies, so it says so here rather than
    # implying the callers are covered.
    print(
        "note: a declaration covers the helper only - this check does not follow its callers, "
        "so a branch-free seed used by a branch-scoped test is not detected here."
    )
    for key in new:
        print(f"FAIL  {key}  {offenders[key]}")
    for key in stale:
        print(f"FAIL  {key}  is pinned in the ratchet but no longer an offender - delete its entry")
    if new or stale:
        print(
            "A seed that can be called without a branch is a test that will measure E-AUTH-006 "
            "instead of what it is named for. Make branch_id required, or pin it with a reason.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
