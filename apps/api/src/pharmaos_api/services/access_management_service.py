"""Atomic management of individual permission overrides."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal, TypedDict

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.audit import AuditAction
from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import Permission, User, UserPermissionOverride
from pharmaos_api.services import audit_service, iam_guard
from pharmaos_api.services.authorization_service import (
    get_effective_permissions,
    has_aliased_permission,
)


class OverrideChange(TypedDict):
    code: str
    effect: Literal["allow", "deny", "inherit"]
    expires_at: datetime | None


def _now() -> datetime:
    return datetime.now(UTC)


async def permission_catalog(session: AsyncSession) -> list[Permission]:
    rows = await session.execute(
        select(Permission).where(Permission.is_deleted.is_(False)).order_by(Permission.code)
    )
    return list(rows.scalars())


async def effective_access(session: AsyncSession, user: User) -> dict[str, object]:
    items = await get_effective_permissions(session, user)
    return {
        "user_id": str(user.id),
        "version": user.access_version,
        "permissions": [
            {
                "code": item.code,
                "granted": item.granted,
                "source": item.source,
                "role_granted": item.role_granted,
                "effect": item.effect,
                "expires_at": item.expires_at.isoformat() if item.expires_at else None,
                "risk_level": item.risk_level,
                "requires_step_up": item.requires_step_up,
                "scope": item.scope,
            }
            for item in items
        ],
    }


async def update_overrides(
    session: AsyncSession,
    *,
    actor: User,
    target: User,
    expected_version: int,
    reason: str,
    changes: list[OverrideChange],
) -> dict[str, object]:
    """Apply a complete override batch or no changes at all."""
    reason = reason.strip()
    if not reason:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="A reason is required.")
    if not changes:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="At least one change is required.")
    if actor.id == target.id:
        raise ApiError(ErrorCode.PERMISSION_DENIED, 403)
    if not await has_aliased_permission(session, actor, ("settings.users", "permissions.manage")):
        raise ApiError(ErrorCode.PERMISSION_DENIED, 403)

    locked_target = (
        await session.execute(
            select(User)
            .where(User.id == target.id, User.is_deleted.is_(False))
            .with_for_update(of=User)
            # The route already loaded this user: re-read the locked row's version.
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if locked_target is None:
        raise ApiError(ErrorCode.NOT_FOUND, 404)
    if locked_target.access_version != expected_version:
        raise ApiError(ErrorCode.CONCURRENT_MODIFICATION, 409)

    codes = [change["code"] for change in changes]
    if len(codes) != len(set(codes)):
        raise ApiError(
            ErrorCode.VALIDATION_FAILED,
            422,
            message="A permission may appear only once in a batch.",
        )
    permissions = {
        permission.code: permission
        for permission in (
            await session.execute(
                select(Permission).where(
                    Permission.code.in_(codes), Permission.is_deleted.is_(False)
                )
            )
        ).scalars()
    }
    missing = sorted(set(codes) - set(permissions))
    if missing:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED,
            422,
            message="One or more permissions are not in the catalog.",
            details={"unknown_codes": missing},
        )

    await iam_guard.assert_can_manage(session, actor, locked_target)
    await iam_guard.assert_can_grant(
        session, actor, [c["code"] for c in changes if c["effect"] == "allow"]
    )

    existing_rows = (
        await session.execute(
            select(UserPermissionOverride)
            .where(
                UserPermissionOverride.user_id == locked_target.id,
                UserPermissionOverride.permission_id.in_([p.id for p in permissions.values()]),
                UserPermissionOverride.is_deleted.is_(False),
                UserPermissionOverride.revoked_at.is_(None),
            )
            .with_for_update()
        )
    ).scalars()
    existing = {row.permission_id: row for row in existing_rows}
    changed_codes: list[str] = []
    for change in changes:
        code = change["code"]
        effect = change["effect"]
        expires_at = change.get("expires_at")
        if expires_at is not None and expires_at.tzinfo is None:
            raise ApiError(
                ErrorCode.VALIDATION_FAILED,
                422,
                message="Expiry must include a timezone.",
            )
        if expires_at is not None and expires_at <= _now():
            raise ApiError(
                ErrorCode.VALIDATION_FAILED, 422, message="Expiry must be in the future."
            )
        permission = permissions[code]
        current = existing.get(permission.id)
        if effect == "inherit":
            if current is not None:
                current.revoked_at = _now()
                current.revoked_by = actor.id
                current.is_deleted = True
                current.updated_by = actor.id
                current.version += 1
                changed_codes.append(code)
                await audit_service.record(
                    session,
                    AuditAction.USER_PERMISSION_RESTORED,
                    actor=actor,
                    entity_type="user_permission_override",
                    entity_id=locked_target.id,
                    metadata={"permission": code, "reason": reason},
                )
            continue
        if current is not None and current.effect == effect:
            current.reason = reason
            current.expires_at = expires_at
            current.version += 1
            current.updated_by = actor.id
        else:
            if current is not None:
                current.revoked_at = _now()
                current.revoked_by = actor.id
                current.is_deleted = True
                current.updated_by = actor.id
                current.version += 1
            session.add(
                UserPermissionOverride(
                    user_id=locked_target.id,
                    permission_id=permission.id,
                    effect=effect,
                    reason=reason,
                    expires_at=expires_at,
                    created_by=actor.id,
                    updated_by=actor.id,
                )
            )
        changed_codes.append(code)
        await audit_service.record(
            session,
            (
                AuditAction.USER_PERMISSION_GRANTED
                if effect == "allow"
                else AuditAction.USER_PERMISSION_DENIED
            ),
            actor=actor,
            entity_type="user_permission_override",
            entity_id=locked_target.id,
            metadata={"permission": code, "effect": effect, "reason": reason},
        )

    if changed_codes:
        locked_target.access_version += 1
        locked_target.updated_by = actor.id
    await session.commit()
    await session.refresh(locked_target)
    return await effective_access(session, locked_target)
