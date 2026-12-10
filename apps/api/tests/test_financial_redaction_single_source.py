"""B21 / decision D15ب — the financial-redaction rule has exactly ONE home.

The rule ("who may see margin and cost") is the permission `reports.financial`.
Two copies drift, and the day they disagree the narrower copy hides a field the
wider one still ships. This test fails when a second copy reappears, and it
looks for the SHAPE of the rule rather than for the names the single-source
module happens to use:

  1. the permission code, spelled out anywhere in the repo's non-test code;
  2. the same code assembled by concatenation ("reports." + "financial"), or
     left behind as its two fragments in one file;
  3. any function that builds a mapping by keeping or dropping another
     mapping's keys against a literal set of key names — the shape of a
     redaction function, whatever it is called and whatever the allowlist is
     named;
  4. a second allowlist definition (SAFE_*_KEYS / ALLOWED_*_KEYS);
  5. the mobile channel holding its own copy instead of importing the shared one.

The scan walks the whole repository (installer/, tools/ and any future script
included), because a duplicate rule is just as leaky when it lives outside the
two app directories. It does not scan documentation or tests: prose and test
fixtures cannot execute a rule. That scope is stated in
services/financial_redaction.py so the guard does not overclaim.
"""

from __future__ import annotations

import ast
import pathlib
import re

import pytest

from pharmaos_api.services import financial_redaction, mobile_read

REPO = pathlib.Path(__file__).resolve().parents[3]

# Where the code string is allowed to be spelled out.
PERMISSION_DEFINITION_SITES = {
    "apps/api/src/pharmaos_api/services/financial_redaction.py",
    "packages/shared/src/permissions.ts",  # the RBAC matrix (code-defined source)
    "packages/db/seeds/rbac_seed.sql",  # generated FROM permissions.ts
}

CODE_SUFFIXES = {".py", ".ts", ".tsx", ".mjs", ".js", ".cjs", ".sql", ".ps1", ".sh", ".bat"}
SKIP_DIRS = {
    "node_modules",
    "__pycache__",
    ".next",
    ".venv",
    "venv",
    "dist",
    "build",
    ".git",
    ".turbo",
    ".husky",
    "site-packages",
    "tests",  # tests legitimately spell literals; a rule copy there is not a leak
}
# Fragments of the permission code: seeing both in one code file means the code
# was assembled at runtime instead of imported.
FRAGMENT_PAIRS = (('"reports."', "'reports.'"), ('"financial"', "'financial'"))


def _code_files() -> list[pathlib.Path]:
    out: list[pathlib.Path] = []
    for path in REPO.rglob("*"):
        if path.suffix not in CODE_SUFFIXES or not path.is_file():
            continue
        rel = path.relative_to(REPO)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        out.append(path)
    return out


def _rel(path: pathlib.Path) -> str:
    return path.relative_to(REPO).as_posix()


def _string_literals(text: str) -> list[str]:
    return [m.group(2) for m in re.finditer(r"""(['"])((?:\\.|(?!\1)[^\\])*)\1""", text)]


# --- 1. the permission code, spelled out -------------------------------------
def test_permission_code_is_declared_in_one_place() -> None:
    offenders = [
        _rel(p)
        for p in _code_files()
        if _rel(p) not in PERMISSION_DEFINITION_SITES
        and "reports.financial" in p.read_text(encoding="utf-8", errors="ignore")
    ]
    assert offenders == [], (
        "the financial-visibility rule is spelled out somewhere other than its "
        "single definition site; import FINANCIAL_PERMISSION from "
        "services/financial_redaction.py (API) or canSeeFinancial / "
        f"FINANCIAL_PERMISSION from @pharmaos/shared (client): {offenders}"
    )


# --- 2. the same code assembled at runtime -----------------------------------
def test_permission_code_is_not_assembled_by_concatenation() -> None:
    offenders: list[str] = []
    for path in _code_files():
        rel = _rel(path)
        if rel in PERMISSION_DEFINITION_SITES:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for chain in re.finditer(r"""(['"][^'"\n]*['"]\s*\+\s*)+['"][^'"\n]*['"]""", text):
            if financial_redaction.FINANCIAL_PERMISSION in "".join(
                _string_literals(chain.group(0))
            ):
                offenders.append(f"{rel}: {chain.group(0).strip()}")
        for pair in FRAGMENT_PAIRS:
            if all(frag in text for frag in pair):
                offenders.append(f"{rel}: permission code split into fragments")
    assert offenders == [], f"the permission code is rebuilt at runtime: {offenders}"


