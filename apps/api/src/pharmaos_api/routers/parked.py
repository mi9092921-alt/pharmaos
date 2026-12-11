"""Parked-sale endpoints (WAVE 2 / B18) — "تعليق البيع".

  park / resume / requeue / cancel = sales.create (the cashier holding the
                           counter parks and claims their own cart; a requeue
                           also admits a manager, enforced in the service)
  list / get             = sales.view

Nothing here moves money or stock: a parked cart is a note to self, and the sale
it becomes is the ordinary /pos/sale call.
"""

import uuid
from decimal import Decimal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.db import get_session
from pharmaos_api.deps import get_current_user, require_permission
from pharmaos_api.errors import success_envelope
from pharmaos_api.models import User
from pharmaos_api.security.csrf import enforce_csrf
from pharmaos_api.services import parked_sale_service as svc

router = APIRouter(prefix="/api/v1/pos/parked", tags=["parked-sales"])

_sell = Depends(require_permission("sales.create"))
_view = Depends(require_permission("sales.view"))


class ParkIn(BaseModel):
    branch_id: uuid.UUID
    cart: dict[str, object]
    label: str | None = Field(default=None, max_length=120)
    customer_id: uuid.UUID | None = None
    expected_total: Decimal | None = Field(default=None, ge=0, le=Decimal("100000000"))
    currency_code: str | None = Field(default=None, min_length=3, max_length=3)


class ResumeIn(BaseModel):
    invoice_id: uuid.UUID | None = None


class CancelIn(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class RequeueIn(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


@router.post("")
async def park_sale(
    body: ParkIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _sell,
) -> dict[str, object]:
    """Hold the current cart (books nothing)."""
    enforce_csrf(request)
    row = await svc.park(
        session,
        actor=actor,
        branch_id=body.branch_id,
        cart=body.cart,
        label=body.label,
        customer_id=body.customer_id,
        expected_total=body.expected_total,
        currency_code=body.currency_code,
    )
    return success_envelope(svc.parked_json(row))


@router.get("")
async def list_parked(
    branch_id: uuid.UUID = Query(),
    status: str = Query(default="parked", pattern="^(parked|resumed|cancelled|all)$"),
    limit: int = Query(default=100, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
    _: None = _view,
) -> dict[str, object]:
    rows = await svc.list_parked(session, branch_id=branch_id, status=status, limit=limit)
    return success_envelope(rows, meta={"page": 1, "total": len(rows), "per_page": limit})


@router.get("/{parked_id}")
async def get_parked(
    parked_id: uuid.UUID,
    branch_id: uuid.UUID = Query(),
    session: AsyncSession = Depends(get_session),
    _: None = _view,
) -> dict[str, object]:
    return success_envelope(await svc.get_parked(session, parked_id=parked_id, branch_id=branch_id))


@router.post("/{parked_id}/resume")
async def resume_parked(
    parked_id: uuid.UUID,
    body: ResumeIn,
    request: Request,
    branch_id: uuid.UUID = Query(),
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _sell,
) -> dict[str, object]:
    """Take the cart back to the counter (optionally linking the invoice it became)."""
    enforce_csrf(request)
    return success_envelope(
        await svc.resume(
            session,
            actor=actor,
            parked_id=parked_id,
            branch_id=branch_id,
            invoice_id=body.invoice_id,
        )
    )


@router.post("/{parked_id}/requeue")
async def requeue_parked(
    parked_id: uuid.UUID,
    body: RequeueIn,
    request: Request,
    branch_id: uuid.UUID = Query(),
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _sell,
) -> dict[str, object]:
    """Release a claimed cart back to the queue (the till that took it, or a manager)."""
    enforce_csrf(request)
    return success_envelope(
        await svc.requeue(
            session, actor=actor, parked_id=parked_id, branch_id=branch_id, reason=body.reason
        )
    )


@router.post("/{parked_id}/cancel")
async def cancel_parked(
    parked_id: uuid.UUID,
    body: CancelIn,
    request: Request,
    branch_id: uuid.UUID = Query(),
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _sell,
) -> dict[str, object]:
    enforce_csrf(request)
    return success_envelope(
        await svc.cancel(
            session, actor=actor, parked_id=parked_id, branch_id=branch_id, reason=body.reason
        )
    )
