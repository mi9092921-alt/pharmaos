"""A custom role holding ONE IAM permission gets exactly that capability."""

import uuid

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.errors import ApiError
from pharmaos_api.models import User
from pharmaos_api.security.passwords import hash_password
from pharmaos_api.services import auth_service, mobile_auth
from pharmaos_api.services import role_management_service as roles
from pharmaos_api.services import users_admin_service as users
from tests.test_authorization_engine import _user
from tests.test_iam_escalation import _PASSWORD


async def _holder(db: AsyncSession, permission: str) -> tuple[str, User]:
    """A user on a fresh custom role with `permission` only, plus a target."""
    boss = await _user(db, "boss", "super_admin")
    await db.commit()
    await db.refresh(boss)
    code = f"r_{uuid.uuid4().hex[:8]}"
    role = await roles.create_role(db, actor=boss, code=code, name_ar=code, description=None)
    await db.refresh(boss)
    await roles.update_permissions(
        db, actor=boss, role_id=uuid.UUID(str(role["id"])), permission_codes=[permission]
    )
    user = await _user(db, "one", "cashier")
    user.role_id = uuid.UUID(str(role["id"]))
    user.password_hash = hash_password(_PASSWORD)
    target = await _user(db, "target", "cashier")
    await db.commit()
    await db.refresh(user)
    await db.refresh(target)
    return user.username, target


# permission: (list users, user access, overrides, list roles, catalog, create role)
# 422 = past both permission checks, stopped by the unknown code in the body.
@pytest.mark.parametrize(
    ("permission", "expected"),
    [
        ("users.view", (200, 200, 403, 403, 403, 403)),
        ("users.manage", (200, 200, 403, 200, 403, 403)),
        ("permissions.view", (403, 403, 403, 403, 200, 403)),
        ("permissions.manage", (403, 200, 422, 403, 200, 403)),
        ("roles.view", (403, 403, 403, 200, 200, 403)),
        ("roles.manage", (403, 403, 403, 200, 200, 200)),
    ],
)
async def test_single_permission_role(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    permission: str,
    expected: tuple[int, ...],
) -> None:
    username, target = await _holder(db_session, permission)
    login = await client.post(
        "/api/v1/auth/login", json={"username": username, "password": _PASSWORD}
    )
    assert login.status_code == 200, login.text
    csrf = {"X-CSRF-Token": login.json()["data"]["csrf_token"]}
    base = f"/api/v1/users/{target.id}"

    got = (
        await client.get("/api/v1/users"),
        await client.get(f"{base}/access"),
        await client.put(
            f"{base}/permission-overrides",
            headers=csrf,
            json={
                "expected_version": target.access_version,
                "reason": "matrix test",
                "changes": [{"code": "no.such", "effect": "allow"}],
            },
        ),
        await client.get("/api/v1/roles"),
        await client.get("/api/v1/permissions"),
        await client.post(
            "/api/v1/roles",
            headers=csrf,
            json={"code": f"n_{uuid.uuid4().hex[:8]}", "name_ar": "دور"},
        ),
    )
    assert tuple(r.status_code for r in got) == expected


async def test_role_and_branch_changes_end_mobile_sessions(db_session: AsyncSession) -> None:
    db = db_session
    boss = await _user(db, "boss", "super_admin")
    peer = await _user(db, "peer", "cashier")
    await db.commit()
    await db.refresh(boss)
    await db.refresh(peer)
    before = peer.mobile_token_version

    await users.change_user_role(db, actor=boss, user=peer, role_code="pharmacist")
    await db.refresh(boss)
    await db.refresh(peer)
    assert peer.mobile_token_version == before + 1

    await users.set_user_branches(db, actor=boss, user=peer, branch_ids=[])
    await db.refresh(peer)
    assert peer.mobile_token_version == before + 2


async def test_weak_new_password_has_no_login_side_effects(db_session: AsyncSession) -> None:
    db = db_session
    user = await _user(db, "pw", "cashier")
    user.password_hash = hash_password(_PASSWORD)
    user.failed_login_attempts = 2
    await db.commit()

    with pytest.raises(ApiError) as exc:
        await auth_service.change_password(db, user, _PASSWORD, "weak")
    assert exc.value.http_status == 422
    await db.refresh(user)
    assert user.last_login_at is None
    assert user.failed_login_attempts == 2


@pytest.mark.parametrize("claims", [{}, {"dsid": "junk"}])
async def test_malformed_mobile_claims_are_401(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, claims: dict[str, str]
) -> None:
    monkeypatch.setattr(mobile_auth, "decode_token", lambda *_a, **_k: claims)
    with pytest.raises(ApiError) as exc:
        await mobile_auth.logout(db_session, refresh_token="x", device_id=uuid.uuid4())
    assert exc.value.http_status == 401
