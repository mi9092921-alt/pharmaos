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

import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.config import get_settings
from pharmaos_api.db import get_session
from pharmaos_api.deps import get_current_user, require_permission
from pharmaos_api.errors import ApiError, ErrorCode, success_envelope
from pharmaos_api.models import Till, TillPrinter, User
from pharmaos_api.security import client_identity
from pharmaos_api.security.csrf import enforce_csrf
from pharmaos_api.services import till_gateway_service, till_printer_service, till_service

logger = logging.getLogger(__name__)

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


def _printer_row(printer: TillPrinter | None) -> dict[str, Any] | None:
    if printer is None:
        return None
    return {
        "label": printer.label,
        "host": printer.printer_host,
        "port": printer.printer_port,
        # The address the row itself carries: when it differs from the till's, the
        # setting followed the counter through a renumbering and the screen can
        # say so instead of showing a mystery.
        "client_address": printer.client_address,
    }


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


async def _apply_gateway(session: AsyncSession, user: User) -> till_gateway_service.GatewayApply:
    """A till change that moves the allowlist must reach the edge, or not commit.

    The registry row and the gateway config are one fact: if the config cannot be
    written or the gateway will not reload, the row change is rolled back and the
    caller is told why. Never a database that says "revoked" next to a gateway
    that still admits the counter.
    """
    try:
        return await till_gateway_service.sync(session, actor=user)
    except till_gateway_service.TillGatewayError as exc:
        await session.rollback()
        raise ApiError(ErrorCode.TILL_GATEWAY_FAILED, exc.status, message=str(exc)) from exc


async def _commit_till_change(
    session: AsyncSession, state: till_gateway_service.GatewayApply
) -> None:
    """Commit the row and the gateway change together, or put the edge back.

    The window this closes: the config was written and the gateway reloaded, then
    the commit failed. Left alone that is an edge admitting a till the registry
    never recorded, so the previous config is written back and the gateway
    restarted on it. If even that fails, the next start reconciles from the
    registry (till_gateway_service.reconcile).
    """
    try:
        await session.commit()
    except Exception:
        await session.rollback()
        restored = await till_gateway_service.restore_previous(state)
        logger.error(
            "till change could not be committed; gateway restored=%s (%s)",
            restored,
            till_gateway_service.describe(state),
        )
        raise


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
    #: Re-point the counter after the router gave it a new address. The printer
    #: follows the counter (services/till_service.update), and the gateway
    #: allowlist is re-synced from the registry by the router.
    client_address: str | None = Field(default=None, max_length=64)


class LanAccessIn(BaseModel):
    #: False = no till address is admitted at the edge; the local device keeps
    #: working on loopback. The only supported way to serve nobody.
    enabled: bool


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


@router.get("/status", dependencies=[_view])
async def till_status(session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """The till screen's one call: live gateway state plus every till, with context.

    Everything about the gateway is computed on this request (see
    ``till_gateway_service.status``): the config is read from disk, the helper is
    stat-ed, the switch is read, and the two allowlists are compared. The per-till
    extras are what the row itself cannot say: its printer, and the newest audited
    activity from its address, which is the only "last seen" this device records.
    """
    status = await till_gateway_service.status(session)
    tills = await till_service.list_all(session)
    rows = await till_printer_service.list_all(session)
    # The registry link answers first: a counter keeps its printer when its
    # address changes, and the address it left behind stops pointing at it.
    by_till = {printer.till_id: printer for printer in rows if printer.till_id is not None}
    by_address = {printer.client_address: printer for printer in rows}
    activity = await till_service.last_activity(session, [till.client_address for till in tills])
    status["tills"] = [
        {
            **_row(till),
            "printer": _printer_row(by_till.get(till.id) or by_address.get(till.client_address)),
            "last_activity": activity.get(till.client_address),
        }
        for till in tills
    ]
    status["counts"] = {
        "total": len(tills),
        "active": sum(1 for till in tills if till.is_active),
    }
    # What a counter with no printer row of its own prints on, so the editor can
    # say it instead of leaving the fallback a mystery.
    cfg = get_settings()
    status["device_default"] = {
        "printer_host": cfg.printer_host,
        "printer_port": cfg.printer_port,
    }
    return success_envelope(status)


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
        commit=False,
    )
    state = await _apply_gateway(session, user)
    await _commit_till_change(session, state)
    await session.refresh(till)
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
        session,
        actor=user,
        till_id=till_uuid,
        label=body.label,
        is_active=body.is_active,
        address=body.client_address,
        commit=False,
    )
    state = await _apply_gateway(session, user)
    await _commit_till_change(session, state)
    await session.refresh(till)
    return success_envelope(_row(till))


@router.get("/lan-access", dependencies=[_view])
async def lan_access_state() -> dict[str, Any]:
    """Whether tills may reach this device over the LAN at all."""
    state = till_gateway_service.read_lan_access()
    return success_envelope({"enabled": state.enabled, "updated_at": state.updated_at})


@router.post("/lan-access")
async def set_lan_access(
    body: LanAccessIn,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
    _: None = _edit,
) -> dict[str, Any]:
    """Turn LAN access off or on for the whole device (reversible, audited).

    This is the administrative decision that lets the gateway serve nobody. It is
    deliberately not reachable by editing a till: a till edit can never leave the
    edge with no counter (that is a 409), and this can never be undone by one.
    """
    enforce_csrf(request)
    try:
        state = await till_gateway_service.set_lan_access(session, actor=user, enabled=body.enabled)
    except till_gateway_service.TillGatewayError as exc:
        await session.rollback()
        raise ApiError(ErrorCode.TILL_GATEWAY_FAILED, exc.status, message=str(exc)) from exc
    await _commit_till_change(session, state)
    return success_envelope(
        {
            "enabled": state.lan_access,
            "addresses": list(state.addresses),
            "reloaded": state.reloaded,
        }
    )
