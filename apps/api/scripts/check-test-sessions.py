#!/usr/bin/env python3
"""A test that logs in twice must say which actor answered each request.

THE DEFECT THIS EXISTS FOR, measured 30 December 2026 on run 52769215121: the container sweep had
been red on chunk 24 for six sweeps and nobody read the line. When somebody finally did, the failing
assertion was the MANAGER's close refused with E-AUTH-002 "Permission denied: finance.periods" - and
the reason was that the test client is ONE COOKIE JAR. The test logged the manager in, read a figure,
logged the cashier in to prove the cashier is refused, and then sent the manager's CSRF token on a
session that was now the cashier's. The product was right; the test was talking to itself.

A sweep of the suite found two more of the same shape, and both were GREEN while proving nothing:
`test_crud_permission_tiers` asserted "cashier can VIEW but NOT edit" against a `data_entry` session,
and `test_a_grant_widens_what_the_api_allows_on_the_next_request` asserted that a grant widened what a
VIEWER could do while the request was answered by the ADMIN, who holds the permission anyway.

So there are two shapes, and this check separates them because they need different answers:

  DEFECT  a request carries one actor's CSRF token after another actor's login replaced the session,
          with no cookie restore in between. The request is answered by the wrong person and the
          assertion is about whoever logged in last. Exit 1.

  WEAK    a request carries no CSRF token after the second login in the same test. It is answered by
          the last actor logged in, which is usually the intent - but nothing in the test says so, and
          "usually the intent" is how the three above passed. The test must answer the question in one
          line: pass the actor's token (the strong answer), or write a comment naming the actor (the
          weak answer). The weak count is PRINTED with its files, so a growth in it is visible.

WHAT IT DOES NOT SEE, named rather than implied: a test that logs in once and asserts a permission is
fine as written and is not this check's subject; a test that builds its own httpx client rather than
using the fixture is out of reach; and a request whose headers are built by a helper function is read
as "no token" because the token is not on the line - the WEAK arm will name it, which is the honest
answer for a check that reads text.

Usage: node-free: python apps/api/scripts/check-test-sessions.py [--plant]
Exit: 0 no defects (weak count printed), 1 at least one defect, 2 nothing was scanned.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

TESTS = Path(__file__).resolve().parent.parent / "tests"
LOGIN = re.compile(r"(\w+)\s*=\s*await\s+_login\(client")
REQUEST = re.compile(r"await client\.(get|post|patch|put|delete)\(")
CSRF = re.compile(r"""X-CSRF-Token["']\s*:\s*(\w+)""")
RESTORE = re.compile(r"client\.cookies\.(update|clear)\(")
# A comment that names the actor, within three lines above the request.
ACTOR_COMMENT = re.compile(
    r"#.*\b(actor|as the|signed in as|logged in as|who|role)\b", re.IGNORECASE
)


def _tests() -> list[tuple[Path, str, str]]:
    found = []
    for path in sorted(TESTS.rglob("test_*.py")):
        src = path.read_text(encoding="utf-8", errors="replace")
        if "_login(client" not in src:
            continue
        parts = re.split(r"\n(?=async def |def )", src)
        for part in parts:
            match = re.match(r"(?:async )?def (test_\w+)", part)
            if match:
                found.append((path, match.group(1), part))
    return found


def _requests(body: str) -> list[tuple[int, str]]:
    """(offset, call text) for every client request, with enough text to read its headers."""
    out = []
    for match in REQUEST.finditer(body):
        # the call's own text: up to the matching close paren at column 0 depth is hard in text, so
        # take the next 400 characters - enough for any header block in this suite.
        out.append((match.start(), body[match.start() : match.start() + 400]))
    return out


def scan(body: str) -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    logins = [(m.start(), m.group(1)) for m in LOGIN.finditer(body)]
    defects: list[tuple[int, str]] = []
    weak: list[tuple[int, str]] = []
    if len(logins) < 2:
        return defects, weak
    for offset, call in _requests(body):
        if offset < logins[1][0]:
            continue
        # which login is in force at this request?
        in_force = [name for start, name in logins if start < offset][-1]
        csrf = CSRF.search(call)
        restored = RESTORE.search(body[logins[1][0] : offset])
        if csrf:
            token = csrf.group(1)
            # A TOKEN FROM THIS TEST'S LOGINS ONLY. Some tests build their whole header dict with a
            # different helper (`manager_env`), and a variable that never came from `_login` is not an
            # actor's session - flagging it would be the check inventing a defect.
            known = {name for _, name in logins}
            if token in known and token != in_force and not restored:
                defects.append((offset, token))
        else:
            line_no = body[:offset].count("\n")
            context = "\n".join(body.split("\n")[max(0, line_no - 3) : line_no + 1])
            if not ACTOR_COMMENT.search(context):
                weak.append((offset, in_force))
    return defects, weak


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plant", action="store_true", help="prove both arms can fail")
    args = parser.parse_args(argv)

    if args.plant:
        planted_defect = (
            "async def test_planted():\n"
            "    a_csrf = await _login(client, one)\n"
            "    b_csrf = await _login(client, two)\n"
            "    await client.get('/x', headers={'X-CSRF-Token': a_csrf})\n"
        )
        planted_weak = (
            "async def test_planted_weak():\n"
            "    a_csrf = await _login(client, one)\n"
            "    b_csrf = await _login(client, two)\n"
            "    await client.get('/y')\n"
        )
        clean = (
            "async def test_planted_clean():\n"
            "    a_csrf = await _login(client, one)\n"
            "    b_csrf = await _login(client, two)\n"
            "    await client.get('/z', headers={'X-CSRF-Token': b_csrf})\n"
        )
        d, w = scan(planted_defect)
        d2, w2 = scan(planted_weak)
        d3, w3 = scan(clean)
        ok = bool(d) and bool(w2) and not d3 and not w3
        print(
            f"plant: defect arm {'caught' if d else 'MISSED'}, weak arm {'caught' if w2 else 'MISSED'}, "
            f"clean arm {'clean' if (not d3 and not w3) else 'FLAGGED'}"
        )
        return 0 if ok else 1

    files = _tests()
    if not files:
        print("check:test-sessions: NOT RUN - no test files were read", file=sys.stderr)
        return 2

    defect_count = 0
    weak_rows: list[str] = []
    for path, name, body in files:
        defects, weak = scan(body)
        rel = path.relative_to(TESTS.parent.parent.parent)
        for offset, token in defects:
            line_no = body[:offset].count("\n") + 1
            print(
                f"  DEFECT  {rel}::{name}:{line_no}  carries {token} after another actor's login "
                f"replaced the session - the request is answered by the wrong person",
                file=sys.stderr,
            )
            defect_count += 1
        for offset, actor in weak:
            line_no = body[:offset].count("\n") + 1
            weak_rows.append(f"{rel}::{name}:{line_no} (answered by {actor})")

    if weak_rows:
        print(
            f"  WEAK    {len(weak_rows)} request(s) carry no token after a switch; each is answered "
            f"by the last actor logged in:"
        )
        for row in weak_rows:
            print(f"            {row}")
    print(
        f"test-sessions: {len(files)} test function(s) read, {defect_count} defect(s), "
        f"{len(weak_rows)} weak request(s) - the weak count is a debt to bring down, not a pass"
    )
    if defect_count:
        print(
            f"\nFAIL: {defect_count} request(s) carry an actor's token after that actor's session was "
            f"replaced. The client fixture is one cookie jar: save it before the switch and restore it "
            f"before the request, or pass the actor's own token.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
