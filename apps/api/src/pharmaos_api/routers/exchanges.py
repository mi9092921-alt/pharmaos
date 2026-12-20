"""Exchange endpoints (WAVE 2 / B19) — "الاستبدال".

One call does the whole movement: the returned lines go back (credit note), the
replacement is sold (invoice), the trade-in is applied, and only the difference is
settled. Permissions: an exchange IS a return and a sale, so it needs BOTH
`sales.return` and `sales.create`; the service owns the money rules.
"""

import uuid
from decimal import Decimal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.db import get_session
from pharmaos_api.deps import get_current_user, require_permission
from pharmaos_api.errors import ApiError, ErrorCode, success_envelope
from pharmaos_api.models import User
from pharmaos_api.security.csrf import enforce_csrf
from pharmaos_api.services import exchange_service, return_service, sales_service

router = APIRouter(prefix="/api/v1", tags=["exchanges"])

_exchange = Depends(require_permission("sales.return"))
_sell = Depends(require_permission("sales.create"))


class ExchangeReturnLineIn(BaseModel):
    invoice_item_id: uuid.UUID
    quantity: Decimal = Field(gt=0, le=Decimal("100000"), decimal_places=3)


class ExchangeSaleLineIn(BaseModel):
    quantity: Decimal = Field(gt=0, le=Decimal("100000"), decimal_places=3)
    barcode: str | None = Field(default=None, max_length=120)
    medication_id: uuid.UUID | None = None
    packaging_id: uuid.UUID | None = None
    prescription_item_id: uuid.UUID | None = None


class ExchangePaymentIn(BaseModel):
    # The trade-in line is NOT accepted from a client: it comes from the credit
    # note this call creates (see sales_service.EXCHANGE_PAYMENT_METHOD).
    method: str = Field(pattern="^(cash|card|store_credit|credit)$")
    amount: Decimal | None = Field(default=None, ge=0, le=Decimal("100000000"))


class ExchangeIn(BaseModel):
    branch_id: uuid.UUID
    original_invoice_id: uuid.UUID
    return_lines: list[ExchangeReturnLineIn] = Field(min_length=1, max_length=200)
    new_lines: list[ExchangeSaleLineIn] = Field(min_length=1, max_length=200)
    payments: list[ExchangePaymentIn] = Field(default_factory=list, max_length=4)
    refund_method: str = Field(default="cash", pattern="^(cash|card|store_credit)$")
    reason: str | None = Field(default=None, max_length=500)
    ddi_ack_token: str | None = Field(default=None, max_length=200)


@router.post("/exchanges")
async def create_exchange(
    body: ExchangeIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _exchange,
    __: None = _sell,
) -> dict[str, object]:
    """Return + replacement in one movement (all-or-nothing)."""
    enforce_csrf(request)
    try:
        result = await exchange_service.create_exchange(
            session,
            actor=actor,
            branch_id=body.branch_id,
            original_invoice_id=body.original_invoice_id,
            return_lines=[
                return_service.ReturnLine(
                    invoice_item_id=line.invoice_item_id, quantity=line.quantity
                )
                for line in body.return_lines
            ],
            new_lines=[
                sales_service.SaleLine(
                    quantity=line.quantity,
                    barcode=line.barcode,
                    medication_id=line.medication_id,
                    packaging_id=line.packaging_id,
                    prescription_item_id=line.prescription_item_id,
                )
                for line in body.new_lines
            ],
            payments=[
                sales_service.PaymentLine(method=line.method, amount=line.amount)
                for line in body.payments
            ],
            refund_method=body.refund_method,
            reason=body.reason,
            ddi_ack_token=body.ddi_ack_token,
        )
    except DBAPIError as exc:
        # Same rule as the sale endpoint: a database that dies mid-exchange
        # discards the open transaction, so nothing partial is recorded and the
        # cashier gets a retryable error instead of a 200 for a movement that
        # never happened.
        raise ApiError(ErrorCode.DB_UNAVAILABLE, 503) from exc
    return success_envelope(result)
