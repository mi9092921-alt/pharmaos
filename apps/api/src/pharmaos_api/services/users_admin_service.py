"""User & role management (P1-M3).

Guarded by the `settings.users` permission (super_admin per CLAUDE.md). All
mutations audit where the AUDITED_OPERATIONS registry defines an event
(user.created / user.role_changed / user.deactivated) and invalidate the
target's sessions where security requires it:

- password reset  -> token_version bump (CLAUDE.md: session invalidation on
  password change)
- deactivation    -> token_version bump (log the user out; get_current_user
  also rejects inactive users immediately)
- role change     -> token_version bump so the JWT role claim is re-issued
  (backend authorization already reads the live DB role, but this keeps the
  session consistent and forces a clean re-auth on privilege change)

Self-lockout guards: an actor cannot deactivate or change the role of their own
account (prevents the last super_admin from locking themselves out). This is
defensive correctness, not a product feature.
"""

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.audit import AuditAction
from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import Branch, Role, User, UserBranch
from pharmaos_api.security.passwords import hash_password, validate_password_policy
from pharmaos_api.services import audit_service, iam_guard
from pharmaos_api.services.mobile_pairing import audit as mobile_audit
from pharmaos_api.services.user_service import encrypt_phone

MAX_PAGE_SIZE = 100
SUPER_ADMIN_ROLE = "super_admin"


async def _assert_super_admin_survives(
    session: AsyncSession, *, user: User, removes_super_admin: bool
) -> None:
    """Refuse a change that would leave the install with no active super_admin.

    Every active super_admin row is locked FOR UPDATE, so two administrators
    demoting each other at the same instant serialize: the second transaction
    re-reads after the first commits, sees the set would become empty, and is
    refused. Without the lock both read the pre-change set, both succeed, and
    the install is left with no administrator.
    """
    if not removes_super_admin:
        return
    active_super_admins = (
        (
            await session.execute(
                select(User.id)
                .join(Role, Role.id == User.role_id)
                .where(
                    Role.code == SUPER_ADMIN_ROLE,
                    User.is_active.is_(True),
                    User.account_status == "active",
                    User.is_deleted.is_(False),
                )
                .with_for_update(of=User)
            )
        )
        .scalars()
        .all()
    )
    if len(active_super_admins) <= 1 and user.id in active_super_admins:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED,
            422,
            message="This change would leave the pharmacy with no active administrator.",
        )


def _is_super_admin(user: User) -> bool:
    return user.role is not None and user.role.code == SUPER_ADMIN_ROLE


async def _role_by_code(session: AsyncSession, role_code: str) -> Role:
    role = (
        await session.execute(
            select(Role).where(Role.code == role_code, Role.is_deleted.is_(False))
        )
    ).scalar_one_or_none()
    if role is None:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Unknown role.")
    return role


async def list_users(
    session: AsyncSession, *, skip: int = 0, limit: int = 50
) -> tuple[list[User], int]:
    """Paginated (<=100) list of non-deleted users + total count."""
    capped = min(max(limit, 1), MAX_PAGE_SIZE)
    total = (
        await session.execute(select(func.count(User.id)).where(User.is_deleted.is_(False)))
    ).scalar_one()
    rows = (
        (
            await session.execute(
                select(User)
                .where(User.is_deleted.is_(False))
                .order_by(User.created_at)
                .offset(max(skip, 0))
                .limit(capped)
            )
        )
        .scalars()
        .all()
    )
    return list(rows), total


async def get_user(session: AsyncSession, user_id: uuid.UUID) -> User:
    user = (
        await session.execute(select(User).where(User.id == user_id, User.is_deleted.is_(False)))
    ).scalar_one_or_none()
    if user is None:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 404, message="User not found.")
    return user


async def _live_branch_ids(session: AsyncSession) -> list[uuid.UUID]:
    return list(
        (await session.execute(select(Branch.id).where(Branch.is_deleted.is_(False)))).scalars()
    )