# --- 3. the shape of a redaction function ------------------------------------
def _python_filtering_functions(text: str) -> list[str]:
    """Functions that build a mapping by keeping/dropping another mapping's
    keys against a literal set of key names.

    A bare `x in ALLOWED_STATUSES` validation is not that shape: the filter has
    to iterate a mapping's items/keys and select fields by membership.
    """
    try:
        tree = ast.parse(text)
    except SyntaxError:  # pragma: no cover - a broken file is another test's problem
        return []

    def _literal_collection(value: ast.AST) -> list[str]:
        """`{...}`, `[...]`, `(...)` and the frozenset()/set()/tuple() wrappers."""
        if isinstance(value, ast.Call) and value.args:
            return _literal_collection(value.args[0])
        if isinstance(value, (ast.Set, ast.List, ast.Tuple)):
            return [
                e.value
                for e in value.elts
                if isinstance(e, ast.Constant) and isinstance(e.value, str)
            ]
        return []

    def literal_key_sets(node: ast.AST) -> set[str]:
        names: set[str] = set()
        for sub in ast.walk(node):
            if isinstance(sub, ast.Assign) and len(_literal_collection(sub.value)) >= 3:
                names.update(t.id for t in sub.targets if isinstance(t, ast.Name))
        return names

    module_sets = literal_key_sets(tree)
    hits: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        key_sets = module_sets | literal_key_sets(node)
        if not key_sets:
            continue
        for sub in ast.walk(node):
            if isinstance(sub, ast.DictComp):
                iterates = any(
                    isinstance(g.iter, ast.Call)
                    and isinstance(g.iter.func, ast.Attribute)
                    and g.iter.func.attr in {"items", "keys"}
                    for g in sub.generators
                )
            elif isinstance(sub, ast.For):
                # An allowlist WRITE loop (`for k, v in fields.items(): if k in
                # _EDITABLE: setattr(model, k, v)`) has the same membership test
                # but builds no filtered copy — it is not a redaction.
                if any(
                    isinstance(n, ast.Call)
                    and isinstance(n.func, ast.Name)
                    and n.func.id == "setattr"
                    for n in ast.walk(sub)
                ):
                    continue
                iterates = (
                    isinstance(sub.iter, ast.Call)
                    and isinstance(sub.iter.func, ast.Attribute)
                    and sub.iter.func.attr in {"items", "keys"}
                )
            else:
                continue
            membership = any(
                isinstance(n, ast.Compare)
                and any(isinstance(op, (ast.In, ast.NotIn)) for op in n.ops)
                and any(isinstance(c, ast.Name) and c.id in key_sets for c in n.comparators)
                for n in ast.walk(sub)
            )
            if iterates and membership:
                hits.append(node.name)
                break
    return hits


def _ts_filtering_functions(text: str) -> list[str]:
    """A literal key set plus a membership filter applied to a mapping's KEYS.

    Iterating entries to sum or validate values is not this shape; dropping or
    blanking fields whose KEY is in the set is.
    """
    arrays = re.findall(r"\[([^\]\n]*)\]", text)
    has_key_set = any(len(_string_literals(a)) >= 3 for a in arrays)
    if not has_key_set:
        return []
    key_filters = [
        r"\.filter\(\s*\(\s*\[\s*\w+\s*\]\s*\)\s*=>\s*!?\w+(\.includes|\.has)\(",
        r"Object\.keys\([^)]*\)\s*\.filter\(\s*\(?\w*\)?\s*=>\s*!?\w+(\.includes|\.has)\(",
        r"for\s*\(\s*const\s+\w+\s+of\s+Object\.keys\(",
        r"Object\.fromEntries\([\s\S]{0,200}\.filter\(\s*\(\s*\[\s*\w+\s*\]\s*\)\s*=>",
    ]
    return (
        ["<key filter over mapping keys>"] if any(re.search(p, text) for p in key_filters) else []
    )


def test_no_second_redaction_shaped_function() -> None:
    offenders: list[str] = []
    for path in _code_files():
        rel = _rel(path)
        if rel in PERMISSION_DEFINITION_SITES:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if path.suffix == ".py":
            found = _python_filtering_functions(text)
        elif path.suffix in {".ts", ".tsx", ".mjs", ".js", ".cjs"}:
            found = _ts_filtering_functions(text)
        else:
            found = []
        offenders.extend(f"{rel}: {name}" for name in found)
    assert offenders == [], (
        "a function that filters fields/params against a literal key set reappeared — "
        "that is the shape of the redaction rule, so it belongs in "
        f"services/financial_redaction.py only: {offenders}"
    )


# --- 4. one allowlist --------------------------------------------------------
def test_allowlist_is_defined_once() -> None:
    allowlist_defs = [
        _rel(p)
        for p in _code_files()
        if re.search(
            r"^_?SAFE_[A-Z_]*KEYS\s*=|^_?ALLOWED_[A-Z_]*KEYS\s*=",
            p.read_text(encoding="utf-8", errors="ignore"),
            re.M,
        )
    ]
    assert allowlist_defs == [
        "apps/api/src/pharmaos_api/services/financial_redaction.py"
    ], f"the redaction allowlist must exist in exactly one module, found: {allowlist_defs}"
    # No name-based rule for the function itself: `_redact_line` in cli.py
    # redacts log lines and is a different thing. The shape rule above is what
    # catches a re-implementation, whatever it is called.


# --- 5. the mobile channel uses the shared function --------------------------
def test_mobile_channel_uses_the_shared_function() -> None:
    assert mobile_read.redact_params is financial_redaction.redact_params
    assert not hasattr(
        mobile_read, "SAFE_PARAM_KEYS"
    ), "mobile_read kept a private copy of the allowlist"


# --- behaviour of the one function -------------------------------------------
@pytest.mark.parametrize(
    ("can_see", "expected"),
    [
        (False, {"rule_key": "low_stock", "days_left": 3}),
        (True, {"rule_key": "low_stock", "days_left": 3, "cost": "12.50", "margin": "3.10"}),
    ],
)
def test_deny_by_default_survives_the_move(can_see: bool, expected: dict[str, object]) -> None:
    params = {"rule_key": "low_stock", "days_left": 3, "cost": "12.50", "margin": "3.10"}
    assert financial_redaction.redact_params(params, can_see_financial=can_see) == expected


def test_redact_fields_blanks_money_columns_only() -> None:
    row = {"medication": "Panadol", "purchase_price": "10.00", "margin_percent": "12.5"}
    assert financial_redaction.redact_fields(
        row, fields=("purchase_price", "margin_percent"), can_see_financial=False
    ) == {"medication": "Panadol", "purchase_price": None, "margin_percent": None}
    assert (
        financial_redaction.redact_fields(row, fields=("purchase_price",), can_see_financial=True)
        == row
    )
