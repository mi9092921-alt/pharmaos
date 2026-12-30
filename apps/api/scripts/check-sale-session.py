#!/usr/bin/env python3
"""Every test that rings a sale opens a drawer first.

Since 17 Dec a sale is refused without an open cash session (E-CSH-005), and a test
whose sale is refused usually still PASSES: the assertion that would have noticed is
often not the one the file was written around. That is how test_wave1_crash_safety.py
spent a night green while never reaching a crash - its sale got a 409, the invoice the
crash test needed was never created, and the CancelledError that followed looked like
the crash simulation.

A CHECK THAT CLEARS THE FILE IT WAS BUILT FOR IS WORSE THAN NO CHECK, BECAUSE IT WILL
BE TRUSTED. The first version of this walked the file's own text and missed every
session opened through an imported fixture; the second followed imported modules and
cleared test_wave1_crash_safety.py itself, because the modules it imports contain
session calls inside their own tests. So this version resolves SYMBOLS: a function is
session-opening when its own body opens a session or it calls something that does, and
a file passes only when a function it actually defines, calls or takes as a fixture is
session-opening. Mentions do not count. Imports of a module do not count.

The three ways a session gets opened, all resolved the same way: a direct call
(drawer_support.open_drawer, cashier_service.open_session, till_service...), the HTTP
route /api/v1/cashier/sessions/open, and a pytest fixture that does either and is taken
as a parameter - looked up in the file, in its sibling modules and in conftest.py.

A file may opt out in the file, where its reader will see it:

    # sale-session-ok: owns the drawer gate and must sell with no drawer to prove the refusal

The marker lives beside the test that sells rather than in a list in this script,
because an exemption in a script drifts from the file it is about and the next reader
of the test never learns why it is allowed.
"""
from __future__ import annotations

import ast
import pathlib
import re
import sys

TESTS = pathlib.Path(__file__).resolve().parent.parent / "tests"

SALE_ROUTES = ("/api/v1/pos/sale",)
SESSION_CALLS = {
    "open_drawer",
    "open_drawer_for_username",
    "open_session",
}
SESSION_ATTRS = {
    ("cashier_service", "open_session"),
    ("drawer_support", "open_drawer"),
    ("drawer_support", "open_drawer_for_username"),
}
SESSION_ROUTE = "/api/v1/cashier/sessions/open"
MARKER = "sale-session-ok:"


def _calls_in(node: ast.AST) -> tuple[set[str], set[tuple[str, str]], bool]:
    """Names, dotted names and route strings used inside a node."""
    plain: set[str] = set()
    dotted: set[tuple[str, str]] = set()
    route = False
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call):
            f = sub.func
            if isinstance(f, ast.Name):
                plain.add(f.id)
            elif isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
                dotted.add((f.value.id, f.attr))
        elif isinstance(sub, ast.Constant) and isinstance(sub.value, str):
            if SESSION_ROUTE in sub.value:
                route = True
    return plain, dotted, route


def _opens_session(node: ast.AST) -> bool:
    plain, dotted, route = _calls_in(node)
    return bool(plain & SESSION_CALLS or dotted & SESSION_ATTRS or route)


REQUEST_CALLS = {"post", "get", "put", "patch", "request"}


def _rings_a_sale(tree: ast.Module, text: str) -> bool:
    """True when the file CALLS the sale route or the sale service, not merely names it."""
    if "create_sale(" in text:
        return True
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        if name not in REQUEST_CALLS:
            continue
        for arg in list(node.args) + [kw.value for kw in node.keywords]:
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                if any(route in arg.value for route in SALE_ROUTES):
                    return True
    return False


def _functions(tree: ast.Module) -> dict[str, ast.AST]:
    out: dict[str, ast.AST] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out[node.name] = node
    return out


