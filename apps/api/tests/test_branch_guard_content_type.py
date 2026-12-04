"""F-001 regression: the branch guard must not be skippable by Content-Type casing."""

import json

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from tests.test_branch_isolation import World, _login, world  # noqa: F401


async def _sessions_in(db: AsyncSession, branch_id: object) -> int:
    await db.rollback()
    return (
        await db.execute(
            text("SELECT count(*) FROM cash_sessions WHERE branch_id = :b"), {"b": branch_id}
        )
    ).scalar_one()


async def test_json_body_branch_is_enforced_for_any_content_type_casing(
    client: httpx.AsyncClient, db_session: AsyncSession, world: World  # noqa: F811
) -> None:
    csrf = await _login(client, world.member_a)  # member of branch A only
    body = json.dumps({"branch_id": str(world.branch_b)}).encode()
    for ctype in ("application/json", "APPLICATION/JSON", "Application/Json"):
        r = await client.post(
            "/api/v1/cashier/sessions/open",
            content=body,
            headers={**csrf, "content-type": ctype},
        )
        assert r.status_code == 403, (ctype, r.status_code, r.text[:200])
    assert await _sessions_in(db_session, world.branch_b) == 0


async def test_form_branch_is_enforced_for_any_content_type_casing(
    client: httpx.AsyncClient, world: World  # noqa: F811
) -> None:
    csrf = await _login(client, world.member_a)
    for ctype in ("application/x-www-form-urlencoded", "APPLICATION/X-WWW-FORM-URLENCODED"):
        r = await client.post(
            "/api/v1/catalog/import",
            content=f"branch_id={world.branch_b}&dry_run=true".encode(),
            headers={**csrf, "content-type": ctype},
        )
        assert r.status_code in {403, 422}, (ctype, r.status_code)
        assert r.status_code != 200


async def test_idempotency_key_header_length_is_validated(
    client: httpx.AsyncClient, world: World  # noqa: F811
) -> None:
    csrf = await _login(client, world.member_a)
    body = {"branch_id": str(world.branch_a), "lines": []}
    for key in ("x", "k" * 120):
        r = await client.post(
            "/api/v1/pos/sale", headers={**csrf, "Idempotency-Key": key}, json=body
        )
        assert r.status_code == 422, (len(key), r.status_code, r.text[:160])
