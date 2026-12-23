"""User & role management endpoints (P1-M3).

Reads, writes and permission overrides are guarded separately (`users.view`,
`users.manage`, `permissions.manage`; `settings.users` covers all three).
Mutations enforce CSRF. Responses use the unified envelope
and never leak the password hash or the raw encrypted phone.
"""

import uuid
from datetime import datetime
from typing import Literal, cast

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.db import get_session
from pharmaos_api.deps import get_current_user, require_capability
from pharmaos_api.errors import success_envelope
from pharmaos_api.models import User
from pharmaos_api.security.csrf import enforce_csrf
from pharmaos_api.services import access_management_service as access_svc
from pharmaos_api.services import users_admin_service as svc
from pharmaos_api.services.authorization_service import (
    OVERRIDES_MANAGE,
    USER_ACCESS_READ,
    USERS_MANAGE,
    USERS_READ,
)
from pharmaos_api.services.user_service import safe_get_user_phone

router = APIRouter(prefix="/api/v1/users", tags=["users"])

# Reads and writes are separate capabilities (see authorization_service).
_read = Depends(require_capability(USERS_READ))
_manage = Depends(require_capability(USERS_MANAGE))
_access_read = Depends(require_capability(USER_ACCESS_READ))
_overrides = Depends(require_capability(OVERRIDES_MANAGE))

_USERNAME = Field(min_length=3, max_length=50, pattern=r"^[A-Za-z0-9._-]+$")
_PASSWORD = Field(min_length=8, max_length=128)
_FULL_NAME = Field(min_length=1, max_length=255)


class CreateUserIn(BaseModel):
    username: str = _USERNAME
    full_name: str = _FULL_NAME
    password: str = _PASSWORD
    role_code: str = Field(min_length=1, max_length=50)
    phone: str | None = Field(default=None, max_length=32)
    # F-001: branches the user may work in (omitted = the single branch on a
    # one-branch install, otherwise none until assigned; super_admin is global).
    branch_ids: list[uuid.UUID] | None = Field(default=None, max_length=100)


class SetBranchesIn(BaseModel):
    branch_ids: list[uuid.UUID] = Field(max_length=100)


class UpdateProfileIn(BaseModel):
    full_name: str | None = Field(default=None, min_length=1, max_length=255)
    phone: str | None = Field(default=None, max_length=32)
    set_phone: bool = False


class ChangeRoleIn(BaseModel):
    role_code: str = Field(min_length=1, max_length=50)


class SetActiveIn(BaseModel):
    active: bool


class SetStatusIn(BaseModel):
    status: Literal["pending", "active", "suspended", "deactivated"]
    reason: str = Field(min_length=3, max_length=500)


class ResetPasswordIn(BaseModel):
    new_password: str = _PASSWORD
    force_change: bool = True


