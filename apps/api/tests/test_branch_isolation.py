"""F-001 — branch isolation (explicit user_branches membership, one central check).

Real rule under test (the `strict_branches` fixture disables the legacy-suite shim):
super_admin is global; everyone else reaches only the branches they are a member of.
Cross-branch access must be refused (403 explicit branch / 404 entity-by-id) on EVERY
endpoint that takes a branch or an entity id - the route sweep below enumerates the
whole API surface so a newly added endpoint cannot silently skip the check.
"""

import re
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api import branch_access
from pharmaos_api.errors import ApiError
from pharmaos_api.models import Branch, Role, User, UserBranch
from pharmaos_api.security.passwords import hash_password

PASSWORD = "T3st@user!"


@dataclass
class World:
    branch_a: uuid.UUID
    branch_b: uuid.UUID
    member_a: str  # branch_manager, member of A only
    member_none: str  # branch_manager, no memberships
    admin: str  # super_admin (global)


async def _user(db: AsyncSession, role_code: str, branches: list[uuid.UUID]) -> str:
    role = (await db.execute(select(Role).where(Role.code == role_code))).scalar_one()
    username = f"{role_code}_{uuid.uuid4().hex[:8]}"
    user = User(
        username=username,
        full_name="x",
        password_hash=hash_password(PASSWORD),
        role_id=role.id,
    )
    db.add(user)
    await db.flush()
    for b in branches:
        db.add(UserBranch(user_id=user.id, branch_id=b))
    await db.commit()
    return username


@pytest.fixture
async def world(strict_branches: None, db_session: AsyncSession) -> AsyncIterator[World]:
    a = Branch(name="A " + uuid.uuid4().hex[:6], country_code="EG", currency_code="EGP")
    b = Branch(name="B " + uuid.uuid4().hex[:6], country_code="EG", currency_code="EGP")
    db_session.add_all([a, b])
    await db_session.commit()
    w = World(
        branch_a=a.id,
        branch_b=b.id,
        member_a=await _user(db_session, "branch_manager", [a.id]),
        member_none=await _user(db_session, "branch_manager", []),
        admin=await _user(db_session, "super_admin", []),
    )
    yield w


async def _login(client: httpx.AsyncClient, username: str) -> dict[str, str]:
    r = await client.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"X-CSRF-Token": r.json()["data"]["csrf_token"]}


# ----------------------------- membership primitives ------------------------------


async def test_membership_primitives(db_session: AsyncSession, world: World) -> None:
    async def user_of(name: str) -> User:
        return (await db_session.execute(select(User).where(User.username == name))).scalar_one()

    member = await user_of(world.member_a)
    assert await branch_access.accessible_branch_ids(db_session, member) == {world.branch_a}
    await branch_access.authorize_branch(db_session, member, world.branch_a)
    with pytest.raises(ApiError) as exc:
        await branch_access.authorize_branch(db_session, member, world.branch_b)
    assert exc.value.http_status == 403
    assert await branch_access.accessible_branch_ids(db_session, await user_of(world.admin)) is None
    nobody = await user_of(world.member_none)
    assert await branch_access.accessible_branch_ids(db_session, nobody) == frozenset()


# ------------------------- explicit branch_id, real endpoints ---------------------


async def test_member_reads_own_branch_but_not_other(
    client: httpx.AsyncClient, world: World
) -> None:
    await _login(client, world.member_a)
    own = await client.get("/api/v1/alerts/summary", params={"branch_id": str(world.branch_a)})
    assert own.status_code == 200, own.text
    other = await client.get("/api/v1/alerts/summary", params={"branch_id": str(world.branch_b)})
    assert other.status_code == 403
    body = await client.get(
        "/api/v1/reports/daily-summary", params={"branch_id": str(world.branch_b)}
    )
    assert body.status_code in {403, 404}


async def test_no_membership_means_no_access(client: httpx.AsyncClient, world: World) -> None:
    await _login(client, world.member_none)
    for bid in (world.branch_a, world.branch_b):
        r = await client.get("/api/v1/alerts/summary", params={"branch_id": str(bid)})
        assert r.status_code == 403


async def test_super_admin_is_global(client: httpx.AsyncClient, world: World) -> None:
    await _login(client, world.admin)
    for bid in (world.branch_a, world.branch_b):
        r = await client.get("/api/v1/alerts/summary", params={"branch_id": str(bid)})
        assert r.status_code == 200, r.text


async def test_unauthenticated_branch_request_is_401(
    client: httpx.AsyncClient, world: World
) -> None:
    r = await client.get("/api/v1/alerts/summary", params={"branch_id": str(world.branch_a)})
    assert r.status_code == 401


