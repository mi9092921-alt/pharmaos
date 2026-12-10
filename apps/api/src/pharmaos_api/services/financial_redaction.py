"""Financial redaction — THE single source of truth (decision D15ب, backlog B21).

One rule decides who may see money numbers that are not theirs to see: the
recipient holds `reports.financial`. It is applied at read/delivery time on
every channel (mobile, web pages, desktop delivery), never re-implemented in a
client. Two copies of this rule are a permanent leak: the day they disagree,
the narrower copy hides a field the wider one still ships.

Consumers:
  - `services/mobile_read.py` (the mobile channel) — imports `redact_params`
    and `can_see_financial` from here; it owns no allowlist of its own.
  - `routers/reports.py` — builds its permission dependency from
    `FINANCIAL_PERMISSION`, so the code string exists in exactly one place.
  - `tests/test_financial_redaction_single_source.py` fails if a second copy of
    the rule reappears. What it covers, precisely, and what it does not:

    COVERS, anywhere in the repository's non-test code (apps/, packages/,
    installer/, tools/, any future script):
      * the permission code spelled out (only this module, the shared RBAC
        matrix and the seed it generates may contain it);
      * the same code assembled at runtime ("reports." + "financial", or the two
        fragments left in one file);
      * a function that builds a mapping by keeping/dropping another mapping's
        keys against a literal set of key names (Python via ast: dict
        comprehension or items()/keys() loop with a membership test; TypeScript
        via the filter-over-Object.keys/entries shape);
      * a second SAFE_*_KEYS / ALLOWED_*_KEYS allowlist.

    DOES NOT COVER, and should not be read as covering:
      * prose: documentation and comments may name the rule (docs are not code);
      * tests: a test fixture that spells a literal is not a leak;
      * a duplicate written in a language or shape outside the two detectors
        above — e.g. a SQL view that CASEs on the role, a shell script that
        greps a role list, a rule expressed as a permission matrix copy in
        another package's data file;
      * a redaction that renames the permission (a new code with the same
        meaning) — nothing static can tell that two codes mean the same thing;
      * client-side display logic that decides visibility from a role name
        without naming the permission at all.

Deny-by-default: a key that is not on the allowlist is dropped for a caller
without `reports.financial`. Adding a field to a redacted payload therefore
hides it by default instead of leaking it by default.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.deps import user_has_permission

# The one permission that means "may see margin, cost and other money data".
# Transcribed once; every channel references this constant.
FINANCIAL_PERMISSION = "reports.financial"

# Deny-by-default allowlist for alert/notification params. A key not listed
# here is dropped unless the caller holds FINANCIAL_PERMISSION.
SAFE_PARAM_KEYS = frozenset(
    {
        "rule_key",
        "severity",
        "status",
        "bucket",
        "days",
        "days_left",
        "reason",
        "entity_type",
        "quantity",
        "count",
        "threshold",
        "expiry_date",
        "medication_name",
    }
)


def redact_params(params: dict[str, Any] | None, *, can_see_financial: bool) -> dict[str, Any]:
    """Keep only allowlisted param keys for a caller who may not see money."""
    if not params:
        return {}
    if can_see_financial:
        return dict(params)
    return {k: v for k, v in params.items() if k in SAFE_PARAM_KEYS}


def redact_fields(
    row: dict[str, Any] | None, *, fields: tuple[str, ...], can_see_financial: bool
) -> dict[str, Any] | None:
    """Blank the named money fields on a delivered row (cost, margin, value).

    Used by the web/desktop delivery paths for the same rule the mobile channel
    applies to its params: a viewer without FINANCIAL_PERMISSION receives the
    row with those fields nulled instead of a number they may not see.
    """
    if row is None or can_see_financial:
        return row
    return {k: (None if k in fields else v) for k, v in row.items()}


async def can_see_financial(session: AsyncSession, user: Any) -> bool:
    """The one permission probe every channel uses. A missing user holds nothing."""
    if user is None:
        return False
    return await user_has_permission(session, user, FINANCIAL_PERMISSION)