async def _replace_memberships(
    session: AsyncSession, *, actor: User, user_id: uuid.UUID, branch_ids: list[uuid.UUID]
) -> list[uuid.UUID]:
    """Make the user's live memberships EXACTLY `branch_ids` (soft-delete the rest,
    revive or insert the wanted ones). Unknown/deleted branch ids -> 422."""
    wanted = set(branch_ids)
    live = set(await _live_branch_ids(session))
    if not wanted <= live:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Unknown branch.")
    rows = (
        (await session.execute(select(UserBranch).where(UserBranch.user_id == user_id)))
        .scalars()
        .all()
    )
    seen: set[uuid.UUID] = set()
    for row in rows:
        seen.add(row.branch_id)
        should = row.branch_id in wanted
        if row.is_deleted == should:  # flip only when state differs
            row.is_deleted = not should
            row.updated_by = actor.id
    for bid in wanted - seen:
        session.add(UserBranch(user_id=user_id, branch_id=bid, created_by=actor.id))
    await session.flush()
    return sorted(wanted, key=str)


async def get_user_branch_ids(session: AsyncSession, user_id: uuid.UUID) -> list[uuid.UUID]:
    rows = (
        await session.execute(
            select(UserBranch.branch_id).where(
                UserBranch.user_id == user_id, UserBranch.is_deleted.is_(False)
            )
        )
    ).scalars()
    return sorted(rows, key=str)


async def set_user_branches(
    session: AsyncSession, *, actor: User, user: User, branch_ids: list[uuid.UUID]
) -> list[uuid.UUID]:
    """Replace a user's branch memberships (audited) and invalidate their sessions."""
    await iam_guard.assert_can_manage(session, actor, user)
    await iam_guard.assert_can_set_branches(
        session, actor, await get_user_branch_ids(session, user.id), branch_ids
    )
    result = await _replace_memberships(
        session, actor=actor, user_id=user.id, branch_ids=branch_ids
    )
    user.token_version = user.token_version + 1
    user.mobile_token_version = user.mobile_token_version + 1
    user.updated_by = actor.id
    await audit_service.record(
        session,
        AuditAction.USER_BRANCHES_CHANGED,
        actor=actor,
        entity_type="user",
        entity_id=user.id,
        metadata={"branches": [str(b) for b in result]},
    )
    await session.commit()
    return result


async def create_user(
    session: AsyncSession,
    *,
    actor: User,
    username: str,
    full_name: str,
    password: str,
    role_code: str,
    phone: str | None = None,
    branch_ids: list[uuid.UUID] | None = None,
) -> User:
    violations = validate_password_policy(password)
    if violations:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED, 422, message="Password policy.", details=violations
        )

    role = await _role_by_code(session, role_code)

    existing = (
        await session.execute(select(User.id).where(User.username == username))
    ).scalar_one_or_none()
    if existing is not None:
        raise ApiError(ErrorCode.USERNAME_TAKEN, 409)

    await iam_guard.assert_can_assign_role(session, actor, role)
    if branch_ids is not None:
        await iam_guard.assert_can_set_branches(session, actor, [], branch_ids)

    user = User(
        username=username,
        full_name=full_name,
        password_hash=hash_password(password),
        role_id=role.id,
        phone_encrypted=encrypt_phone(phone),
        created_by=actor.id,
        updated_by=actor.id,
    )
    session.add(user)
    await session.flush()

    # F-001: branch membership. Omitted -> the single live branch when there is
    # exactly one (single-pharmacy install); otherwise NO branch until the owner
    # assigns one (fail closed). super_admin is global and needs no membership.
    if branch_ids is None:
        live = await _live_branch_ids(session)
        branch_ids = live if len(live) == 1 else []
    await _replace_memberships(session, actor=actor, user_id=user.id, branch_ids=branch_ids)

    await audit_service.record(
        session,
        AuditAction.USER_CREATED,
        actor=actor,
        entity_type="user",
        entity_id=user.id,
        metadata={"username": username, "role": role_code},
    )
    await session.commit()
    await session.refresh(user)
    return user


