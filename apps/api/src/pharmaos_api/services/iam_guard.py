"""Anti-escalation rules for delegated IAM administration.

A super_admin is unrestricted. Anyone else may only hand out what they hold, and
may only manage accounts whose access does not exceed their own. Every check
must run BEFORE the caller mutates anything: a refusal commits its audit row.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.audit import AuditAction
from pharmaos_api.branch_access import SUPER_ADMIN_ROLE_CODE
from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import Role, User, UserBranch
from pharmaos_api.services import audit_service
from pharmaos_api.services.authorization_service import (
    _active_overrides,
    _role_codes,
    get_effective_permissions,
)


async def _is_super_admin(session: AsyncSession, user: User) -> bool:
    """Query the role: `user.role` may be unloaded after a commit (async lazy load)."""
    code = await session.scalar(select(Role.code).where(Role.id == user.role_id))
    return code == SUPER_ADMIN_ROLE_CODE


async def _deny(session: AsyncSession, actor: User, detail: dict[str, object]) -> None:
    await audit_service.record(
        session,
        AuditAction.PRIVILEGE_ESCALATION_DENIED,
        actor=actor,
        entity_type="user",
        entity_id=actor.id,
        metadata=detail,
    )
    await session.commit()
    raise ApiError(ErrorCode.PERMISSION_DENIED, 403)


async def _branch_ids(session: AsyncSession, user_id: uuid.UUID) -> set[uuid.UUID]:
    rows = await session.execute(
        select(UserBranch.branch_id).where(
            UserBranch.user_id == user_id, UserBranch.is_deleted.is_(False)
        )
    )
    return set(rows.scalars())


async def assert_can_grant(session: AsyncSession, actor: User, codes: Iterable[str]) -> None:
    if await _is_super_admin(session, actor):
        return
    held = {p.code for p in await get_effective_permissions(session, actor) if p.granted}
    excess = sorted(set(codes) - held)
    if excess:
        await _deny(session, actor, {"reason": "grant_not_held", "codes": excess})


async def assert_can_assign_role(session: AsyncSession, actor: User, role: Role) -> None:
    if await _is_super_admin(session, actor):
        return
    if role.code == "super_admin":
        await _deny(session, actor, {"reason": "assign_super_admin"})
    probe = User(role_id=role.id)
    await assert_can_grant(session, actor, await _role_codes(session, probe))


async def assert_can_manage(session: AsyncSession, actor: User, target: User) -> None:
    """Refuse to touch a more privileged account (password reset = takeover).

    Target access is its POTENTIAL one (role plus allow overrides), so a
    suspended or partly denied account is not treated as powerless.
    """
    if actor.id == target.id or await _is_super_admin(session, actor):
        return
    if await _is_super_admin(session, target):
        await _deny(session, actor, {"reason": "manage_super_admin", "target": str(target.id)})
    # Branch isolation: taking over an account (password reset) reaches its branches.
    outside = await _branch_ids(session, target.id) - await _branch_ids(session, actor.id)
    if outside:
        await _deny(session, actor, {"reason": "manage_outside_branch", "target": str(target.id)})
    overrides = await _active_overrides(session, target.id)
    potential = await _role_codes(session, target) | {
        code for code, row in overrides.items() if row.effect == "allow"
    }
    await assert_can_grant(session, actor, potential)


async def assert_can_set_branches(
    session: AsyncSession,
    actor: User,
    current: Iterable[uuid.UUID],
    wanted: Iterable[uuid.UUID],
) -> None:
    """A delegate may only add or remove branches they belong to."""
    if await _is_super_admin(session, actor):
        return
    allowed = await _branch_ids(session, actor.id)
    outside = (set(current) ^ set(wanted)) - allowed
    if outside:
        await _deny(
            session,
            actor,
            {"reason": "branch_not_held", "branches": sorted(str(b) for b in outside)},
        )
