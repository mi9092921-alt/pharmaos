"""Custom-role management built on the shared permission catalog."""

from __future__ import annotations

import re
import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.audit import AuditAction
from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import Permission, Role, RolePermission, User
from pharmaos_api.services import audit_service, iam_guard

_CUSTOM_CODE = re.compile(r"^[a-z][a-z0-9_]{2,49}$")


async def _role(session: AsyncSession, role_id: uuid.UUID, *, lock: bool = False) -> Role:
    stmt = select(Role).where(Role.id == role_id, Role.is_deleted.is_(False))
    if lock:
        stmt = stmt.with_for_update()
    role = (await session.execute(stmt)).scalar_one_or_none()
    if role is None:
        raise ApiError(ErrorCode.NOT_FOUND, 404)
    return role


async def list_roles(session: AsyncSession) -> list[dict[str, object]]:
    rows = await session.execute(
        select(Role, func.count(User.id))
        .outerjoin(User, (User.role_id == Role.id) & User.is_deleted.is_(False))
        .where(Role.is_deleted.is_(False))
        .group_by(Role.id)
        .order_by(Role.is_system.desc(), Role.name_ar, Role.code)
    )
    role_rows = list(rows)
    codes_by_role: dict[uuid.UUID, list[str]] = {}
    grants = await session.execute(
        select(RolePermission.role_id, Permission.code)
        .join(Permission, RolePermission.permission_id == Permission.id)
        .where(
            RolePermission.role_id.in_([role.id for role, _ in role_rows]),
            RolePermission.is_deleted.is_(False),
            Permission.is_deleted.is_(False),
        )
        .order_by(Permission.code)
    )
    for role_id, code in grants:
        codes_by_role.setdefault(role_id, []).append(code)

    result: list[dict[str, object]] = []
    for role, user_count in role_rows:
        result.append(
            {
                "id": str(role.id),
                "code": role.code,
                "name_ar": role.name_ar,
                "description": role.description,
                "is_system": role.is_system,
                "user_count": int(user_count),
                "permissions": codes_by_role.get(role.id, []),
            }
        )
    return result


async def create_role(
    session: AsyncSession,
    *,
    actor: User,
    code: str,
    name_ar: str,
    description: str | None,
) -> dict[str, object]:
    if not _CUSTOM_CODE.fullmatch(code):
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Invalid custom role code.")
    name_ar = name_ar.strip()
    if not name_ar:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Role name is required.")
    existing = (await session.execute(select(Role).where(Role.code == code))).scalar_one_or_none()
    if existing is not None:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 409, message="Role code already exists.")
    role = Role(
        code=code,
        name_ar=name_ar,
        description=description.strip() if description else None,
        is_system=False,
        created_by=actor.id,
        updated_by=actor.id,
    )
    session.add(role)
    await session.flush()
    await audit_service.record(
        session,
        AuditAction.ROLE_CREATED,
        actor=actor,
        entity_type="role",
        entity_id=role.id,
        metadata={"code": code, "name_ar": role.name_ar},
    )
    await session.commit()
    await session.refresh(role)
    return {
        "id": str(role.id),
        "code": role.code,
        "name_ar": role.name_ar,
        "description": role.description,
        "is_system": role.is_system,
        "user_count": 0,
        "permissions": [],
    }


async def _permission_codes(session: AsyncSession, role_id: uuid.UUID) -> set[str]:
    rows = await session.execute(
        select(Permission.code)
        .join(RolePermission, RolePermission.permission_id == Permission.id)
        .where(
            RolePermission.role_id == role_id,
            RolePermission.is_deleted.is_(False),
            Permission.is_deleted.is_(False),
        )
    )
    return set(rows.scalars())


async def _user_count(session: AsyncSession, role_id: uuid.UUID) -> int:
    return int(
        (
            await session.execute(
                select(func.count(User.id)).where(
                    User.role_id == role_id, User.is_deleted.is_(False)
                )
            )
        ).scalar_one()
    )


async def clone_role(
    session: AsyncSession,
    *,
    actor: User,
    source_role_id: uuid.UUID,
    code: str,
    name_ar: str,
    description: str | None,
) -> dict[str, object]:
    source = await _role(session, source_role_id)
    if not _CUSTOM_CODE.fullmatch(code):
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Invalid custom role code.")
    if (
        await session.execute(select(Role.id).where(Role.code == code))
    ).scalar_one_or_none() is not None:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 409, message="Role code already exists.")
    name_ar = name_ar.strip()
    if not name_ar:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Role name is required.")
    await iam_guard.assert_can_grant(session, actor, await _permission_codes(session, source.id))
    role = Role(
        code=code,
        name_ar=name_ar,
        description=description.strip() if description else None,
        is_system=False,
        created_by=actor.id,
        updated_by=actor.id,
    )
    session.add(role)
    await session.flush()
    source_permissions = await session.execute(
        select(RolePermission).where(
            RolePermission.role_id == source.id,
            RolePermission.is_deleted.is_(False),
        )
    )
    for row in source_permissions.scalars():
        session.add(
            RolePermission(
                role_id=role.id,
                permission_id=row.permission_id,
                created_by=actor.id,
                updated_by=actor.id,
            )
        )
    await audit_service.record(
        session,
        AuditAction.ROLE_CREATED,
        actor=actor,
        entity_type="role",
        entity_id=role.id,
        metadata={"code": code, "cloned_from": source.code},
    )
    await session.commit()
    await session.refresh(role)
    return {
        "id": str(role.id),
        "code": role.code,
        "name_ar": role.name_ar,
        "description": role.description,
        "is_system": False,
        "user_count": 0,
        "permissions": sorted(await _permission_codes(session, role.id)),
    }


