"""A temporary password can do nothing except replace itself."""

import httpx
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.models import User

_NEW = "N3w!Str0ng#Passw0rd"  # noqa: S105


async def test_temporary_password_is_enforced(
    client: httpx.AsyncClient, seeded_user: dict, db_session: AsyncSession
) -> None:
    await db_session.execute(
        update(User).where(User.id == seeded_user["id"]).values(password_change_required=True)
    )
    await db_session.commit()
    creds = {"username": seeded_user["username"], "password": seeded_user["password"]}

    r = await client.post("/api/v1/auth/login", json=creds)
    assert r.status_code == 200
    headers = {"X-CSRF-Token": r.json()["data"]["csrf_token"]}
    old_access = r.json()["data"]["access_token"]

    assert (await client.get("/api/v1/auth/me")).status_code == 200
    blocked = await client.get("/api/v1/users")
    assert blocked.status_code == 403
    assert blocked.json()["error"]["code"] == "E-AUTH-007"

    url = "/api/v1/auth/change-password"
    wrong = {"current_password": "Wrong1!aa", "new_password": _NEW}
    assert (await client.post(url, json=wrong, headers=headers)).status_code == 422
    same = {"current_password": creds["password"], "new_password": creds["password"]}
    assert (await client.post(url, json=same, headers=headers)).status_code == 422

    good = {"current_password": creds["password"], "new_password": _NEW}
    assert (await client.post(url, json=good)).status_code == 403  # no CSRF header
    assert (await client.post(url, json=good, headers=headers)).status_code == 200
    assert (await client.get("/api/v1/users")).status_code == 200

    client.cookies.clear()
    stale = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {old_access}"})
    assert stale.status_code == 401