def main() -> int:
    modules: dict[pathlib.Path, ast.Module] = {}
    for path in sorted(TESTS.rglob("*.py")):
        try:
            modules[path] = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError as exc:  # a file that will not parse is its own failure
            print(f"FAIL: {path} does not parse: {exc}")
            return 1

    # A function is identified by its FILE and its name, not by its name alone. The first
    # version of this keyed on the name across the whole tree, and `_sale` is defined in a
    # dozen files - so test_wave1_crash_safety.py's own `_sale`, which opens nothing, was
    # resolved to another file's `_sale`, which does, and the check cleared the exact file
    # it exists for. Same-name-different-function is the whole hazard here.
    per_file: dict[pathlib.Path, dict[str, ast.AST]] = {p: _functions(t) for p, t in modules.items()}

    # What each file imports from another test module, so a call to an imported name can be
    # followed to the definition the file actually means.
    imported: dict[pathlib.Path, dict[str, pathlib.Path]] = {}
    import_re = re.compile(r"^\s*from\s+(?:tests\.)?(test_[A-Za-z0-9_]+)\s+import\s+([^\n(]+|\()", re.MULTILINE)
    for path, tree in modules.items():
        mapping: dict[str, pathlib.Path] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[-1].startswith("test_"):
                target = TESTS / f"{node.module.split('.')[-1]}.py"
                if target in modules:
                    for alias in node.names:
                        mapping[alias.asname or alias.name] = target
        imported[path] = mapping

    def resolve(path: pathlib.Path, name: str) -> tuple[pathlib.Path, str] | None:
        """The (file, name) a call to `name` inside `path` actually means.

        Follows re-exports: test_parked_sales_w2.py imports `_env` from a third module and
        passes it on, so a one-hop lookup finds nothing and the file looks like it opens no
        session. The chain is followed until the name lands on a definition or runs out.
        """
        seen: set[tuple[pathlib.Path, str]] = set()
        current = path
        while True:
            if (current, name) in seen:
                return None
            seen.add((current, name))
            if name in per_file.get(current, {}):
                return current, name
            nxt = imported.get(current, {}).get(name)
            if nxt is None:
                return None
            current = nxt

    # Fixpoint over (file, name): a function opens a session if its body does, or it calls
    # something that resolves to one that does.
    opening: set[tuple[pathlib.Path, str]] = {
        (path, name) for path, fns in per_file.items() for name, node in fns.items() if _opens_session(node)
    }
    changed = True
    while changed:
        changed = False
        for path, fns in per_file.items():
            for name, node in fns.items():
                if (path, name) in opening:
                    continue
                plain, dotted, _ = _calls_in(node)
                for called in plain | {a for _, a in dotted}:
                    hit = resolve(path, called)
                    if hit is not None and hit in opening:
                        opening.add((path, name))
                        changed = True
                        break

    offenders: list[str] = []
    checked = 0
    for path, tree in modules.items():
        if not path.name.startswith("test_"):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        # A file that NAMES the sale route is not a file that rings a sale: the route
        # introspection tests assert "/api/v1/pos/sale" is in the OpenAPI paths, and they
        # never call it. So the route only counts when it is an argument to a request call.
        if not _rings_a_sale(tree, text):
            continue
        checked += 1
        if MARKER in text:
            continue
        own = _functions(tree)
        # a function this file defines that opens a session (directly or through a helper)
        if any((path, name) in opening for name in own):
            continue
        # a session-opening function this file calls, resolved to the definition it means
        hit_call = False
        for node in own.values():
            plain, dotted, _ = _calls_in(node)
            for called in plain | {a for _, a in dotted}:
                r = resolve(path, called)
                if r is not None and r in opening:
                    hit_call = True
                    break
            if hit_call:
                break
        if hit_call:
            continue
        # a fixture this file takes as a parameter - including one defined in conftest.py
        # or in a sibling module - that opens a session
        params: set[str] = set()
        for node in own.values():
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                params |= {a.arg for a in node.args.args + node.args.kwonlyargs}
        # A fixture the file IMPORTS from a sibling test module is a fixture it takes: the
        # suite's own idiom imports the sale builders and the drawer fixture from
        # test_skeleton_sale rather than copying them, and this check named two files by that
        # shape. Resolve the parameter name the same way a called name is resolved, so the
        # fixture is found where it is defined.
        def _fixture_opens(p: str) -> bool:
            if (path, p) in opening or (TESTS / "conftest.py", p) in opening:
                return True
            r = resolve(path, p)
            return r is not None and r in opening

        if any(_fixture_opens(p) for p in params):
            continue
        offenders.append(str(path.relative_to(TESTS)))

    print(f"sale-session check: {checked} test file(s) ring a sale")
    if offenders:
        print("FAIL: these files ring a sale and never open a drawer, so their sale is")
        print("      refused with E-CSH-005 and whatever they assert about it is not tested:")
        for name in offenders:
            print(f"  {name}")
        print(f"      Open the session first - call drawer_support.open_drawer or")
        print(f"      open_drawer_for_username, post {SESSION_ROUTE}, or take a")
        print("      fixture that does - or write a '# sale-session-ok: <reason>' comment")
        print("      in the file beside the test that sells.")
        print("      This check prefers a false positive to a silent green: a file it names")
        print("      by mistake gets read, and a file it lets through does not.")
        return 1
    print("sale-session check: OK - every file that rings a sale opens a session first")
    return 0


if __name__ == "__main__":
    sys.exit(main())
