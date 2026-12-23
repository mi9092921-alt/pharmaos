"""Central authorization decisions for RBAC plus user overrides.

Routes, conditional business logic, and mobile authentication all call this
module so a permission cannot have different answers in different paths.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.models import Permission, RolePermission, User, UserPermissionOverride


@dataclass(frozen=True)
class PermissionAccess:
    code: str
    granted: bool
    source: str
    role_granted: bool = False
    effect: str | None = None
    expires_at: datetime | None = None
    risk_level: str = "low"
    requires_step_up: bool = False
    scope: str = "branch"


class AuthorizationService:
    """Session-bound facade used by application code for authorization."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def has_permission(self, user: User, permission_code: str) -> bool:
        return await has_permission(self.session, user, permission_code)

    async def has_any_permission(self, user: User, permission_codes: tuple[str, ...]) -> bool:
        return await has_any_permission(self.session, user, permission_codes)

    async def has_all_permissions(self, user: User, permission_codes: tuple[str, ...]) -> bool:
        return await has_all_permissions(self.session, user, permission_codes)

    async def get_effective_permissions(self, user: User) -> list[PermissionAccess]:
        return await get_effective_permissions(self.session, user)

    async def explain(self, user: User, permission_code: str) -> PermissionAccess:
        return await explain_authorization(self.session, user, permission_code)


def _now() -> datetime:
    return datetime.now(UTC)


async def _catalog(session: AsyncSession) -> dict[str, Permission]:
    rows = await session.execute(
        select(Permission).where(Permission.is_deleted.is_(False)).order_by(Permission.code)
    )
    return {permission.code: permission for permission in rows.scalars()}


async def _role_codes(session: AsyncSession, user: User) -> set[str]:
    if user.role_id is None:
        return set()
    rows = await session.execute(
        select(Permission.code)
        .join(RolePermission, RolePermission.permission_id == Permission.id)
        .where(
            RolePermission.role_id == user.role_id,
            RolePermission.is_deleted.is_(False),
            Permission.is_deleted.is_(False),
        )
    )
    return set(rows.scalars())


async def _active_overrides(
    session: AsyncSession, user_id: uuid.UUID
) -> dict[str, UserPermissionOverride]:
    now = _now()
    rows = await session.execute(
        select(UserPermissionOverride, Permission.code)
        .join(Permission, Permission.id == UserPermissionOverride.permission_id)
        .where(
            UserPermissionOverride.user_id == user_id,
            UserPermissionOverride.is_deleted.is_(False),
            UserPermissionOverride.revoked_at.is_(None),
            Permission.is_deleted.is_(False),
            (UserPermissionOverride.expires_at.is_(None))
            | (UserPermissionOverride.expires_at > now),
        )
    )
    return {code: override for override, code in rows}


async def get_effective_permissions(session: AsyncSession, user: User) -> list[PermissionAccess]:
    """Return the complete catalog with the effective source for each code."""
    catalog = await _catalog(session)
    role_codes = await _role_codes(session, user)
    overrides = await _active_overrides(session, user.id)
    account_active = user.is_active and user.account_status == "active" and not user.is_deleted
    result: list[PermissionAccess] = []
    for code, permission in catalog.items():
        override = overrides.get(code)
        if override is not None:
            granted = account_active and override.effect == "allow"
            source = "user_allow" if override.effect == "allow" else "user_deny"
            role_granted = code in role_codes
            effect = override.effect
            expires_at = override.expires_at
        else:
            granted = account_active and code in role_codes
            source = "role" if granted else "none"
            role_granted = code in role_codes
            effect = None
            expires_at = None
        result.append(
            PermissionAccess(
                code=code,
                granted=granted,
                source=source,
                role_granted=role_granted,
                effect=effect,
                expires_at=expires_at,
                risk_level=permission.risk_level,
                requires_step_up=permission.requires_step_up,
                scope=permission.scope,
            )
        )
    return result


async def has_permission(session: AsyncSession, user: User, permission_code: str) -> bool:
    if user.is_deleted or not user.is_active or user.account_status != "active":
        return False
    catalog = await _catalog(session)
    if permission_code not in catalog:
        return False
    override = (await _active_overrides(session, user.id)).get(permission_code)
    if override is not None:
        return override.effect == "allow"
    return permission_code in await _role_codes(session, user)


async def has_any_permission(
    session: AsyncSession, user: User, permission_codes: tuple[str, ...]
) -> bool:
    effective = {
        item.code for item in await get_effective_permissions(session, user) if item.granted
    }
    return bool(effective.intersection(permission_codes))


async def has_aliased_permission(
    session: AsyncSession, user: User, permission_codes: tuple[str, ...]
) -> bool:
    """For codes naming the SAME capability (legacy and new): a deny on any wins."""
    items = [
        item
        for item in await get_effective_permissions(session, user)
        if item.code in permission_codes
    ]
    if any(item.effect == "deny" for item in items):
        return False
    return any(item.granted for item in items)


@dataclass(frozen=True)
class Capability:
    """Codes that grant an IAM capability, and those whose deny refuses it.

    `refused_by` holds only codes naming the capability itself, so denying a
    stronger code (users.manage) does not also take away the read it implies.
    """

    granted_by: tuple[str, ...]
    refused_by: tuple[str, ...]


# The IAM read/manage matrix. `settings.users` is the legacy code for all of it.
# The web mirror is apps/web/src/lib/iam-access.ts.
USERS_READ = Capability(
    ("settings.users", "users.view", "users.manage"), ("settings.users", "users.view")
)
USERS_MANAGE = Capability(("settings.users", "users.manage"), ("settings.users", "users.manage"))
OVERRIDES_MANAGE = Capability(
    ("settings.users", "permissions.manage"), ("settings.users", "permissions.manage")
)
USER_ACCESS_READ = Capability(
    ("settings.users", "users.view", "users.manage", "permissions.manage"), ("settings.users",)
)
# users.manage reads roles because assigning one needs the list.
ROLES_READ = Capability(
    ("settings.users", "roles.view", "roles.manage", "users.manage"),
    ("settings.users", "roles.view"),
)
ROLES_MANAGE = Capability(("settings.users", "roles.manage"), ("settings.users", "roles.manage"))
CATALOG_READ = Capability(
    ("settings.users", "permissions.view", "permissions.manage", "roles.view", "roles.manage"),
    ("settings.users", "permissions.view"),
)


async def has_capability(session: AsyncSession, user: User, capability: Capability) -> bool:
    items = await get_effective_permissions(session, user)
    if any(i.effect == "deny" and i.code in capability.refused_by for i in items):
        return False
    return any(i.granted and i.code in capability.granted_by for i in items)


async def has_all_permissions(
    session: AsyncSession, user: User, permission_codes: tuple[str, ...]
) -> bool:
    effective = {
        item.code for item in await get_effective_permissions(session, user) if item.granted
    }
    return set(permission_codes).issubset(effective)


async def explain_authorization(
    session: AsyncSession, user: User, permission_code: str
) -> PermissionAccess:
    for item in await get_effective_permissions(session, user):
        if item.code == permission_code:
            return item
    return PermissionAccess(code=permission_code, granted=False, source="unknown")
