"""F-010: setup-complete needs the owner's session; the actor is recorded."""

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.security import keystore
from pharmaos_api.services import installation_state


async def test_anonymous_cannot_complete_setup(client: httpx.AsyncClient) -> None:
    r = await client.post("/api/v1/system/setup-complete")
    assert r.status_code == 401


async def test_owner_completes_setup_and_actor_is_recorded(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    seeded_user: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    login = await client.post(
        "/api/v1/auth/login",
        json={"username": seeded_user["username"], "password": seeded_user["password"]},
    )
    assert login.status_code == 200, login.text
    await installation_state.set_values(db_session, {"setup_complete": "0"})
    monkeypatch.setattr(keystore, "backup_key_exported", lambda: True)
    r = await client.post("/api/v1/system/setup-complete")
    assert r.status_code == 200, r.text
    assert await installation_state.get(db_session, "setup_complete") == "1"
    assert await installation_state.get(db_session, "setup_completed_by") == seeded_user["username"]
    again = await client.post("/api/v1/system/setup-complete")
    assert again.json()["data"].get("already_complete") is True


async def test_non_owner_role_is_refused(
    client: httpx.AsyncClient, db_session: AsyncSession
) -> None:
    from tests.test_alerts_m6 import _login, _seed_role_user

    await _login(client, await _seed_role_user(db_session, "cashier"))
    r = await client.post("/api/v1/system/setup-complete")
    assert r.status_code == 403
