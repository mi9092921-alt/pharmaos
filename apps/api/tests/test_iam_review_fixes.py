"""Regressions from the branch review: isolation, revocation, roles, aliases."""

import uuid

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.models import Branch, UserBranch
from pharmaos_api.services import access_management_service as access
from pharmaos_api.services import role_management_service as roles
from pharmaos_api.services import users_admin_service as users
from pharmaos_api.services.authorization_service import has_aliased_permission
from tests.test_iam_escalation import _PASSWORD, _delegate, _refused


@pytest.mark.asyncio
async def test_delegate_cannot_take_over_another_branch(db_session: AsyncSession) -> None:
    db = db_session
    _, mgr, peer = await _delegate(db)
    other = Branch(name=f"b_{uuid.uuid4().hex[:8]}", country_code="EG", currency_code="EGP")
    db.add(other)
    await db.commit()
    await db.execute(
        update(UserBranch)
        .where(UserBranch.branch_id == other.id, UserBranch.user_id != peer.id)
        .values(is_deleted=True)
    )
    await db.commit()
    for row in (mgr, peer):
        await db.refresh(row)
    await _refused(
        db,
        users.reset_user_password(db, actor=mgr, user=peer, new_password=_PASSWORD),
        mgr,
        peer,
    )


@pytest.mark.asyncio
async def test_revoking_and_suspending_end_mobile_sessions(db_session: AsyncSession) -> None:
    db = db_session
    boss, _, peer = await _delegate(db)
    before = peer.mobile_token_version
    await users.revoke_user_sessions(db, actor=boss, user=peer, reason="lost phone")
    await db.refresh(boss)
    await db.refresh(peer)
    assert peer.mobile_token_version == before + 1
    await users.set_user_status(db, actor=boss, user=peer, status="suspended", reason="leave")
    await db.refresh(peer)
    assert peer.mobile_token_version == before + 2


@pytest.mark.asyncio
async def test_delegate_cannot_strip_permissions_they_lack(db_session: AsyncSession) -> None:
    db = db_session
    boss, mgr, _ = await _delegate(db)
    created = await roles.create_role(
        db, actor=boss, code=f"r_{uuid.uuid4().hex[:8]}", name_ar="دور", description=None
    )
    role_id = uuid.UUID(str(created["id"]))
    await db.refresh(boss)
    await roles.update_permissions(
        db, actor=boss, role_id=role_id, permission_codes=["settings.backup"]
    )
    await db.refresh(mgr)
    await _refused(
        db, roles.update_permissions(db, actor=mgr, role_id=role_id, permission_codes=[]), mgr
    )


@pytest.mark.asyncio
async def test_deny_on_either_alias_wins(db_session: AsyncSession) -> None:
    db = db_session
    boss, mgr, _ = await _delegate(db)
    await access.update_overrides(
        db,
        actor=boss,
        target=mgr,
        expected_version=mgr.access_version,
        reason="test change",
        changes=[{"code": "settings.users", "effect": "deny", "expires_at": None}],
    )
    await db.refresh(mgr)
    assert not await has_aliased_permission(db, mgr, ("settings.users", "users.manage"))


@pytest.mark.asyncio
async def test_stale_override_version_is_refused(db_session: AsyncSession) -> None:
    db = db_session
    boss, _, peer = await _delegate(db)
    stale = peer.access_version
    # Another administrator writes while our object still holds the old version.
    await db.execute(
        update(type(peer))
        .where(type(peer).id == peer.id)
        .values(access_version=stale + 1)
        .execution_options(synchronize_session=False)
    )
    await db.commit()
    await db.refresh(boss)
    with pytest.raises(Exception) as exc:
        await access.update_overrides(
            db,
            actor=boss,
            target=peer,
            expected_version=stale,
            reason="test change",
            changes=[{"code": "sales.view", "effect": "allow", "expires_at": None}],
        )
    assert getattr(exc.value, "http_status", None) == 409
