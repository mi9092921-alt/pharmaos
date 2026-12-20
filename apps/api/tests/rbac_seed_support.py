"""Shared readers for the RBAC permission matrix.

Several tests care that a database carries exactly the permissions the code
defines. Reading the counts from the two sources instead of restating them keeps
them honest when a code is added: a literal said 50 while the seed inserted 53
(receivables.view, .collect, .set_limit), and two files disagreed about one
number.

Two sources, one chain:
  packages/shared/src/permissions.ts  (source of truth, hand-edited)
    -> packages/db/seeds/rbac_seed.sql (GENERATED from it, never by hand)
    -> the permissions / role_permissions rows in a database.

The parser below reads the matrix the way the generator does: it resolves
`const` bindings in the same file, so a key written as a computed property
(`[FINANCIAL_PERMISSION]: [...]`) and a value written as a named list are both
counted. Anything it cannot resolve raises instead of being skipped — a reader
that silently drops lines shrinks its own coverage, and then the failing test
blames the seed instead of the reader.
"""

import re
from pathlib import Path

import asyncpg

_TESTS_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _TESTS_DIR.parents[2]
SEED_SQL = _REPO_ROOT / "packages" / "db" / "seeds" / "rbac_seed.sql"
PERMISSIONS_TS = _REPO_ROOT / "packages" / "shared" / "src" / "permissions.ts"

_ROLE_BY_ENUM = {
    "SUPER_ADMIN": "super_admin",
    "BRANCH_MANAGER": "branch_manager",
    "PHARMACIST": "pharmacist",
    "CASHIER": "cashier",
    "DATA_ENTRY": "data_entry",
    "VIEWER": "viewer",
}
_KNOWN_ROLES = frozenset(_ROLE_BY_ENUM.values())
_CODE_RE = re.compile(r"^[a-z0-9_.]+$")
_CONST_DECL_RE = re.compile(
    r"(?:^|\n)[ \t]*(?:export[ \t]+)?const[ \t]+([A-Za-z_$][\w$]*)[ \t]*(?::[^=]*)?=[ \t]*",
)


class PermissionMatrixParseError(AssertionError):
    """The matrix source could not be evaluated. Never skip a line instead."""


def seeded_permission_codes() -> set[str]:
    """The distinct permission codes packages/db/seeds/rbac_seed.sql inserts.

    The seed is generated from packages/shared/src/permissions.ts; the block
    between the permissions insert and the matrix insert is exactly the code
    list, so it is parsed rather than duplicated here.
    """
    sql = SEED_SQL.read_text(encoding="utf-8")
    _, found, tail = sql.partition("INSERT INTO permissions (code)")
    assert found, f"no permission insert found in {SEED_SQL}"
    block = tail.split("INSERT INTO _rbac_matrix", 1)[0]
    codes = set(re.findall(r"\('([a-z0-9_.]+)'\)", block))
    assert codes, f"no permission codes parsed from {SEED_SQL}"
    return codes


