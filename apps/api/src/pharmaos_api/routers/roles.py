"""Custom role management endpoints."""

import uuid

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.db import get_session
from pharmaos_api.deps import get_current_user, require_capability
from pharmaos_api.errors import success_envelope
from pharmaos_api.models import User
from pharmaos_api.security.csrf import enforce_csrf
from pharmaos_api.services import role_management_service as svc
from pharmaos_api.services.authorization_service import (
    ROLES_MANAGE,
    ROLES_READ,
)

router = APIRouter(prefix="/api/v1/roles", tags=["roles"])
_read = Depends(require_capability(ROLES_READ))
_manage = Depends(require_capability(ROLES_MANAGE))


class CreateRoleIn(BaseModel):
    code: str = Field(min_length=3, max_length=50, pattern=r"^[a-z][a-z0-9_]{2,49}$")
    name_ar: str = Field(min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=255)


class RolePermissionsIn(BaseModel):
    permission_codes: list[str] = Field(max_length=500)


class CloneRoleIn(CreateRoleIn):
    source_role_id: uuid.UUID


@router.get("")
async def list_roles(
    session: AsyncSession = Depends(get_session),
    _: None = _read,
) -> dict[str, object]:
    return success_envelope(await svc.list_roles(session))


@router.post("")
async def create_role(
    body: CreateRoleIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _manage,
) -> dict[str, object]:
    enforce_csrf(request)
    role = await svc.create_role(
        session,
        actor=actor,
        code=body.code,
        name_ar=body.name_ar,
        description=body.description,
    )
    return success_envelope(role)


@router.post("/clone")
async def clone_role(
    body: CloneRoleIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _manage,
) -> dict[str, object]:
    enforce_csrf(request)
    role = await svc.clone_role(
        session,
        actor=actor,
        source_role_id=body.source_role_id,
        code=body.code,
        name_ar=body.name_ar,
        description=body.description,
    )
    return success_envelope(role)


@router.get("/compare")
async def compare_roles(
    role_ids: list[uuid.UUID] = Query(min_length=1, max_length=6),
    session: AsyncSession = Depends(get_session),
    _: None = _read,
) -> dict[str, object]:
    return success_envelope(await svc.compare_roles(session, role_ids))


@router.put("/{role_id}/permissions")
async def update_role_permissions(
    role_id: uuid.UUID,
    body: RolePermissionsIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _manage,
) -> dict[str, object]:
    enforce_csrf(request)
    result = await svc.update_permissions(
        session,
        actor=actor,
        role_id=role_id,
        permission_codes=body.permission_codes,
    )
    return success_envelope(result)


@router.post("/{role_id}/permissions/preview")
async def preview_role_permissions(
    role_id: uuid.UUID,
    body: RolePermissionsIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    _: None = _manage,
) -> dict[str, object]:
    enforce_csrf(request)
    return success_envelope(
        await svc.preview_permissions(
            session, role_id=role_id, permission_codes=body.permission_codes
        )
    )


@router.delete("/{role_id}")
async def delete_role(
    role_id: uuid.UUID,
    request: Request,
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _manage,
) -> dict[str, object]:
    enforce_csrf(request)
    await svc.delete_role(session, actor=actor, role_id=role_id)
    return success_envelope({"deleted": True})
