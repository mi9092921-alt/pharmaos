"""F-001 — branch isolation: ONE central authorization check.

Rule: `super_admin` is global. Every other role may only reach branches it is a
MEMBER of (table `user_branches`). The check runs as an app-level dependency
(`branch_scope_guard`) BEFORE any handler body, so it covers every read and write:

* an explicit `branch_id` (path, query, JSON body or multipart form) that is not
  the caller's -> 403 PERMISSION_DENIED;
* an entity addressed by id whose branch is not the caller's (`ENTITY_PATH_PARAMS`,
  `ENTITY_BODY_KEYS`) -> 404 NOT_FOUND, so another branch's ids are not even
  confirmed to exist.

Endpoints that roll up "all branches" when branch_id is omitted receive the
caller's allowed set through `allowed_branch_ids` (None = unrestricted/global).
`tests/test_branch_isolation.py` fails if a route that takes a branch or an entity
id is not covered by this module.
"""

import uuid
from collections.abc import Iterable

from fastapi import Depends, Request
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.db import get_session
from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import User, UserBranch

SUPER_ADMIN_ROLE_CODE = "super_admin"

# {path parameter name: table}. Tables are static identifiers (never user input).
ENTITY_PATH_PARAMS: dict[str, str] = {
    "batch_id": "medication_batches",
    "line_id": "stocktake_lines",
    "alert_id": "alerts",
    "po_id": "purchase_orders",
    "invoice_id": "invoices",
    "return_id": "returns",
    "prescription_id": "prescriptions",
    "expense_id": "expenses",
    "notification_id": "notifications",
    "shortage_id": "shortage_items",
    "customer_id": "customers",
    # WAVE 2 / B18 — a held cart is branch-owned like any operational row.
    "parked_id": "parked_sales",
    # First-run setup — a till belongs to the branch that owns the counter.
    "till_id": "tills",
}
# `session_id` means a different table per router.
SESSION_ID_TABLES: dict[str, str] = {
    "/api/v1/cashier/": "cash_sessions",
    "/api/v1/stocktake/": "stocktake_sessions",
}
# {JSON body key: table} for single-id references; list-valued keys below.
ENTITY_BODY_KEYS: dict[str, str] = {
    "original_invoice_id": "invoices",
    "customer_id": "customers",
}
ENTITY_BODY_LIST_KEYS: dict[str, str] = {"ids": "shortage_items"}
_ENTITY_LIST_PATHS = ("/api/v1/shortages/",)

_ALL_TABLES = (
    set(ENTITY_PATH_PARAMS.values())
    | set(SESSION_ID_TABLES.values())
    | set(ENTITY_BODY_KEYS.values())
    | set(ENTITY_BODY_LIST_KEYS.values())
)
# Fully static statements: no SQL text is ever built from a runtime value.
_BRANCH_OF_SQL: dict[str, str] = {
    "medication_batches": "SELECT id, branch_id FROM medication_batches WHERE id = ANY(:ids)",
    "stocktake_lines": "SELECT id, branch_id FROM stocktake_lines WHERE id = ANY(:ids)",
    "alerts": "SELECT id, branch_id FROM alerts WHERE id = ANY(:ids)",
    "purchase_orders": "SELECT id, branch_id FROM purchase_orders WHERE id = ANY(:ids)",
    "invoices": "SELECT id, branch_id FROM invoices WHERE id = ANY(:ids)",
    "returns": "SELECT id, branch_id FROM returns WHERE id = ANY(:ids)",
    "prescriptions": "SELECT id, branch_id FROM prescriptions WHERE id = ANY(:ids)",
    "expenses": "SELECT id, branch_id FROM expenses WHERE id = ANY(:ids)",
    "notifications": "SELECT id, branch_id FROM notifications WHERE id = ANY(:ids)",
    "shortage_items": "SELECT id, branch_id FROM shortage_items WHERE id = ANY(:ids)",
    "cash_sessions": "SELECT id, branch_id FROM cash_sessions WHERE id = ANY(:ids)",
    "stocktake_sessions": "SELECT id, branch_id FROM stocktake_sessions WHERE id = ANY(:ids)",
    "parked_sales": "SELECT id, branch_id FROM parked_sales WHERE id = ANY(:ids)",
    "tills": "SELECT id, branch_id FROM tills WHERE id = ANY(:ids)",
    "customers": (
        "SELECT c.id, cb.branch_id FROM customers c "
        "LEFT JOIN customer_branches cb ON cb.customer_id = c.id AND NOT cb.is_deleted "
        "WHERE c.id = ANY(:ids) AND NOT c.is_deleted"
    ),
}


def is_global(user: User) -> bool:
    return user.role is not None and user.role.code == SUPER_ADMIN_ROLE_CODE


async def accessible_branch_ids(session: AsyncSession, user: User) -> frozenset[uuid.UUID] | None:
    """None = unrestricted (super_admin); otherwise the member branch ids."""
    if is_global(user):
        return None
    rows = (
        await session.execute(
            select(UserBranch.branch_id).where(
                UserBranch.user_id == user.id, UserBranch.is_deleted.is_(False)
            )
        )
    ).scalars()
    return frozenset(rows)


async def authorize_branch(session: AsyncSession, user: User, branch_id: uuid.UUID) -> None:
    allowed = await accessible_branch_ids(session, user)
    if allowed is not None and branch_id not in allowed:
        raise ApiError(ErrorCode.PERMISSION_DENIED, 403)


