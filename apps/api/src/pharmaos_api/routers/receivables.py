"""Receivables endpoints (WAVE 2 / D-03): debtors, customer account statement,
collections and the per-customer credit limit.

Permissions (packages/shared/permissions.ts):
  view      = receivables.view      (super_admin, branch_manager, pharmacist, cashier)
  collect   = receivables.collect   (super_admin, branch_manager, cashier)
  set limit = receivables.set_limit (super_admin, branch_manager)
Branch isolation: `customer_id` path/body and `branch_id` are registered with the
central branch_scope_guard; mutations also enforce CSRF.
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
from pharmaos_api.services import receivables_service as svc
from pharmaos_api.services import store_credit_service

router = APIRouter(prefix="/api/v1", tags=["receivables"])

_view = Depends(require_permission("receivables.view"))
_collect = Depends(require_permission("receivables.collect"))
_set_limit = Depends(require_permission("receivables.set_limit"))


class CollectionIn(BaseModel):
    branch_id: uuid.UUID
    amount: Decimal = Field(gt=0, le=Decimal("10000000"))
    method: str = Field(pattern="^(cash|card)$")
    note: str | None = Field(default=None, max_length=200)


class CreditLimitIn(BaseModel):
    # null = credit not allowed for this customer.
    credit_limit: Decimal | None = Field(default=None, ge=0, le=Decimal("10000000"))


@router.get("/receivables/debtors")
async def list_debtors(
    branch_id: uuid.UUID = Query(),
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=svc.MAX_PAGE_SIZE),
    session: AsyncSession = Depends(get_session),
    _: None = _view,
) -> dict[str, object]:
    return success_envelope(await svc.debtors(session, branch_id=branch_id, skip=skip, limit=limit))


@router.get("/customers/{customer_id}/ledger")
async def customer_ledger(
    customer_id: uuid.UUID,
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=svc.MAX_PAGE_SIZE),
    session: AsyncSession = Depends(get_session),
    _: None = _view,
) -> dict[str, object]:
    return success_envelope(
        await svc.statement(session, customer_id=customer_id, skip=skip, limit=limit)
    )


@router.get("/customers/{customer_id}/store-credit")
async def customer_store_credit(
    customer_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=svc.MAX_PAGE_SIZE),
    session: AsyncSession = Depends(get_session),
    _: None = _view,
) -> dict[str, object]:
    """Store-credit balance + entries (issued by returns, spent at the POS)."""
    return success_envelope(
        await store_credit_service.statement(session, customer_id=customer_id, limit=limit)
    )


@router.post("/customers/{customer_id}/collections")
async def collect_payment(
    customer_id: uuid.UUID,
    payload: CollectionIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
    _: None = _collect,
) -> dict[str, object]:
    enforce_csrf(request)
    result = await svc.collect(
        session,
        actor=user,
        customer_id=customer_id,
        branch_id=payload.branch_id,
        amount=payload.amount,
        method=payload.method,
        note=payload.note,
    )
    return success_envelope(result)


@router.put("/customers/{customer_id}/credit-limit")
async def update_credit_limit(
    customer_id: uuid.UUID,
    payload: CreditLimitIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
    _: None = _set_limit,
) -> dict[str, object]:
    enforce_csrf(request)
    return success_envelope(
        await svc.set_credit_limit(
            session, actor=user, customer_id=customer_id, limit=payload.credit_limit
        )
    )