async def test_rollups_are_limited_to_member_branches(
    client: httpx.AsyncClient, db_session: AsyncSession, world: World
) -> None:
    for bid, key in ((world.branch_a, "ka"), (world.branch_b, "kb")):
        await db_session.execute(
            text(
                "INSERT INTO alerts (branch_id, rule_key, severity, message_key, dedup_key) "
                "VALUES (:b, 'r', 'critical', 'm', :k)"
            ).bindparams(b=bid, k=key + uuid.uuid4().hex)
        )
    await db_session.commit()
    await _login(client, world.member_a)
    summary = await client.get("/api/v1/alerts/summary")
    assert summary.status_code == 200
    only_a = summary.json()["data"]["critical"]
    await client.post("/api/v1/auth/logout", headers=await _login(client, world.member_a))
    await _login(client, world.admin)
    everyone = (await client.get("/api/v1/alerts/summary")).json()["data"]["critical"]
    assert everyone >= only_a + 1  # the admin roll-up also sees branch B's alert


async def test_branch_lists_are_filtered(client: httpx.AsyncClient, world: World) -> None:
    await _login(client, world.member_a)
    cfg = (await client.get("/api/v1/branches")).json()["data"]
    assert {b["id"] for b in cfg} == {str(world.branch_a)}
    inv = (await client.get("/api/v1/inventory/branches")).json()["data"]
    assert {b["id"] for b in inv} == {str(world.branch_a)}
    me = (await client.get("/api/v1/auth/me")).json()["data"]["user"]
    assert me["branch_ids"] == [str(world.branch_a)]


async def test_only_super_admin_creates_branches(client: httpx.AsyncClient, world: World) -> None:
    csrf = await _login(client, world.member_a)
    r = await client.post("/api/v1/branches", json={"name": "Nope"}, headers=csrf)
    assert r.status_code == 403
    # the sweep is allowed but limited to the caller's own branches
    r = await client.post("/api/v1/inventory/expiry-sweep", headers=csrf)
    assert r.status_code == 200, r.text


# ------------------------------ entity-by-id (404) -------------------------------


async def test_entity_by_id_in_other_branch_is_404(
    client: httpx.AsyncClient, db_session: AsyncSession, world: World
) -> None:
    alert_b = (
        await db_session.execute(
            text(
                "INSERT INTO alerts (branch_id, rule_key, severity, message_key, dedup_key) "
                "VALUES (:b, 'r', 'warning', 'm', :k) RETURNING id"
            ).bindparams(b=world.branch_b, k=uuid.uuid4().hex)
        )
    ).scalar_one()
    cash_b = (
        await db_session.execute(
            text(
                "INSERT INTO cash_sessions (branch_id, cashier_id) "
                "SELECT :b, id FROM users WHERE username = :u RETURNING id"
            ).bindparams(b=world.branch_b, u=world.member_a)
        )
    ).scalar_one()
    await db_session.commit()
    csrf = await _login(client, world.member_a)
    for method, url in (
        ("POST", f"/api/v1/alerts/{alert_b}/acknowledge"),
        ("POST", f"/api/v1/alerts/{alert_b}/resolve"),
        ("GET", f"/api/v1/cashier/sessions/{cash_b}/report"),
        ("POST", f"/api/v1/cashier/sessions/{cash_b}/close"),
    ):
        r = await client.request(method, url, headers=csrf, json={} if method == "POST" else None)
        assert r.status_code == 404, (url, r.status_code, r.text)
    # side-effect check: the alert in B is untouched
    status = (
        await db_session.execute(
            text("SELECT status FROM alerts WHERE id = :i").bindparams(i=alert_b)
        )
    ).scalar_one()
    assert status == "active"


# --------------------- sweep over the WHOLE route surface -------------------------

# Path ids that address GLOBAL master data (not branch-owned) - deliberately outside
# the branch rule. Anything else ending in _id must be in ENTITY_PATH_PARAMS.
GLOBAL_PATH_IDS = {
    "branch_id",  # covered by the explicit branch rule
    "session_id",  # resolved per router (SESSION_ID_TABLES)
    "user_id",  # settings.users (super_admin only)
    "role_id",  # roles are global IAM configuration, not branch-owned data
    "medication_id",
    "barcode_id",
    "supplier_id",
    "category_id",
    # Catalog pack identity is global master data (catalog_pack_identities has no
    # branch_id). The branch scope on /catalog/packaging/{packaging_id}/prices is
    # its branch_id QUERY param, which the branch sweep below refuses for a foreign
    # branch.
    "packaging_id",
    # A workbook import writes the GLOBAL catalog: catalog_import_jobs has no
    # branch_id, and the rows it produces are shared master data. The route
    # itself needs catalog.manage, which is a branch-manager/owner permission.
    "job_id",
    "profile_id",  # country tax profile
    # A held import row belongs to a catalog batch, not to a branch: catalog_quarantine
    # has no branch_id, and the row is the source workbook's own line. The branch rule
    # cannot scope it, so it is global master data like the product it may become.
    "quarantine_id",
    "device_id",  # device admin is branch-independent (plan §5.2)
    "pairing_id",  # pairing request, decided by a desktop session
}