def _strip_comments(source: str) -> str:
    """Drop // and /* */ comments, leaving string and template literals intact."""
    out: list[str] = []
    i, n = 0, len(source)
    quote: str | None = None
    while i < n:
        ch = source[i]
        if quote:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(source[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in "'\"`":
            quote = ch
            out.append(ch)
            i += 1
            continue
        if source.startswith("//", i):
            end = source.find("\n", i)
            i = n if end == -1 else end
            continue
        if source.startswith("/*", i):
            end = source.find("*/", i + 2)
            i = n if end == -1 else end + 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _match_bracket(text: str, start: int) -> int:
    """Index of the bracket closing the one at `start` (same kind, nesting aware)."""
    pairs = {"[": "]", "{": "}", "(": ")"}
    opener = text[start]
    closer = pairs[opener]
    depth = 0
    quote: str | None = None
    for i in range(start, len(text)):
        ch = text[i]
        if quote:
            if ch == "\\":
                continue
            if ch == quote:
                quote = None
            continue
        if ch in "'\"`":
            quote = ch
        elif ch == opener:
            depth += 1
        elif ch == closer:
            depth -= 1
            if depth == 0:
                return i
    raise PermissionMatrixParseError(
        f"unbalanced {opener!r} starting at {text[start:start + 40]!r}"
    )


def _split_top_level(text: str) -> list[str]:
    """Split on commas that sit at nesting depth zero."""
    parts: list[str] = []
    depth = 0
    quote: str | None = None
    current: list[str] = []
    for ch in text:
        if quote:
            current.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in "'\"`":
            quote = ch
            current.append(ch)
            continue
        if ch in "[{(":
            depth += 1
        elif ch in "]})":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(current))
            current = []
            continue
        current.append(ch)
    tail = "".join(current).strip()
    if tail:
        parts.append("".join(current))
    return parts


def _const_bindings(source: str) -> dict[str, str]:
    """Every `const NAME = <expr>` in the file, as raw expression text."""
    bindings: dict[str, str] = {}
    for match in _CONST_DECL_RE.finditer(source):
        name = match.group(1)
        start = match.end()
        expr_end = start
        depth = 0
        quote: str | None = None
        while expr_end < len(source):
            ch = source[expr_end]
            if quote:
                if ch == quote:
                    quote = None
                expr_end += 1
                continue
            if ch in "'\"`":
                quote = ch
            elif ch in "[{(":
                depth += 1
            elif ch in "]})":
                depth -= 1
            elif ch == ";" and depth == 0:
                break
            expr_end += 1
        bindings.setdefault(name, source[start:expr_end].strip())
    return bindings


def _permissions_body(source: str) -> str:
    """The object literal assigned to PERMISSIONS."""
    marker = re.search(r"export[ \t]+const[ \t]+PERMISSIONS[^=]*=[ \t]*\{", source)
    if not marker:
        raise PermissionMatrixParseError("no `export const PERMISSIONS = {` declaration found")
    brace = source.index("{", marker.start())
    return source[brace + 1 : _match_bracket(source, brace)]


def _eval_string(expr: str, bindings: dict[str, str], label: str, seen: frozenset[str]) -> str:
    text = expr.strip()
    if len(text) >= 2 and text[0] in "'\"`" and text[-1] == text[0]:
        return text[1:-1]
    if re.fullmatch(r"[A-Za-z_$][\w$]*", text):
        if text in seen:
            raise PermissionMatrixParseError(f"circular const reference {text!r} in {label}")
        if text not in bindings:
            raise PermissionMatrixParseError(
                f"{label}: cannot resolve {text!r} — it is not a const in this file"
            )
        return _eval_string(bindings[text], bindings, label, seen | {text})
    raise PermissionMatrixParseError(f"{label}: cannot evaluate {text!r} as a permission code")


def _eval_roles(expr: str, bindings: dict[str, str], label: str, seen: frozenset[str]) -> list[str]:
    text = expr.strip()
    if text.startswith("["):
        if _match_bracket(text, 0) != len(text) - 1:
            raise PermissionMatrixParseError(f"{label}: trailing text after role list in {text!r}")
        roles: list[str] = []
        for item in _split_top_level(text[1:-1]):
            if not item.strip():
                continue
            roles.extend(_eval_roles(item, bindings, label, seen))
        return roles
    if re.fullmatch(r"SystemRole\.[A-Z_]+", text):
        enum = text.split(".", 1)[1]
        if enum not in _ROLE_BY_ENUM:
            raise PermissionMatrixParseError(f"{label}: unknown SystemRole.{enum}")
        return [_ROLE_BY_ENUM[enum]]
    if text in _KNOWN_ROLES:
        return [text]
    if len(text) >= 2 and text[0] in "'\"" and text[-1] == text[0]:
        role = text[1:-1]
        if role not in _KNOWN_ROLES:
            raise PermissionMatrixParseError(f"{label}: {role!r} is not a system role")
        return [role]
    if re.fullmatch(r"[A-Za-z_$][\w$]*", text):
        if text in seen:
            raise PermissionMatrixParseError(f"circular const reference {text!r} in {label}")
        if text not in bindings:
            raise PermissionMatrixParseError(
                f"{label}: cannot resolve role list {text!r} — it is not a const in this file"
            )
        return _eval_roles(bindings[text], bindings, label, seen | {text})
    raise PermissionMatrixParseError(f"{label}: cannot evaluate {text!r} as a role list")


def matrix_from_source(source: str, label: str = "<matrix source>") -> set[tuple[str, str]]:
    """The (role, permission) pairs a permissions.ts source declares.

    Keys and values may be literals or consts declared in the same file, which is
    what the seed generator evaluates at runtime. Every entry must resolve; a
    line the reader cannot evaluate raises instead of quietly shrinking the
    matrix it returns.
    """
    text = _strip_comments(source)
    bindings = _const_bindings(text)
    body = _permissions_body(text)
    pairs: set[tuple[str, str]] = set()
    entries = [part for part in _split_top_level(body) if part.strip()]
    if not entries:
        raise PermissionMatrixParseError(f"{label}: PERMISSIONS is empty")
    for entry in entries:
        stripped = entry.strip()
        key_text, sep, value_text = stripped.partition(":")
        if not sep:
            raise PermissionMatrixParseError(f"{label}: entry has no key/value colon: {stripped!r}")
        key_text = key_text.strip()
        computed = key_text.startswith("[") and key_text.endswith("]")
        if computed:
            key_text = key_text[1:-1]
        code = _eval_string(key_text, bindings, label, frozenset())
        if not _CODE_RE.match(code):
            raise PermissionMatrixParseError(f"{label}: {code!r} is not a permission code")
        roles = _eval_roles(value_text, bindings, label, frozenset())
        if not roles:
            raise PermissionMatrixParseError(f"{label}: permission {code} grants no role")
        for role in roles:
            pairs.add((role, code))
    return pairs


def code_permission_matrix() -> set[tuple[str, str]]:
    """The (role, permission) matrix declared by packages/shared/src/permissions.ts."""
    pairs = matrix_from_source(
        PERMISSIONS_TS.read_text(encoding="utf-8"), label=str(PERMISSIONS_TS)
    )
    assert pairs, f"no permissions parsed from {PERMISSIONS_TS}"
    return pairs


async def fetch_permission_codes(dsn: str) -> set[str]:
    """The permission codes actually present in a database."""
    conn = await asyncpg.connect(dsn)
    try:
        rows = await conn.fetch("SELECT code FROM permissions")
    finally:
        await conn.close()
    return {str(row["code"]) for row in rows}
