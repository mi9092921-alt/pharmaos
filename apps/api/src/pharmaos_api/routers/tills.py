"""The till registry endpoints (multi-till design §4, first slice).

What a first install needs: name the counter it runs on, in the branch it
created, without a command line. What a second counter needs: the same call,
from that counter's own browser, which is why ``GET /tills/current`` answers
"which till is asking" from the address the gateway vouched for rather than
from anything the caller types.

Permissions follow the device-configuration rules (the config router's): reading
takes ``settings.view``, changing takes ``settings.edit`` plus CSRF, and every
mutation is audited.
"""

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.db import get_session
from pharmaos_api.deps import get_current_user, require_permission
from pharmaos_api.errors import ApiError, ErrorCode, success_envelope
from pharmaos_api.models import Till, User
from pharmaos_api.security import client_identity
from pharmaos_api.security.csrf import enforce_csrf
from pharmaos_api.services import till_printer_service, till_service

router = APIRouter(prefix="/api/v1/tills", tags=["tills"])

_view = Depends(require_permission("settings.view"))
_edit = Depends(require_permission("settings.edit"))


def _branch_uuid(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED, 422, message="That is not a branch of this pharmacy."
        ) from exc


def _row(till: Till) -> dict[str, Any]:
    return {
        "id": str(till.id),
        "branch_id": str(till.branch_id),
        "code": till.code,
        "label": till.label,
        "client_address": till.client_address,
        "is_active": till.is_active,
        "created_at": till.created_at.isoformat() if till.created_at else None,
    }


class TillIn(BaseModel):
    label: str | None = Field(default=None, max_length=60)
    #: The branch the counter belongs to. Omitted means the device's first
    #: branch, which is what a fresh install has exactly one of.
    branch_id: str | None = Field(default=None, max_length=36)
    #: Only read on a first install, when there is no branch yet.
    branch_name: str | None = Field(default=None, max_length=120)
    #: Optional: the address of the counter being named. Omitted means "the
    #: counter making this call", which is what the first-run screen wants.
    client_address: str | None = Field(default=None, max_length=64)


class TillPatch(BaseModel):
    label: str | None = Field(default=None, max_length=60)
    is_active: bool | None = None


@router.get("", dependencies=[_view])
async def list_tills(session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    rows = await till_service.list_all(session)
    return success_envelope(
        {"client_address": client_identity.effective_address(), "items": [_row(t) for t in rows]}
    )


@router.get("/current", dependencies=[_view])
async def current_till(session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """The counter this request comes from, or null when it is not registered."""
    address = client_identity.effective_address()
    if not address or till_printer_service.reserved_address(address):
        return success_envelope({"till": None, "client_address": address})
    till = await till_service.get_by_address(session, address)
    return success_envelope(
        {"till": _row(till) if till is not None else None, "client_address": address}
    )


@router.post("")
async def create_till(
    body: TillIn,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
    _: None = _edit,
) -> dict[str, Any]:
    """Name a counter. Idempotent: the same address returns the existing till."""
    enforce_csrf(request)
    address = (body.client_address or client_identity.effective_address() or "").strip()
    branch_id = _branch_uuid(body.branch_id) if body.branch_id else None
    # First run has no branch yet: naming the counter names the pharmacy's one
    # branch at the same time, so the install never needs a second screen (or a
    # command line) before it can sell.
    branch = (
        await till_service.first_branch_or_create(session, actor=user, name=body.branch_name)
        if branch_id is None
        else None
    )
    till, created = await till_service.create(
        session,
        actor=user,
        branch_id=branch_id or branch.id,  # type: ignore[union-attr]
        address=address,
        label=body.label,
    )
    return success_envelope({**_row(till), "created": created})


@router.patch("/{till_id}")
async def update_till(
    till_id: str,
    body: TillPatch,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
    _: None = _edit,
) -> dict[str, Any]:
    enforce_csrf(request)
    try:
        till_uuid = uuid.UUID(till_id)
    except ValueError as exc:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED, 404, message="That till does not exist."
        ) from exc
    till = await till_service.update(
        session, actor=user, till_id=till_uuid, label=body.label, is_active=body.is_active
    )
    return success_envelope(_row(till))