async def update_user_profile(
    session: AsyncSession,
    *,
    actor: User,
    user: User,
    full_name: str | None = None,
    phone: str | None = None,
    set_phone: bool = False,
) -> User:
    """Update non-sensitive profile fields. `set_phone=True` applies `phone`
    (including clearing to None); otherwise phone is left untouched."""
    await iam_guard.assert_can_manage(session, actor, user)
    changed: list[str] = []
    if full_name is not None and full_name != user.full_name:
        user.full_name = full_name
        changed.append("full_name")
    if set_phone:
        user.phone_encrypted = encrypt_phone(phone)
        # The number itself is personal data and never goes in the trail.
        changed.append("phone")
    user.updated_by = actor.id
    if changed:
        await audit_service.record(
            session,
            AuditAction.USER_PROFILE_CHANGED,
            actor=actor,
            entity_type="user",
            entity_id=user.id,
            metadata={"fields": changed, "target_username": user.username},
        )
    await session.commit()
    await session.refresh(user)
    return user


async def change_user_role(
    session: AsyncSession, *, actor: User, user: User, role_code: str
) -> User:
    if user.id == actor.id:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="You cannot change your own role.")
    role = await _role_by_code(session, role_code)
    if user.role_id == role.id:
        return user  # no-op, no audit churn
    await iam_guard.assert_can_manage(session, actor, user)
    await iam_guard.assert_can_assign_role(session, actor, role)

    await _assert_super_admin_survives(
        session,
        user=user,
        removes_super_admin=_is_super_admin(user) and role.code != SUPER_ADMIN_ROLE,
    )

    user.role_id = role.id
    user.updated_by = actor.id
    user.token_version = user.token_version + 1  # re-issue JWT role claim
    user.mobile_token_version = user.mobile_token_version + 1
    await audit_service.record(
        session,
        AuditAction.USER_ROLE_CHANGED,
        actor=actor,
        entity_type="user",
        entity_id=user.id,
        metadata={"role": role_code},
    )
    await session.commit()
    await session.refresh(user)
    return user


async def set_user_active(session: AsyncSession, *, actor: User, user: User, active: bool) -> User:
    if not active and user.id == actor.id:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED, 422, message="You cannot deactivate your own account."
        )
    await iam_guard.assert_can_manage(session, actor, user)
    if user.is_active == active:
        return user  # no-op

    await _assert_super_admin_survives(
        session, user=user, removes_super_admin=not active and _is_super_admin(user)
    )

    user.is_active = active
    user.account_status = "active" if active else "deactivated"
    user.updated_by = actor.id
    if not active:
        # Log the user out everywhere; user.deactivated is an audited operation.
        user.token_version = user.token_version + 1
        user.mobile_token_version = user.mobile_token_version + 1
        await audit_service.record(
            session,
            AuditAction.USER_DEACTIVATED,
            actor=actor,
            entity_type="user",
            entity_id=user.id,
            metadata={"username": user.username},
        )
    else:
        await audit_service.record(
            session,
            AuditAction.USER_STATUS_CHANGED,
            actor=actor,
            entity_type="user",
            entity_id=user.id,
            metadata={"to": "active"},
        )
    await session.commit()
    await session.refresh(user)
    return user