async def _authorize_entities(
    session: AsyncSession,
    allowed: frozenset[uuid.UUID],
    table: str,
    ids: Iterable[uuid.UUID],
) -> None:
    sql = _BRANCH_OF_SQL.get(table)
    if sql is None:  # defensive: only registered tables are resolvable
        raise ApiError(ErrorCode.PERMISSION_DENIED, 403)
    id_list = list(ids)
    if not id_list:
        return
    rows = (await session.execute(text(sql).bindparams(ids=id_list))).all()
    # An id that does not exist is left to the handler's own 404/422. For
    # many-to-many scopes (currently customer_branches), one accessible branch
    # is enough; an unrelated membership must not make a shared customer fail.
    branches_by_id: dict[uuid.UUID, set[uuid.UUID]] = {}
    for entity_id, branch_id in rows:
        branches_by_id.setdefault(entity_id, set())
        if branch_id is not None:
            branches_by_id[entity_id].add(branch_id)
    if any(
        entity_id in branches_by_id and not branches_by_id[entity_id].intersection(allowed)
        for entity_id in id_list
    ):
        raise ApiError(ErrorCode.NOT_FOUND, 404)


def _as_uuid(value: object) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        return None


def _is_form(request: Request) -> bool:
    """Case-insensitive: `Content-Type: MULTIPART/FORM-DATA` is still form data."""
    ctype = request.headers.get("content-type", "").lower()
    return "multipart/form-data" in ctype or "urlencoded" in ctype


async def _json_body(request: Request) -> dict[str, object]:
    # Media types are case-insensitive (RFC 9110): FastAPI parses the body as JSON for
    # `APPLICATION/JSON` too, so this check must not be case-sensitive or the guard
    # sees an empty body while the handler sees the real one. Anything that is not
    # form data is attempted as JSON; a non-JSON body simply yields {}.
    if _is_form(request):
        return {}
    try:
        data = await request.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


async def _form_branch_id(request: Request) -> object | None:
    if not _is_form(request):
        return None
    form = await request.form()
    return form.get("branch_id")


async def branch_scope_guard(
    request: Request, session: AsyncSession = Depends(get_session)
) -> None:
    """App-level dependency: authorize every branch / entity reference in the
    request. No-op for requests that reference neither (login, health, ...)."""
    from pharmaos_api.deps import get_current_user  # local: deps imports this module

    path = request.url.path
    branch_refs: set[uuid.UUID] = set()
    entity_refs: list[tuple[str, list[uuid.UUID]]] = []

    for key in ("branch_id",):
        for raw in (request.path_params.get(key), request.query_params.get(key)):
            if raw is not None:
                parsed = _as_uuid(raw)
                if parsed is not None:
                    branch_refs.add(parsed)
    for param, table in ENTITY_PATH_PARAMS.items():
        parsed = _as_uuid(request.path_params.get(param))
        if parsed is not None:
            entity_refs.append((table, [parsed]))
    sid = _as_uuid(request.path_params.get("session_id"))
    if sid is not None:
        for prefix, table in SESSION_ID_TABLES.items():
            if path.startswith(prefix):
                entity_refs.append((table, [sid]))

    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        body = await _json_body(request)
        parsed = _as_uuid(body.get("branch_id")) if "branch_id" in body else None
        if parsed is not None:
            branch_refs.add(parsed)
        for bkey, table in ENTITY_BODY_KEYS.items():
            parsed = _as_uuid(body.get(bkey))
            if parsed is not None:
                entity_refs.append((table, [parsed]))
        if path.startswith(_ENTITY_LIST_PATHS):
            for bkey, table in ENTITY_BODY_LIST_KEYS.items():
                raw_list = body.get(bkey)
                if isinstance(raw_list, list):
                    parsed_ids = [p for p in map(_as_uuid, raw_list[:500]) if p is not None]
                    entity_refs.append((table, parsed_ids))
        form_branch = _as_uuid(await _form_branch_id(request))
        if form_branch is not None:
            branch_refs.add(form_branch)

    if not branch_refs and not entity_refs:
        return

    cached = getattr(request.state, "current_user", None)
    user = cached if cached is not None else await get_current_user(request, session)
    allowed = await accessible_branch_ids(session, user)
    request.state.branch_scope = allowed
    if allowed is None:
        return
    if branch_refs:
        # A branch id that does not exist at all is left to the handler's own
        # validation error; an EXISTING branch the caller is not a member of is 403.
        existing = set(
            (
                await session.execute(
                    text("SELECT id FROM branches WHERE id = ANY(:ids)").bindparams(
                        ids=list(branch_refs)
                    )
                )
            ).scalars()
        )
        if any(b in existing and b not in allowed for b in branch_refs):
            raise ApiError(ErrorCode.PERMISSION_DENIED, 403)
    for table, ids in entity_refs:
        await _authorize_entities(session, allowed, table, ids)


async def request_scope(
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> frozenset[uuid.UUID] | None:
    """Dependency for roll-up endpoints: the caller's allowed branch ids
    (None = unrestricted). Resolved independently of the guard's cache."""
    from pharmaos_api.deps import get_current_user

    user = await get_current_user(request, session)
    return await accessible_branch_ids(session, user)
