"""Negative tests: delegated IAM administrators cannot escalate."""

import uuid
from collections.abc import Awaitable

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.errors import ApiError
from pharmaos_api.models import AuditLog, Branch, User, UserBranch
from pharmaos_api.services import access_management_service as access
from pharmaos_api.services import role_management_service as roles
from pharmaos_api.services import users_admin_service as users
from pharmaos_api.services.authorization_service import has_permission
from tests.test_authorization_engine import _user

_PASSWORD = "Str0ng!Passw0rd#"  # noqa: S105


async def _allow(db: AsyncSession, actor: User, target: User, *codes: str) -> None:
    await db.refresh(target)
    await access.update_overrides(
        db,
        actor=actor,
        target=target,
        expected_version=target.access_version,
        reason="test change",
        changes=[{"code": c, "effect": "allow", "expires_at": None} for c in codes],
    )


async def _delegate(db: AsyncSession) -> tuple[User, User, User]:
    boss = await _user(db, "boss", "super_admin")
    mgr = await _user(db, "mgr", "cashier")
    peer = await _user(db, "peer", "cashier")
    await db.commit()
    await _allow(db, boss, mgr, "permissions.manage", "users.manage", "roles.manage")
    for row in (boss, mgr, peer):
        await db.refresh(row)
    return boss, mgr, peer


async def _refused(db: AsyncSession, call: Awaitable[object], *rows: User) -> None:
    with pytest.raises(ApiError) as exc:
        await call
    assert exc.value.http_status == 403
    for row in rows:
        await db.refresh(row)


@pytest.mark.asyncio
async def test_delegate_cannot_escalate(db_session: AsyncSession) -> None:
    db = db_session
    boss, mgr, peer = await _delegate(db)
    senior = await _user(db, "senior", "branch_manager")
    await db.commit()
    all_rows = (boss, mgr, peer, senior)

    await _refused(db, _allow(db, mgr, peer, "settings.backup"), *all_rows)
    assert not await has_permission(db, peer, "settings.backup")

    for role_code in ("super_admin", "branch_manager"):
        await _refused(
            db,
            users.create_user(
                db,
                actor=mgr,
                username=f"x_{uuid.uuid4().hex[:8]}",
                full_name="x",
                password=_PASSWORD,
                role_code=role_code,
            ),
            *all_rows,
        )
        await _refused(
            db, users.change_user_role(db, actor=mgr, user=peer, role_code=role_code), *all_rows
        )

    for target in (boss, senior):
        await _refused(
            db,
            users.reset_user_password(db, actor=mgr, user=target, new_password=_PASSWORD),
            *all_rows,
        )
        await _refused(
            db,
            users.set_user_status(db, actor=mgr, user=target, status="suspended", reason="nope"),
            *all_rows,
        )
        await _refused(db, users.delete_user(db, actor=mgr, user=target), *all_rows)

    await _refused(db, _allow(db, mgr, boss, "sales.view"), *all_rows)

    events = (
        await db.execute(
            select(AuditLog.id).where(
                AuditLog.actor_user_id == mgr.id,
                AuditLog.action == "privilege_escalation.denied",
            )
        )
    ).all()
    assert len(events) >= 10


@pytest.mark.asyncio
async def test_delegate_cannot_widen_role_or_branches(db_session: AsyncSession) -> None:
    db = db_session
    boss, mgr, peer = await _delegate(db)
    created = await roles.create_role(
        db, actor=mgr, code=f"r_{uuid.uuid4().hex[:8]}", name_ar="دور", description=None
    )
    role_id = uuid.UUID(str(created["id"]))
    await db.refresh(mgr)
    await _refused(
        db,
        roles.update_permissions(
            db, actor=mgr, role_id=role_id, permission_codes=["settings.backup"]
        ),
        mgr,
    )
    other = Branch(name=f"b_{uuid.uuid4().hex[:8]}", country_code="EG", currency_code="EGP")
    db.add(other)
    await db.commit()
    # The QA shim in conftest auto-grants every new branch; undo it for this one.
    await db.execute(
        update(UserBranch).where(UserBranch.branch_id == other.id).values(is_deleted=True)
    )
    await db.commit()
    await db.refresh(other)
    for target in (mgr, peer):
        await _refused(
            db,
            users.set_user_branches(db, actor=mgr, user=target, branch_ids=[other.id]),
            mgr,
            peer,
            other,
        )


@pytest.mark.asyncio
async def test_delegate_can_still_manage_within_own_access(db_session: AsyncSession) -> None:
    db = db_session
    _, mgr, peer = await _delegate(db)
    await _allow(db, mgr, peer, "sales.create")
    await db.refresh(mgr)
    await db.refresh(peer)
    await users.reset_user_password(db, actor=mgr, user=peer, new_password=_PASSWORD)
