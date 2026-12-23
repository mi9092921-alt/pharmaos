"""Manual sale discounts and manager approval (WAVE 2 / D-05).

Authority model (server-side, the UI only mirrors it):
  * `sales.override_price` holders (super_admin, branch_manager) may discount up
    to 100% on their own authority — every such sale is audited.
  * `sales.discount` holders (pharmacist) may discount up to the branch ceiling
    `settings.max_discount_percent`. A ceiling of 0 means "no self-service
    discount" here (safer than the high_discount alert's "0 = inert" reading).
  * everyone else, or anything above one's authority, needs a manager's approval:
    the manager types their credentials into POST /pos/discount-approval (normal
    lockout applies) and gets a single-use 10-minute token bound to branch +
    requesting user + the exact percent. Only the token's SHA-256 is stored.
"""

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.audit import AuditAction
from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import DiscountApproval, User
from pharmaos_api.services import audit_service, auth_service

APPROVAL_TTL_MINUTES = 10
_CENT = Decimal("0.01")
_HUNDRED = Decimal(100)
APPROVER_PERMISSION = "sales.override_price"


def normalize_percent(value: Decimal) -> Decimal:
    pct = value.quantize(_CENT, rounding=ROUND_HALF_UP)
    if pct <= 0 or pct > _HUNDRED:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Discount must be in (0, 100].")
    return pct


def amount_for(gross: Decimal, percent: Decimal) -> Decimal:
    return (gross * percent / _HUNDRED).quantize(_CENT, rounding=ROUND_HALF_UP)


async def branch_ceiling(session: AsyncSession, branch_id: uuid.UUID) -> Decimal:
    row = (
        await session.execute(
            text(
                "SELECT max_discount_percent FROM settings WHERE branch_id = :b AND NOT is_deleted"
            ).bindparams(b=branch_id)
        )
    ).first()
    return Decimal(row[0]) if row is not None and row[0] is not None else Decimal(0)


async def has_own_authority(
    session: AsyncSession, user: User, branch_id: uuid.UUID, percent: Decimal
) -> bool:
    from pharmaos_api.deps import user_has_permission  # lazy: deps imports services

    if await user_has_permission(session, user, APPROVER_PERMISSION):
        return True
    if await user_has_permission(session, user, "sales.discount"):
        ceiling = await branch_ceiling(session, branch_id)
        return ceiling > 0 and percent <= ceiling
    return False


async def issue_approval(
    session: AsyncSession,
    *,
    requester: User,
    branch_id: uuid.UUID,
    percent: Decimal,
    approver_username: str,
    approver_password: str,
) -> dict[str, Any]:
    """Verify the manager's credentials and mint the single-use token (commits)."""
    from pharmaos_api.deps import user_has_permission  # lazy: deps imports services

    pct = normalize_percent(percent)
    # Raises 401/423 with the standard lockout policy on bad credentials.
    approver = await auth_service.authenticate(session, approver_username, approver_password)
    auth_service.assert_password_current(approver)
    if not await user_has_permission(session, approver, APPROVER_PERMISSION):
        raise ApiError(ErrorCode.DISCOUNT_APPROVER_NOT_AUTHORIZED, 403)

    raw = secrets.token_hex(32)
    expires = datetime.now(UTC) + timedelta(minutes=APPROVAL_TTL_MINUTES)
    row = DiscountApproval(
        branch_id=branch_id,
        token_hash=hashlib.sha256(raw.encode("utf-8")).hexdigest(),
        requested_by=requester.id,
        approved_by=approver.id,
        discount_percent=pct,
        expires_at=expires,
        created_by=requester.id,
    )
    session.add(row)
    await session.flush()
    await audit_service.record(
        session,
        AuditAction.DISCOUNT_APPROVAL_ISSUED,
        actor=requester,
        branch_id=branch_id,
        entity_type="discount_approval",
        entity_id=row.id,
        metadata={"approved_by": str(approver.id), "percent": str(pct)},
    )
    await session.commit()
    return {
        "token": raw,
        "discount_percent": str(pct),
        "approved_by_name": approver.full_name or approver.username,
        "expires_at": expires.isoformat(),
    }


async def lock_valid_approval(
    session: AsyncSession,
    *,
    raw_token: str | None,
    requester: User,
    branch_id: uuid.UUID,
    percent: Decimal,
) -> DiscountApproval:
    """Find the open approval for this exact request and row-lock it (NO commit).
    Any mismatch is one opaque error — never say which part was wrong."""
    if not raw_token:
        raise ApiError(ErrorCode.DISCOUNT_APPROVAL_REQUIRED, 409)
    row = (
        await session.execute(
            select(DiscountApproval)
            .where(
                DiscountApproval.token_hash
                == hashlib.sha256(raw_token.encode("utf-8")).hexdigest(),
                DiscountApproval.consumed_at.is_(None),
                DiscountApproval.expires_at > datetime.now(UTC),
                DiscountApproval.is_deleted.is_(False),
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if (
        row is None
        or row.branch_id != branch_id
        or row.requested_by != requester.id
        or row.discount_percent != percent
    ):
        raise ApiError(ErrorCode.DISCOUNT_APPROVAL_INVALID, 409)
    return row


def mark_consumed(approval: DiscountApproval, invoice_id: uuid.UUID) -> None:
    approval.consumed_invoice_id = invoice_id
    approval.consumed_at = datetime.now(UTC)
