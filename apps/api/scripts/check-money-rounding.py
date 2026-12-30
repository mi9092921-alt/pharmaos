"""Fail when a money rounding relies on the interpreter's default.

`docs/money-rounding.md` states the rule and forbids the default by name: every money `quantize`
names `rounding=ROUND_HALF_UP`, because Python's `Decimal.quantize` defaults to ROUND_HALF_EVEN and
half-even on a piaster is not what a cashier, an accountant or a printed receipt expects.

Until this file existed, nothing failed when a code path ignored that sentence. The oversold
variance reader relied on the default for its row value while the SQL aggregate it was compared
against rounded half away from zero, so ten rows of 4.1650 printed 4.16 each under a 41.70 total -
and the document saying it could not happen was a sentence, not a gate. A rule enforced by nothing
is how a defect reaches production with a document that says it is impossible.

WHAT THIS CHECK IS NOT: it does not prove the value is right, only that the rounding mode is
stated. A file may state half-up and still round the wrong quantity, which is what the arithmetic
assertions in the capture harness are for. Two checks, two different failures.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"


def _const(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


MONEY = "0.01"
# A quantity rounded to three places through the same default is the same mistake in a different
# unit: a thousandth of a pack is still a decision about where to stop, and the document's rule is
# "no code path may rely on the interpreter default", not "no money code path".
QUANTITY = "0.001"


def money_exponent(node: ast.Call) -> bool | None:
    """True when the exponent is a money or quantity one, None when it is not a literal at all.

    THE HELPER THAT TAKES ITS EXPONENT AS A PARAMETER is how a real site escaped the first version of
    this check: `_q(value, quant)` in receipt_price_service quantizes to whatever it is handed, so a
    constant-only scan saw nothing while the function rounded every price in the file through the
    interpreter default. A non-literal exponent is not evidence of innocence - it is evidence that
    this check cannot see, which is a failure of the check, not a pass for the code.
    """
    if not node.args:
        return None
    arg = node.args[0]
    if isinstance(arg, ast.Call):
        func = arg.func
        name = getattr(func, "id", getattr(func, "attr", ""))
        if name == "Decimal" and bool(arg.args):
            const = _const(arg.args[0])
            if const is None:
                return None
            return const in (MONEY, QUANTITY)
        return None
    const = _const(arg)
    if const is None:
        return None
    return const in (MONEY, QUANTITY)


def offenders(path: Path) -> list[tuple[int, str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if getattr(node.func, "attr", None) != "quantize":
            continue
        kind = money_exponent(node)
        if kind is False:
            continue
        if not any(kw.arg == "rounding" for kw in node.keywords):
            why = "" if kind else "  [exponent is not a literal: this check cannot see what it rounds]"
            found.append((node.lineno, ast.unparse(node)[:110] + why))
    return found


def main() -> int:
    bad: list[tuple[Path, int, str]] = []
    files = sorted(SRC.rglob("*.py"))
    for path in files:
        for line, text in offenders(path):
            bad.append((path, line, text))
    if bad:
        print(f"FAIL: {len(bad)} money rounding(s) rely on the interpreter default")
        print("      docs/money-rounding.md: every money quantize names rounding=ROUND_HALF_UP")
        for path, line, text in bad:
            print(f"  {path.relative_to(SRC.parent)}:{line}: {text}")
        return 1
    print(f"OK: {len(files)} files, every money quantize names its rounding mode")
    return 0


if __name__ == "__main__":
    sys.exit(main())
