"""Two definitions of one name in one module, which ruff's F811 does not catch.

The defect this exists for: a function defined twice at module level leaves the earlier definition
dead and the later one winning, silently. The suite stays green because the second definition is the
one every call site gets, and nothing in the import graph changes. In an API that is a bug class, not
a style one - a route handler, a serializer or a permission check can be replaced by a later copy and
the only evidence is a diff nobody reads.

Why not ruff: F811 fires on an import shadowed by a later binding, which is what the 19 hits in this
tree are (a fixture imported so pytest can resolve it, then named again as a test parameter). It does
not fire on two functions of the same name, which is the shape this check is for. Measured, not
assumed: a module with `def f()` twice passes `ruff check --select F811` clean.

Reports every duplicate at module level - functions, async functions and classes - with both line
numbers, and exits 1 if there is one.

A file that does not parse is NOT a duplicate, and the first version of this script said it was: the
SyntaxError was appended to the same list as the duplicates and the summary read "duplicate
definitions: 1 in 480 file(s)" for a tree whose only problem was one file this parser could not read.
That is the failure mode this check exists to prevent, one layer up - a confident wrong answer where
the honest one is "I could not tell" - and it happened in earnest: a run with the wrong interpreter
(3.10 against a tree using PEP 695 generics) reported a duplicate that does not exist. So a parse
failure is counted and reported separately, and it exits 2, which no duplicate ever does.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

KINDS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def duplicates(path: Path) -> tuple[list[str], str | None]:
    """The duplicates in one file, and separately why the file could not be read at all."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except SyntaxError as exc:  # a file that does not parse is someone else's red, not this check's
        return [], f"{path}: cannot parse: {exc}"
    seen: dict[str, int] = {}
    found: list[str] = []
    for node in tree.body:
        if not isinstance(node, KINDS):
            continue
        # AN @overload STUB IS NOT A DEFINITION. typing.overload declares a signature the implementation
        # below must satisfy; the stub itself is never bound at runtime, so a module with two stubs and
        # one implementation has exactly one definition of the name - which is the thing this check is
        # about. Measured 28 Dec 2026: hide_cost_fields gained two overloads in routers/inventory.py and
        # this check reported "defined at line 78 and again at line 84" on a module whose runtime has one
        # function. The skip is narrow on purpose: only a node decorated with typing.overload is passed
        # over, and the implementation below it still records its line, so a REAL second definition after
        # an overload block is caught as before.
        if any(
            (isinstance(d, ast.Name) and d.id == 'overload')
            or (isinstance(d, ast.Attribute) and d.attr == 'overload')
            for d in node.decorator_list
        ):
            continue
        name = node.name
        if name in seen:
            found.append(f"{path}: {name} defined at line {seen[name]} and again at line {node.lineno}")
        else:
            seen[name] = node.lineno
    return found, None


def main(argv: list[str]) -> int:
    roots = [Path(a) for a in argv[1:]] or [Path("src")]
    problems: list[str] = []
    unreadable: list[str] = []
    files = 0
    for root in roots:
        # A ROOT THAT IS NOT THERE IS NOT A CLEAN ROOT. Run from the repository root with no argument,
        # this check used to walk a `src` directory that does not exist, count zero files and print
        # "none in 0 file(s)", exit 0 - a green verdict about a population of nothing. That is the same
        # defect as a gate wired into a list nothing reads, one layer down: the instrument could not
        # look and reported success. Measured 30 Dec 2026 on 121be66e.
        if not root.exists():
            unreadable.append(f"{root}: no such directory - this check measured nothing there")
            continue
        for path in sorted(root.rglob("*.py")):
            files += 1
            found, parse_error = duplicates(path)
            problems.extend(found)
            if parse_error is not None:
                unreadable.append(parse_error)
    for line in unreadable:
        print(line)
    for problem in problems:
        print(problem)
    # Exit 2, and a sentence that says "cannot tell" rather than a count of duplicates. A tree this
    # check could not read has not been judged, and the number of duplicates in it is unknown - not
    # zero, and not the number of files it failed to open.
    if unreadable:
        print(f"duplicate definitions: cannot tell - {len(unreadable)} path(s) could not be read or parsed")
        return 2
    # ZERO FILES IS NOT A CLEAN TREE. A walk that found nothing has judged nothing, and "none in 0
    # file(s)" reads to a human as a pass. It exits 2, the code this script already uses for "cannot
    # tell", because that is exactly what it means.
    if files == 0:
        print(
            f"duplicate definitions: nothing measured - 0 .py file(s) under "
            f"{', '.join(str(root) for root in roots)}; run it with the source tree as its argument"
        )
        return 2
    if problems:
        print(f"duplicate definitions: {len(problems)} in {files} file(s)")
        return 1
    print(f"duplicate definitions: none in {files} file(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
