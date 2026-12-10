"""B21 / decision D15ب — the financial-redaction rule has exactly ONE home.

The rule ("who may see margin and cost") is the permission `reports.financial`.
Two copies drift, and the day they disagree the narrower copy hides a field the
wider one still ships. This test fails when a second copy reappears.

WHAT THE GUARD CATCHES — each shape has a probe in `test_probe_*` below, so
deleting the detection fails a test rather than quietly widening the hole:

  A. the permission code spelled out as one literal, anywhere in the
     repository's non-test code (only financial_redaction.py, the shared RBAC
     matrix and the seed it generates may contain it);
  B. the code assembled by `+` chains ("reports." + "financial");
  C. the code assembled by `join([...])` ('.'.join(["reports", "financial"])),
     with '.', '' or '_' as the separator;
  D. the code split into a prefix and a suffix, in one file or in two
     different files ("reports." in one module, `_FIN_PREFIX + "financial"` in
     another);
  E. a function that builds a mapping by keeping or dropping another mapping's
     keys against a literal key set (Python via ast; TypeScript via the
     filter-over-Object.keys/entries shape);
  F. a second SAFE_*_KEYS / ALLOWED_*_KEYS allowlist.

WHAT IT DOES NOT CATCH — do not read the guard as broader than this:

  * prose: documentation and comments may name the rule (they cannot execute);
  * tests: a fixture that spells a literal is not a leak;
  * data files: JSON/YAML/CSV copies of the rule (a role matrix, a policy
    document) are not scanned;
  * a duplicate written in a language or shape outside the two detectors above
    (a SQL view that CASEs on the role, a shell script that greps a role list);
  * a redaction that RENAMES the permission to a new code with the same meaning
    — nothing static can tell that two codes mean the same thing;
  * client display logic that decides visibility from a role name without
    naming the permission at all.

The scan walks the whole repository (installer/, tools/ and any future script
included), because a duplicate rule is just as leaky when it lives outside the
two app directories. The same caught/not-caught list is in
services/financial_redaction.py so the module and its guard cannot drift.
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
JOIN_SEPARATORS = (".", "", "_", "-", " ")
MIN_FRAGMENT = 3


# ---------------------------------------------------------------------------
# detectors — pure functions over (relative path, text) so the probes below can
# feed them synthetic sources without writing into the repository
# ---------------------------------------------------------------------------
def _string_literals(text: str) -> list[str]:
    return [m.group(2) for m in re.finditer(r"""(['"])((?:\\.|(?!\1)[^\\])*)\1""", text)]


def _literal_offenders(files: list[tuple[str, str]]) -> list[str]:
    """A: the permission code as one literal, outside its definition sites."""
    code = financial_redaction.FINANCIAL_PERMISSION
    return [rel for rel, text in files if rel not in PERMISSION_DEFINITION_SITES and code in text]


def _assembly_offenders(files: list[tuple[str, str]]) -> list[str]:
    """B, C, D: the permission code rebuilt at runtime."""
    code = financial_redaction.FINANCIAL_PERMISSION
    offenders: list[str] = []
    prefixes: list[tuple[str, str]] = []
    suffixes: list[tuple[str, str]] = []

    for rel, text in files:
        if rel in PERMISSION_DEFINITION_SITES:
            continue
        # B: "reports." + "financial" (any spacing, any number of pieces)
        for chain in re.finditer(r"""(['"][^'"\n]*['"]\s*\+\s*)+['"][^'"\n]*['"]""", text):
            if code in "".join(_string_literals(chain.group(0))):
                offenders.append(f"{rel}: + chain {' + '.join(_string_literals(chain.group(0)))}")
        # C: '.'.join(["reports", "financial"]) / SEP.join([...])
        for m in re.finditer(r"\.join\(\s*\[([^\]]*)\]\s*\)", text):
            parts = _string_literals(m.group(1))
            if len(parts) >= 2 and any(sep.join(parts) == code for sep in JOIN_SEPARATORS):
                offenders.append(f"{rel}: join([{', '.join(parts)}])")
        # D: a literal that is a proper prefix or suffix of the code
        for literal in set(_string_literals(text)):
            if MIN_FRAGMENT <= len(literal) < len(code):
                if code.startswith(literal):
                    prefixes.append((rel, literal))
                if code.endswith(literal):
                    suffixes.append((rel, literal))

    for pre_rel, pre in prefixes:
        for suf_rel, suf in suffixes:
            if pre + suf == code:
                offenders.append(f"split fragments: {pre!r} ({pre_rel}) + {suf!r} ({suf_rel})")
    return offenders


def _python_filtering_functions(text: str) -> list[str]:
    """E (Python): functions that build a mapping by keeping/dropping another
    mapping's keys against a literal set of key names.

    A bare `x in ALLOWED_STATUSES` validation is not that shape, and neither is
    an allowlist WRITE loop (`for k, v in fields.items(): if k in _EDITABLE:
    setattr(model, k, v)`) — the filter has to produce a filtered copy.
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
    """E (TypeScript): a literal key set plus a membership filter over a
    mapping's KEYS. Iterating entries to sum or validate values is not this
    shape; dropping or blanking fields whose key is in the set is."""
    arrays = re.findall(r"\[([^\]\n]*)\]", text)
    if not any(len(_string_literals(a)) >= 3 for a in arrays):
        return []
    key_filters = [
        r"\.filter\(\s*\(\s*\[\s*\w+\s*\]\s*\)\s*=>\s*!?\w+(\.includes|\.has)\(",
        r"Object\.keys\([^)]*\)\s*\.filter\(\s*\(?\w*\)?\s*=>\s*!?\w+(\.includes|\.has)\(",
        r"for\s*\(\s*const\s+\w+\s+of\s+Object\.keys\(",
        r"Object\.fromEntries\([\s\S]{0,200}\.filter\(\s*\(\s*\[\s*\w+\s*\]\s*\)\s*=>",
    ]
    if any(re.search(p, text) for p in key_filters):
        return ["<key filter over mapping keys>"]
    return []


def _allowlist_offenders(files: list[tuple[str, str]]) -> list[str]:
    """F: a second deny-by-default key allowlist."""
    return [
        rel
        for rel, text in files
        if re.search(r"^_?SAFE_[A-Z_]*KEYS\s*=|^_?ALLOWED_[A-Z_]*KEYS\s*=", text, re.M)
    ]


def _shape_offenders(files: list[tuple[str, str]]) -> list[str]:
    """E: redaction-shaped functions, by suffix."""
    offenders: list[str] = []
    for rel, text in files:
        if rel in PERMISSION_DEFINITION_SITES:
            continue
        suffix = pathlib.Path(rel).suffix
        if suffix == ".py":
            found = _python_filtering_functions(text)
        elif suffix in {".ts", ".tsx", ".mjs", ".js", ".cjs"}:
            found = _ts_filtering_functions(text)
        else:
            found = []
        offenders.extend(f"{rel}: {name}" for name in found)
    return offenders


# ---------------------------------------------------------------------------
# the repository scan
# ---------------------------------------------------------------------------
def _code_files() -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for path in REPO.rglob("*"):
        if path.suffix not in CODE_SUFFIXES or not path.is_file():
            continue
        rel = path.relative_to(REPO)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        out.append((rel.as_posix(), path.read_text(encoding="utf-8", errors="ignore")))
    return out


def test_permission_code_is_declared_in_one_place() -> None:
    offenders = _literal_offenders(_code_files())
    assert offenders == [], (
        "the financial-visibility rule is spelled out somewhere other than its "
        "single definition site; import FINANCIAL_PERMISSION from "
        "services/financial_redaction.py (API) or canSeeFinancial / "
        f"FINANCIAL_PERMISSION from @pharmaos/shared (client): {offenders}"
    )


def test_permission_code_is_not_assembled_at_runtime() -> None:
    offenders = _assembly_offenders(_code_files())
    assert offenders == [], f"the permission code is rebuilt at runtime: {offenders}"


def test_no_second_redaction_shaped_function() -> None:
    offenders = _shape_offenders(_code_files())
    assert offenders == [], (
        "a function that filters fields/params against a literal key set reappeared — "
        "that is the shape of the redaction rule, so it belongs in "
        f"services/financial_redaction.py only: {offenders}"
    )


def test_allowlist_is_defined_once() -> None:
    assert _allowlist_offenders(_code_files()) == [
        "apps/api/src/pharmaos_api/services/financial_redaction.py"
    ], "the redaction allowlist must exist in exactly one module"


def test_mobile_channel_uses_the_shared_function() -> None:
    assert mobile_read.redact_params is financial_redaction.redact_params
    assert not hasattr(
        mobile_read, "SAFE_PARAM_KEYS"
    ), "mobile_read kept a private copy of the allowlist"


# ---------------------------------------------------------------------------
# probes — one per caught shape. Deleting a detector turns one of these red.
# ---------------------------------------------------------------------------
def test_probe_a_plain_literal_is_caught() -> None:
    files = [
        (
            "apps/api/src/pharmaos_api/services/money_redaction.py",
            'PERM = "reports.financial"\n',
        )
    ]
    assert _literal_offenders(files) == ["apps/api/src/pharmaos_api/services/money_redaction.py"]


def test_probe_b_plus_chain_is_caught() -> None:
    files = [("apps/api/src/x.py", 'FIN = "reports." + "financial"\n')]
    assert _assembly_offenders(files), "a + chain spelling the code must be caught"


def test_probe_c_join_assembly_is_caught() -> None:
    files = [("apps/api/src/y.py", '_FIN_PERM = ".".join(["reports", "financial"])\n')]
    assert _assembly_offenders(files), "a join([...]) spelling the code must be caught"


def test_probe_d_split_fragments_in_one_file_are_caught() -> None:
    files = [("apps/api/src/z.py", '_FIN_PREFIX = "reports."\nFIN = _FIN_PREFIX + "financial"\n')]
    assert _assembly_offenders(files), "a prefix/suffix pair in one file must be caught"


def test_probe_d_split_fragments_across_files_are_caught() -> None:
    files = [
        ("apps/api/src/prefix.py", '_FIN_PREFIX = "reports."\n'),
        ("apps/api/src/suffix.py", 'FIN = _FIN_PREFIX + "financial"\n'),
    ]
    assert _assembly_offenders(files), "a prefix/suffix pair split across files must be caught"


def test_probe_e_python_redaction_shape_is_caught() -> None:
    source = (
        "from typing import Any\n"
        "_SAFE_PARAM_KEYS = frozenset({'rule_key', 'severity', 'status'})\n"
        "def _redact_params(params: dict[str, Any] | None, *, can_see: bool) -> dict[str, Any]:\n"
        "    if not params or can_see:\n"
        "        return params or {}\n"
        "    return {k: v for k, v in params.items() if k in _SAFE_PARAM_KEYS}\n"
    )
    assert _python_filtering_functions(source) == ["_redact_params"]


def test_probe_e_typescript_redaction_shape_is_caught() -> None:
    source = (
        "const FIN_KEYS = ['cost', 'margin', 'purchase_price'];\n"
        "export const visible = (row: Record<string, unknown>) =>\n"
        "  Object.fromEntries(Object.entries(row).filter(([k]) => FIN_KEYS.includes(k)));\n"
    )
    assert _ts_filtering_functions(source), "the TS key-filter shape must be caught"


def test_probe_e_validation_and_write_loops_are_not_flagged() -> None:
    validation = (
        "_STATUSES = ('active', 'expired', 'quarantined')\n"
        "def check(status: str) -> bool:\n"
        "    return status in _STATUSES\n"
    )
    write_loop = (
        "_EDITABLE = ('name', 'phone', 'notes')\n"
        "def apply(model, fields):\n"
        "    for key, value in fields.items():\n"
        "        if key in _EDITABLE:\n"
        "            setattr(model, key, value)\n"
    )
    assert _python_filtering_functions(validation) == []
    assert _python_filtering_functions(write_loop) == []


# ---------------------------------------------------------------------------
# behaviour of the one function
# ---------------------------------------------------------------------------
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
