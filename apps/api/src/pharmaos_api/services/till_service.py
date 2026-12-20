"""The till registry — naming the counter the pharmacy actually sells on.

What this closes: a fresh install had no record of the till it runs on. The
wizard created the owner and the branch, and the counter existed only as
whatever address happened to call the API plus a printer row nobody had set
yet. The first-run screen has to create "this counter, in this branch, called
this" once, from the UI, and the pharmacy's second counter has to be creatable
later the same way.

The address is the identity (``security/client_identity.py``), so the rules here
are the printer rules: an address, not a hostname; never one of the reserved
pseudo-addresses that stand for "some unidentified caller"; one live row per
address.

Idempotent by design. First run resumes after an interruption (the wizard's
decision 5 is a database state, not a script), so creating the same till twice
returns the row that exists instead of failing or duplicating it.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.audit import AuditAction
from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import AuditLog, Branch, Till, TillPrinter, User
from pharmaos_api.services import audit_service, till_printer_service

#: The first till a fresh install creates. "كاشير 1" is what a one-counter
#: pharmacy calls its counter, and it is what the receipt says.
DEFAULT_LABEL = "كاشير 1"
DEFAULT_CODE = "T1"

_LABEL_MAX = 60
_CODE_RE = re.compile(r"^[A-Za-z0-9\-]{1,20}$")


def _clean_label(label: str | None) -> str:
    candidate = (label or "").strip()
    if not candidate:
        return DEFAULT_LABEL
    if len(candidate) > _LABEL_MAX:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED,
            422,
            message=f"Till label must be at most {_LABEL_MAX} characters.",
        )
    return candidate


async def list_all(
    session: AsyncSession, *, branch_id: uuid.UUID | None = None, active_only: bool = False
) -> list[Till]:
    query = select(Till).where(Till.is_deleted.is_(False))
    if branch_id is not None:
        query = query.where(Till.branch_id == branch_id)
    if active_only:
        query = query.where(Till.is_active.is_(True))
    return list((await session.execute(query.order_by(Till.created_at, Till.code))).scalars().all())


async def get(session: AsyncSession, till_id: uuid.UUID) -> Till | None:
    return (
        await session.execute(select(Till).where(Till.id == till_id, Till.is_deleted.is_(False)))
    ).scalar_one_or_none()


async def get_by_address(session: AsyncSession, address: str) -> Till | None:
    key = till_printer_service.normalise_address(address)
    return (
        await session.execute(
            select(Till).where(Till.client_address == key, Till.is_deleted.is_(False))
        )
    ).scalar_one_or_none()


async def first_branch(session: AsyncSession) -> Branch:
    """The branch a first-run counter belongs to (a device has one at first run)."""
    branch = (
        await session.execute(
            select(Branch).where(Branch.is_deleted.is_(False)).order_by(Branch.created_at).limit(1)
        )
    ).scalar_one_or_none()
    if branch is None:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED,
            409,
            message="Create the pharmacy branch before naming a counter.",
        )
    return branch


#: What the branch is called when the owner does not name it. A pharmacy has one
#: branch on the first day; the name is editable later, and asking for it on the
#: counter screen would be a second question where one is enough.
DEFAULT_BRANCH_NAME = "الفرع الرئيسي"


async def first_branch_or_create(
    session: AsyncSession, *, actor: User, name: str | None = None
) -> Branch:
    """The device's branch, created on first run if the install has none.

    First run is the one moment when "create the branch, then create the counter"
    would be two screens for one thought. The counter screen names the branch if
    the owner wants to, and this makes sure the row exists before the till points
    at it. Idempotent: an existing branch is returned untouched.
    """

    try:
        return await first_branch(session)
    except ApiError:
        pass
    branch = Branch(
        name=(name or "").strip() or DEFAULT_BRANCH_NAME,
        country_code="EG",
        currency_code="EGP",
    )
    session.add(branch)
    await session.flush()
    if hasattr(branch, "created_by"):
        branch.created_by = actor.id
    await audit_service.record(
        session,
        AuditAction.BRANCH_CREATED,
        actor=actor,
        entity_type="branch",
        entity_id=branch.id,
        metadata={"name": branch.name, "source": "first_run"},
    )
    return branch


async def _next_code(session: AsyncSession, branch_id: uuid.UUID) -> str:
    """The next free "T<n>" in this branch.

    Derived from the rows that exist rather than a sequence: a deleted till's
    code is free again, and the number has to stay small enough to read out loud
    ("كاشير 2" = T2).
    """
    codes = set(
        (
            await session.execute(
                select(Till.code).where(Till.branch_id == branch_id, Till.is_deleted.is_(False))
            )
        )
        .scalars()
        .all()
    )
    index = 1
    while f"T{index}" in codes:
        index += 1
    return f"T{index}"


async def create(
    session: AsyncSession,
    *,
    actor: User,
    branch_id: uuid.UUID,
    address: str,
    label: str | None = None,
    commit: bool = True,
) -> tuple[Till, bool]:
    """Create (or return) the till for one address. Returns (till, created)."""
    key = till_printer_service.normalise_address(address)
    if till_printer_service.reserved_address(key):
        # "unknown"/loopback-as-hostname is every unidentified caller at once.
        # Naming one of them would give the whole pharmacy one counter identity.
        raise ApiError(
            ErrorCode.VALIDATION_FAILED,
            422,
            message="That address is not a till: the app could not tell which counter called.",
        )

    existing = await get_by_address(session, key)
    if existing is not None:
        return existing, False

    till = Till(
        branch_id=branch_id,
        code=await _next_code(session, branch_id),
        label=_clean_label(label),
        client_address=key,
        is_active=True,
    )
    till.created_by = actor.id
    till.updated_by = actor.id
    session.add(till)
    await session.flush()

    # A printer may already be configured for this address (settings first, or a
    # previous install); link it now so the two rows describe one counter.
    await link_printer(session, till)

    await audit_service.record(
        session,
        AuditAction.TILL_CREATED,
        actor=actor,
        entity_type="till",
        entity_id=till.id,
        metadata={"code": till.code, "label": till.label, "client_address": key},
    )
    if commit:
        await session.commit()
        await session.refresh(till)
    return till, True


async def update(
    session: AsyncSession,
    *,
    actor: User,
    till_id: uuid.UUID,
    label: str | None = None,
    is_active: bool | None = None,
    address: str | None = None,
    commit: bool = True,
) -> Till:
    till = await get(session, till_id)
    if till is None:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 404, message="That till does not exist.")
    changes: dict[str, object] = {}
    if label is not None:
        cleaned = _clean_label(label)
        if cleaned != till.label:
            till.label = cleaned
            changes["label"] = cleaned
    if is_active is not None and is_active != till.is_active:
        till.is_active = is_active
        changes["is_active"] = is_active
    if address is not None:
        key = till_printer_service.normalise_address(address)
        if till_printer_service.reserved_address(key):
            raise ApiError(
                ErrorCode.VALIDATION_FAILED,
                422,
                message="That address is not a till: the app could not tell which counter it is.",
            )
        if key != till.client_address:
            taken = await get_by_address(session, key)
            if taken is not None and taken.id != till.id:
                raise ApiError(
                    ErrorCode.VALIDATION_FAILED,
                    409,
                    message="Another counter already has that address.",
                )
            # The printer belongs to the counter, not to the address: move it in
            # the same transaction, or the counter loses its setting and the old
            # address keeps pointing at a printer nobody is standing at.
            row = await till_printer_service.get_by_till(session, till.id)
            if row is not None:
                stale = await till_printer_service.get(session, key)
                if stale is not None and stale.id != row.id:
                    stale.is_deleted = True
                    stale.updated_by = actor.id
                    await session.flush()
                row.client_address = key
                row.updated_by = actor.id
            till.client_address = key
            changes["client_address"] = key
    if not changes:
        return till
    till.updated_by = actor.id
    await audit_service.record(
        session,
        AuditAction.TILL_UPDATED,
        actor=actor,
        entity_type="till",
        entity_id=till.id,
        metadata={"changes": changes},
    )
    # The router commits: a change that moves the gateway allowlist has to reach
    # the edge first (services/till_gateway_service.py), and both land together.
    await session.flush()
    if commit:
        await session.commit()
        await session.refresh(till)
    return till


async def link_printer(session: AsyncSession, till: Till) -> None:
    """Point the address's printer row at the till it belongs to."""
    row = (
        await session.execute(
            select(TillPrinter).where(
                TillPrinter.client_address == till.client_address,
                TillPrinter.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    if row is not None and row.till_id != till.id:
        row.till_id = till.id
        await session.flush()


async def last_activity(
    session: AsyncSession, addresses: Sequence[str], *, days: int = 30
) -> dict[str, dict[str, str]]:
    """When something was last audited from each till address, and what it was.

    A till has no heartbeat, so this is the honest "last seen" the device has: the
    newest audit row whose client address is the till's. Past the window it says
    nothing, and the screen shows unknown rather than a stale guess.
    """
    wanted = [a for a in addresses if a]
    if not wanted:
        return {}
    since = datetime.now(UTC) - timedelta(days=days)
    host = func.host(AuditLog.ip_address)
    rows = (
        await session.execute(
            select(host.label("address"), AuditLog.action, AuditLog.created_at)
            .where(AuditLog.created_at >= since, host.in_(wanted))
            .distinct(host)
            .order_by(host, AuditLog.created_at.desc())
        )
    ).all()
    return {
        str(row.address): {"at": row.created_at.isoformat(), "action": row.action} for row in rows
    }


async def count(session: AsyncSession, *, branch_id: uuid.UUID | None = None) -> int:
    query = select(func.count()).select_from(Till).where(Till.is_deleted.is_(False))
    if branch_id is not None:
        query = query.where(Till.branch_id == branch_id)
    return int((await session.execute(query)).scalar_one())


async def active_count(session: AsyncSession, *, branch_id: uuid.UUID | None = None) -> int:
    query = (
        select(func.count())
        .select_from(Till)
        .where(Till.is_deleted.is_(False), Till.is_active.is_(True))
    )
    if branch_id is not None:
        query = query.where(Till.branch_id == branch_id)
    return int((await session.execute(query)).scalar_one())