def _operations() -> list[tuple[str, str, dict[str, object]]]:
    from pharmaos_api.main import create_app

    spec = create_app(license_scheduler=False).openapi()
    out = []
    for path, ops in spec["paths"].items():
        for method, op in ops.items():
            out.append((method.upper(), path, op))
    return out


def _body_props(spec: dict[str, object], op: dict[str, object]) -> tuple[set[str], str]:
    content = (op.get("requestBody") or {}).get("content", {})  # type: ignore[attr-defined]
    for ctype, c in content.items():
        schema = c["schema"]
        if "$ref" in schema:
            schema = spec["components"]["schemas"][schema["$ref"].split("/")[-1]]  # type: ignore[index]
        return set(schema.get("properties", {})), ctype
    return set(), ""


def test_every_entity_path_id_is_registered() -> None:
    """A new `/{something_id}` route must either be branch-checked (registered in
    ENTITY_PATH_PARAMS) or consciously listed as global master data above."""
    unknown = set()
    for _m, path, _op in _operations():
        for name in re.findall(r"{(\w+)}", path):
            if (
                name.endswith("_id")
                and name not in GLOBAL_PATH_IDS
                and name not in branch_access.ENTITY_PATH_PARAMS
            ):
                unknown.add((path, name))
    assert not unknown, f"unchecked entity routes: {sorted(unknown)}"


async def test_registered_tables_exist_and_carry_branch_id(db_session: AsyncSession) -> None:
    tables = (
        set(branch_access.ENTITY_PATH_PARAMS.values())
        | set(branch_access.SESSION_ID_TABLES.values())
        | set(branch_access.ENTITY_BODY_KEYS.values())
        | set(branch_access.ENTITY_BODY_LIST_KEYS.values())
    )
    for table in tables:
        column_table = "customer_branches" if table == "customers" else table
        cols = (
            await db_session.execute(
                text(
                    "SELECT column_name FROM information_schema.columns WHERE table_name = :t"
                ).bindparams(t=column_table)
            )
        ).scalars()
        assert "branch_id" in set(cols), column_table


async def test_every_branch_endpoint_refuses_a_foreign_branch(
    client: httpx.AsyncClient, world: World
) -> None:
    """Hit EVERY endpoint that takes a branch_id (path, query, JSON body or form) as a
    member of branch A, naming branch B: the response must be 403 (never 2xx, never a
    handler-level error), before any handler code runs."""
    from pharmaos_api.main import create_app

    spec = create_app(license_scheduler=False).openapi()
    csrf = await _login(client, world.member_a)
    other = str(world.branch_b)
    dummy = str(uuid.uuid4())
    checked = 0
    for method, path, op in _operations():
        if path.startswith("/api/v1/mobile"):
            # Bearer-only surface (plan §5.1): a cookie session is refused with 401
            # before any branch check, so this loop cannot exercise it. The mobile
            # equivalent is tests/test_mobile_api.py::test_mobile_branch_isolation.
            continue
        params = op.get("parameters", [])
        names = {p["name"] for p in params}  # type: ignore[attr-defined]
        props, ctype = _body_props(spec, op)
        if "branch_id" not in names and "branch_id" not in props:
            continue
        url = re.sub(r"{(\w+)}", lambda m: other if m.group(1) == "branch_id" else dummy, path)
        query = (
            {"branch_id": other}
            if any(
                p["name"] == "branch_id" and p["in"] == "query" for p in params  # type: ignore[attr-defined]
            )
            else None
        )
        kwargs: dict[str, object] = {"params": query, "headers": csrf}
        if "branch_id" in props:
            if "multipart" in ctype or "urlencoded" in ctype:
                kwargs["data"] = {"branch_id": other}
                kwargs["files"] = (
                    {"file": ("x.csv", b"a,b\n1,2\n", "text/csv")}
                    if ("multipart" in ctype)
                    else None
                )
            else:
                kwargs["json"] = {"branch_id": other}
        r = await client.request(method, url, **kwargs)  # type: ignore[arg-type]
        assert r.status_code == 403, (method, path, r.status_code, r.text[:200])
        checked += 1
    assert checked >= 70, checked  # the sweep really covered the API surface