async def preview_permissions(
    session: AsyncSession,
    *,
    role_id: uuid.UUID,
    permission_codes: list[str],
) -> dict[str, object]:
    role = await _role(session, role_id)
    if role.is_system:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="System roles are read-only.")
    wanted = set(permission_codes)
    catalog = set(
        (
            await session.execute(
                select(Permission.code).where(
                    Permission.code.in_(wanted), Permission.is_deleted.is_(False)
                )
            )
        ).scalars()
    )
    unknown = sorted(wanted - catalog)
    if unknown:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED,
            422,
            message="One or more permissions are not in the catalog.",
            details={"unknown_codes": unknown},
        )
    current = await _permission_codes(session, role.id)
    return {
        "role_id": str(role.id),
        "added": sorted(wanted - current),
        "removed": sorted(current - wanted),
        "affected_users": await _user_count(session, role.id),
    }


async def delete_role(session: AsyncSession, *, actor: User, role_id: uuid.UUID) -> None:
    role = await _role(session, role_id, lock=True)
    if role.is_system:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="System roles cannot be deleted.")
    users = await _user_count(session, role.id)
    if users:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED,
            409,
            message="A role assigned to users cannot be deleted.",
            details={"user_count": users},
        )
    role.is_deleted = True
    role.updated_by = actor.id
    rows = (
        await session.execute(
            select(RolePermission).where(
                RolePermission.role_id == role.id, RolePermission.is_deleted.is_(False)
            )
        )
    ).scalars()
    for row in rows:
        row.is_deleted = True
        row.updated_by = actor.id
    await audit_service.record(
        session,
        AuditAction.ROLE_DELETED,
        actor=actor,
        entity_type="role",
        entity_id=role.id,
        metadata={"code": role.code},
    )
    await session.commit()


async def compare_roles(session: AsyncSession, role_ids: list[uuid.UUID]) -> dict[str, object]:
    unique_ids = list(dict.fromkeys(role_ids))
    if not unique_ids or len(unique_ids) > 6:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED,
            422,
            message="Choose between one and six roles.",
        )
    rows = (
        (
            await session.execute(
                select(Role).where(Role.id.in_(unique_ids), Role.is_deleted.is_(False))
            )
        )
        .scalars()
        .all()
    )
    if len(rows) != len(unique_ids):
        raise ApiError(ErrorCode.NOT_FOUND, 404)
    grants = {role.id: await _permission_codes(session, role.id) for role in rows}
    catalog = await session.execute(
        select(Permission.code).where(Permission.is_deleted.is_(False)).order_by(Permission.code)
    )
    return {
        "roles": [
            {"id": str(role.id), "code": role.code, "name_ar": role.name_ar} for role in rows
        ],
        "permissions": [
            {
                "code": code,
                "grants": {str(role.id): code in grants[role.id] for role in rows},
            }
            for code in catalog.scalars()
        ],
    }


async def update_permissions(
    session: AsyncSession,
    *,
    actor: User,
    role_id: uuid.UUID,
    permission_codes: list[str],
) -> dict[str, object]:
    role = await _role(session, role_id, lock=True)
    if role.is_system:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED,
            422,
            message="System role permissions are managed by the code-defined seed.",
        )
    wanted = set(permission_codes)
    current_codes = await _permission_codes(session, role.id)
    catalog = {
        permission.code: permission
        for permission in (
            await session.execute(
                select(Permission).where(
                    Permission.code.in_(wanted), Permission.is_deleted.is_(False)
                )
            )
        ).scalars()
    }
    unknown = sorted(wanted - set(catalog))
    if unknown:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED,
            422,
            message="One or more permissions are not in the catalog.",
            details={"unknown_codes": unknown},
        )
    # Removing is as privileged as adding, and reaches every holder of the role.
    changed = wanted ^ current_codes
    await iam_guard.assert_can_grant(session, actor, changed)
    if changed:
        holders = await session.execute(
            select(User).where(User.role_id == role.id, User.is_deleted.is_(False))
        )
        for holder in holders.scalars().all():
            await iam_guard.assert_can_manage(session, actor, holder)
    rows = (
        await session.execute(
            select(RolePermission).where(RolePermission.role_id == role.id).with_for_update()
        )
    ).scalars()
    existing = {row.permission_id: row for row in rows}
    for permission in catalog.values():
        row = existing.get(permission.id)
        if row is None:
            session.add(
                RolePermission(
                    role_id=role.id,
                    permission_id=permission.id,
                    created_by=actor.id,
                    updated_by=actor.id,
                )
            )
        elif row.is_deleted:
            row.is_deleted = False
            row.updated_by = actor.id
    for row in existing.values():
        if row.permission_id not in {permission.id for permission in catalog.values()}:
            row.is_deleted = True
            row.updated_by = actor.id
    role.updated_by = actor.id
    await audit_service.record(
        session,
        AuditAction.ROLE_PERMISSIONS_CHANGED,
        actor=actor,
        entity_type="role",
        entity_id=role.id,
        metadata={"code": role.code, "permissions": sorted(wanted)},
    )
    affected_users = await _user_count(session, role.id)
    await session.commit()
    return {
        "id": str(role.id),
        "code": role.code,
        "permissions": sorted(wanted),
        "added": sorted(wanted - current_codes),
        "removed": sorted(current_codes - wanted),
        "affected_users": affected_users,
    }