class RevokeSessionsIn(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class PermissionOverrideChangeIn(BaseModel):
    code: str = Field(min_length=1, max_length=100)
    effect: Literal["allow", "deny", "inherit"]
    expires_at: datetime | None = None


class PermissionOverridesIn(BaseModel):
    expected_version: int = Field(ge=0)
    reason: str = Field(min_length=3, max_length=500)
    changes: list[PermissionOverrideChangeIn] = Field(min_length=1, max_length=500)


def _serialize(user: User) -> dict[str, object]:
    """Safe public representation — decrypted phone for an authorized (super_admin) read."""
    return {
        "id": str(user.id),
        "username": user.username,
        "full_name": user.full_name,
        "role": user.role.code if user.role is not None else None,
        "phone": safe_get_user_phone(user),
        "is_active": user.is_active,
        "account_status": user.account_status,
        "password_change_required": user.password_change_required,
        "last_login_at": user.last_login_at.isoformat() if user.last_login_at else None,
        "status_reason": user.status_reason,
        "created_at": user.created_at.isoformat(),
    }


@router.get("")
async def list_users(
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=svc.MAX_PAGE_SIZE),
    session: AsyncSession = Depends(get_session),
    _: None = _read,
) -> dict[str, object]:
    users, total = await svc.list_users(session, skip=skip, limit=limit)
    return success_envelope(
        [_serialize(u) for u in users],
        meta={"page": skip // limit + 1, "total": total, "per_page": limit},
    )


@router.post("")
async def create_user(
    body: CreateUserIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _manage,
) -> dict[str, object]:
    enforce_csrf(request)
    user = await svc.create_user(
        session,
        actor=actor,
        username=body.username,
        full_name=body.full_name,
        password=body.password,
        role_code=body.role_code,
        phone=body.phone,
        branch_ids=body.branch_ids,
    )
    return success_envelope(_serialize(user))


@router.get("/{user_id}/branches")
async def get_user_branches(
    user_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    _: None = _read,
) -> dict[str, object]:
    user = await svc.get_user(session, user_id)
    ids = await svc.get_user_branch_ids(session, user.id)
    return success_envelope({"branch_ids": [str(b) for b in ids]})


@router.get("/{user_id}/access")
async def get_user_access(
    user_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    _: None = _access_read,
) -> dict[str, object]:
    user = await svc.get_user(session, user_id)
    return success_envelope(await access_svc.effective_access(session, user))


@router.put("/{user_id}/permission-overrides")
async def update_user_permission_overrides(
    user_id: uuid.UUID,
    body: PermissionOverridesIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _overrides,
) -> dict[str, object]:
    enforce_csrf(request)
    user = await svc.get_user(session, user_id)
    result = await access_svc.update_overrides(
        session,
        actor=actor,
        target=user,
        expected_version=body.expected_version,
        reason=body.reason,
        changes=[cast(access_svc.OverrideChange, change.model_dump()) for change in body.changes],
    )
    return success_envelope(result)


@router.put("/{user_id}/branches")
async def set_user_branches(
    user_id: uuid.UUID,
    body: SetBranchesIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _manage,
) -> dict[str, object]:
    enforce_csrf(request)
    user = await svc.get_user(session, user_id)
    ids = await svc.set_user_branches(session, actor=actor, user=user, branch_ids=body.branch_ids)
    return success_envelope({"branch_ids": [str(b) for b in ids]})


@router.get("/{user_id}")
async def get_user(
    user_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    _: None = _read,
) -> dict[str, object]:
    user = await svc.get_user(session, user_id)
    return success_envelope(_serialize(user))


@router.patch("/{user_id}")
async def update_profile(
    user_id: uuid.UUID,
    body: UpdateProfileIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _manage,
) -> dict[str, object]:
    enforce_csrf(request)
    user = await svc.get_user(session, user_id)
    user = await svc.update_user_profile(
        session,
        actor=actor,
        user=user,
        full_name=body.full_name,
        phone=body.phone,
        set_phone=body.set_phone,
    )
    return success_envelope(_serialize(user))


@router.post("/{user_id}/role")
async def change_role(
    user_id: uuid.UUID,
    body: ChangeRoleIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _manage,
) -> dict[str, object]:
    enforce_csrf(request)
    user = await svc.get_user(session, user_id)
    user = await svc.change_user_role(session, actor=actor, user=user, role_code=body.role_code)
    return success_envelope(_serialize(user))


@router.post("/{user_id}/active")
async def set_active(
    user_id: uuid.UUID,
    body: SetActiveIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _manage,
) -> dict[str, object]:
    enforce_csrf(request)
    user = await svc.get_user(session, user_id)
    user = await svc.set_user_active(session, actor=actor, user=user, active=body.active)
    return success_envelope(_serialize(user))


@router.post("/{user_id}/status")
async def set_status(
    user_id: uuid.UUID,
    body: SetStatusIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _manage,
) -> dict[str, object]:
    enforce_csrf(request)
    user = await svc.get_user(session, user_id)
    user = await svc.set_user_status(
        session, actor=actor, user=user, status=body.status, reason=body.reason
    )
    return success_envelope(_serialize(user))


@router.post("/{user_id}/sessions/revoke")
async def revoke_sessions(
    user_id: uuid.UUID,
    body: RevokeSessionsIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _manage,
) -> dict[str, object]:
    enforce_csrf(request)
    user = await svc.get_user(session, user_id)
    await svc.revoke_user_sessions(session, actor=actor, user=user, reason=body.reason)
    return success_envelope({"revoked": True})


@router.post("/{user_id}/reset-password")
async def reset_password(
    user_id: uuid.UUID,
    body: ResetPasswordIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _manage,
) -> dict[str, object]:
    enforce_csrf(request)
    user = await svc.get_user(session, user_id)
    await svc.reset_user_password(
        session,
        actor=actor,
        user=user,
        new_password=body.new_password,
        force_change=body.force_change,
    )
    return success_envelope({"reset": True})


@router.delete("/{user_id}")
async def delete_user(
    user_id: uuid.UUID,
    request: Request,
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _manage,
) -> dict[str, object]:
    enforce_csrf(request)
    user = await svc.get_user(session, user_id)
    await svc.delete_user(session, actor=actor, user=user)
    return success_envelope({"deleted": True})