async def set_user_status(
    session: AsyncSession,
    *,
    actor: User,
    user: User,
    status: str,
    reason: str,
) -> User:
    """Apply an administrative lifecycle state and invalidate active sessions."""
    allowed = {"pending", "active", "suspended", "deactivated"}
    reason = reason.strip()
    if status not in allowed or not reason:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED,
            422,
            message="A valid status and reason are required.",
        )
    if user.id == actor.id and status != "active":
        raise ApiError(
            ErrorCode.VALIDATION_FAILED,
            422,
            message="You cannot suspend your own account.",
        )
    await iam_guard.assert_can_manage(session, actor, user)
    if user.account_status == status:
        return user
    removing_access = status != "active" and user.account_status == "active"
    await _assert_super_admin_survives(
        session, user=user, removes_super_admin=removing_access and _is_super_admin(user)
    )
    previous = user.account_status
    user.account_status = status
    user.is_active = status == "active"
    user.status_reason = reason
    user.updated_by = actor.id
    user.token_version += 1
    user.mobile_token_version += 1
    await audit_service.record(
        session,
        AuditAction.USER_STATUS_CHANGED,
        actor=actor,
        entity_type="user",
        entity_id=user.id,
        metadata={"from": previous, "to": status, "reason": reason},
    )
    await session.commit()
    await session.refresh(user)
    return user


async def revoke_user_sessions(
    session: AsyncSession, *, actor: User, user: User, reason: str
) -> None:
    reason = reason.strip()
    if not reason:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="A reason is required.")
    await iam_guard.assert_can_manage(session, actor, user)
    user.token_version += 1
    user.mobile_token_version += 1
    user.updated_by = actor.id
    await audit_service.record(
        session,
        AuditAction.USER_SESSIONS_REVOKED,
        actor=actor,
        entity_type="user",
        entity_id=user.id,
        metadata={"reason": reason},
    )
    await session.commit()


async def reset_user_password(
    session: AsyncSession,
    *,
    actor: User,
    user: User,
    new_password: str,
    force_change: bool = True,
) -> None:
    violations = validate_password_policy(new_password)
    if violations:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED, 422, message="Password policy.", details=violations
        )
    await iam_guard.assert_can_manage(session, actor, user)
    user.password_hash = hash_password(new_password)
    user.password_change_required = force_change
    user.updated_by = actor.id
    # An admin reset is an account-takeover capability: it belongs in the
    # append-only trail, not only in the mobile device audit table.
    await audit_service.record(
        session,
        AuditAction.USER_PASSWORD_RESET,
        actor=actor,
        entity_type="user",
        entity_id=user.id,
        metadata={"target_username": user.username, "channel": "admin_reset"},
    )
    if force_change:
        await audit_service.record(
            session,
            AuditAction.USER_PASSWORD_CHANGE_REQUIRED,
            actor=actor,
            entity_type="user",
            entity_id=user.id,
            metadata={"target_username": user.username},
        )
    user.token_version = user.token_version + 1  # invalidate web sessions (CLAUDE.md)
    # G5: a password change cuts the phone too. `mobile_token_version` is the only
    # counter mobile tokens compare against, so leaving it alone would keep every
    # paired handset signed in with the old password's session.
    user.mobile_token_version = user.mobile_token_version + 1
    await mobile_audit(
        session,
        "token_version_bump",
        actor_user_id=user.id,
        detail={"reason": "password_reset", "channel": "mobile"},
    )
    await session.commit()


async def delete_user(session: AsyncSession, *, actor: User, user: User) -> None:
    if user.id == actor.id:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED,
            422,
            message="You cannot delete your own account.",
        )
    await iam_guard.assert_can_manage(session, actor, user)
    await _assert_super_admin_survives(
        session, user=user, removes_super_admin=user.is_active and _is_super_admin(user)
    )
    user.is_deleted = True
    user.is_active = False
    user.account_status = "deactivated"
    user.updated_by = actor.id
    user.token_version = user.token_version + 1
    user.mobile_token_version = user.mobile_token_version + 1
    await audit_service.record(
        session,
        AuditAction.USER_DEACTIVATED,
        actor=actor,
        entity_type="user",
        entity_id=user.id,
        metadata={"username": user.username, "deleted": True},
    )
    await session.commit()
