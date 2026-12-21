"""Acceptance tests for the centralized IAM authorization slice."""

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.errors import ApiError
from pharmaos_api.models import AuditLog, Role, User
from pharmaos_api.security.passwords import hash_password
from pharmaos_api.services.access_management_service import update_overrides
from pharmaos_api.services.authorization_service import has_permission


async def _user(db: AsyncSession, username: str, role_code: str) -> User:
    role = (await db.execute(select(Role).where(Role.code == role_code))).scalar_one()
    user = User(
        username=f"{username}_{uuid.uuid4().hex[:8]}",
        full_name=username,
        password_hash=hash_password("T3st@user!"),
        role_id=role.id,
    )
    db.add(user)
    await db.flush()
    return user


@pytest.mark.asyncio
async def test_allow_deny_inherit_and_audit_are_consistent(
    db_session: AsyncSession,
) -> None:
    actor = await _user(db_session, "actor", "super_admin")
    target = await _user(db_session, "target", "cashier")
    await db_session.commit()

    assert await has_permission(db_session, target, "sales.create")
    assert not await has_permission(db_session, target, "settings.edit")

    result = await update_overrides(
        db_session,
        actor=actor,
        target=target,
        expected_version=0,
        reason="Temporary IAM acceptance test",
        changes=[
            {"code": "sales.create", "effect": "deny", "expires_at": None},
            {"code": "settings.edit", "effect": "allow", "expires_at": None},
        ],
    )
    assert result["version"] == 1
    await db_session.refresh(target)
    assert not await has_permission(db_session, target, "sales.create")
    assert await has_permission(db_session, target, "settings.edit")

    await update_overrides(
        db_session,
        actor=actor,
        target=target,
        expected_version=1,
        reason="Restore inherited role policy",
        changes=[
            {"code": "sales.create", "effect": "inherit", "expires_at": None},
            {"code": "settings.edit", "effect": "inherit", "expires_at": None},
        ],
    )
    await db_session.refresh(target)
    assert await has_permission(db_session, target, "sales.create")
    assert not await has_permission(db_session, target, "settings.edit")

    actions = (
        await db_session.execute(
            select(AuditLog.action).where(AuditLog.entity_id == target.id)
        )
    ).scalars()
    assert {
        "user.permission_granted",
        "user.permission_denied",
        "user.permission_restored",
    }.issubset(set(actions))


@pytest.mark.asyncio
async def test_stale_access_version_rejects_the_whole_batch(db_session: AsyncSession) -> None:
    actor = await _user(db_session, "actor_race", "super_admin")
    target = await _user(db_session, "target_race", "cashier")
    await db_session.commit()

    with pytest.raises(ApiError) as exc_info:
        await update_overrides(
            db_session,
            actor=actor,
            target=target,
            expected_version=99,
            reason="Stale version must fail",
            changes=[{"code": "settings.edit", "effect": "allow", "expires_at": None}],
        )
    assert getattr(exc_info.value, "code", None) == "E-AUTH-006"
