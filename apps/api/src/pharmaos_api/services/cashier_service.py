"""Cash sessions (P1-M10): open/close, drawer math, and the Z-report.

Rules:
- ONE open session per cashier per branch (service check + partial unique
  index backstop for races — same pattern as invoice numbering).
- Drawer math (P2-M7 update): expected_cash = opening_float + Σ(payments.amount
  WHERE method='cash' AND cash_session_id=session). payments is the SIGNED
  money ledger (+amount for a sale receipt, -amount for a refund — see
  payment_service/return_service), so this single sum is NET of any cash
  refunds issued during the session — a return's cash outflow reduces the
  drawer exactly like a sale's cash inflow increases it. Sale/refund payment
  rows are distinguished by their FK (invoice_id vs return_id), not by the
  sign of amount, so a future zero-amount sale is still counted correctly.
  Tendered/change cancel out (tendered in, change back out — a cash sale nets
  +total), so they stay invoice-sourced (customer receipt math) and do NOT
  enter the expected-cash formula.
- Close FREEZES expected/counted/discrepancy on the row — a shift's Z numbers
  never drift when later data changes. cash_session.closed is audited in the
  SAME transaction; a nonzero discrepancy is additionally recorded via
  record_independent AFTER commit (audit_service: incident events persist
  regardless of the surrounding operation).
- WAVE 2 / B-16: cash paid in/out of the drawer outside a sale lives in
  cash_movements (signed, append-only) and enters expected_cash:
  expected = opening_float + cash payments - cash expenses + Σ(movements).
  Recording a movement and closing the drawer both lock the session row, so a
  movement can never slip in between close's summary and its frozen numbers.
- ONE drawer choke point for money leaving the drawer (B-16 follow-up):
  lock_open_session/lock_session take the cash_sessions row lock and
  require_drawer_covers re-reads the live balance under it. A movement, a cash
  refund and a cash expense ALL go through that pair, so no outflow can commit
  between another outflow's balance read and its own write. Without it a
  pay-out and a cash refund fired together both passed their own check and the
  drawer read -30.00 (the refund booked a payment row and never touched
  cash_sessions, so the movement's in-transaction summary never saw it).
- Day filtering uses the DATABASE's date cast of created_at/opened_at — the
  device runs in the pharmacy's local timezone, matching the local-day
  invoice-numbering convention (INV-YYYYMMDD-…).
"""

import datetime as dt
import uuid
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.audit import AuditAction
from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import Branch, CashMovement, CashSession, User
from pharmaos_api.services import audit_service

_ZERO = Decimal("0.00")


def _q2(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


async def get_open_session(
    session: AsyncSession, *, branch_id: uuid.UUID, cashier_id: uuid.UUID
) -> CashSession | None:
    """The cashier's open drawer in this branch (used by the sale flow — no commit)."""
    return (
        await session.execute(
            select(CashSession).where(
                CashSession.branch_id == branch_id,
                CashSession.cashier_id == cashier_id,
                CashSession.status == "open",
                CashSession.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()


async def lock_open_session(
    session: AsyncSession, *, branch_id: uuid.UUID, cashier_id: uuid.UUID
) -> CashSession | None:
    """The cashier's open drawer in this branch, ROW-LOCKED (SELECT … FOR UPDATE).

    Half of the single serialisation point for cash leaving a drawer; the other
    half is require_drawer_covers, which must be called with the row this
    returns. Every outflow path (movement, cash refund, cash expense) locks the
    same row before it reads the balance, so two outflows can never both decide
    they fit.
    """
    return (
        await session.execute(
            select(CashSession)
            .where(
                CashSession.branch_id == branch_id,
                CashSession.cashier_id == cashier_id,
                CashSession.status == "open",
                CashSession.is_deleted.is_(False),
            )
            .with_for_update()
        )
    ).scalar_one_or_none()


async def lock_session(session: AsyncSession, session_id: uuid.UUID) -> CashSession | None:
    """One cash session by id, ROW-LOCKED — the same lock lock_open_session takes.

    Used by paths that already hold the session id (a refund carries the id on
    its credit note) instead of the cashier, so they serialise against the
    drawer exactly like a movement does.
    """
    return (
        await session.execute(
            select(CashSession)
            .where(CashSession.id == session_id, CashSession.is_deleted.is_(False))
            .with_for_update()
        )
    ).scalar_one_or_none()


async def require_drawer_covers(
    session: AsyncSession, *, drawer: CashSession, amount: Decimal, outflow: str
) -> None:
    """Refuse a cash outflow larger than the LOCKED drawer holds (one rule).

    `drawer` MUST already be row-locked by the caller (lock_open_session /
    lock_session) and still open; the balance is read inside that lock, which is
    what makes the check race-free against every other outflow. `outflow` names
    the caller (movement | refund | expense) so the refusal says which path was
    stopped.
    """
    summary = await session_summary(session, drawer)
    available = Decimal(str(summary["expected_cash"]))
    if _q2(amount) > available:
        raise ApiError(
            ErrorCode.CASH_MOVEMENT_EXCEEDS_DRAWER,
            409,
            details=[{"drawer_cash": str(available), "outflow": outflow}],
        )


async def get_session(session: AsyncSession, session_id: uuid.UUID) -> CashSession:
    row = (
        await session.execute(
            select(CashSession).where(
                CashSession.id == session_id, CashSession.is_deleted.is_(False)
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 404, message="Cash session not found.")
    return row


async def open_session(
    session: AsyncSession, *, actor: User, branch_id: uuid.UUID, opening_float: Decimal
) -> CashSession:
    if opening_float < 0:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Negative opening float.")
    branch = await session.get(Branch, branch_id)
    if branch is None or branch.is_deleted or not branch.is_active:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Unknown branch.")
    if await get_open_session(session, branch_id=branch_id, cashier_id=actor.id) is not None:
        raise ApiError(ErrorCode.SESSION_ALREADY_OPEN, 409)

    row = CashSession(
        branch_id=branch_id,
        cashier_id=actor.id,
        opening_float=_q2(opening_float),
        created_by=actor.id,
    )
    session.add(row)
    try:
        await session.flush()
    except IntegrityError as exc:  # partial-unique backstop (open race)
        await session.rollback()
        raise ApiError(ErrorCode.SESSION_ALREADY_OPEN, 409) from exc
    await audit_service.record(
        session,
        AuditAction.CASH_SESSION_OPENED,
        actor=actor,
        branch_id=branch_id,
        entity_type="cash_session",
        entity_id=row.id,
        metadata={"opening_float": str(_q2(opening_float))},
    )
    await session.commit()
    await session.refresh(row)
    return row


async def session_summary(session: AsyncSession, cash_session: CashSession) -> dict[str, str | int]:
    """Live drawer summary for one session.

    cash_total/card_total are NET money movement for the session — sourced from
    the payments ledger (P2-M7), so a cash refund issued mid-shift correctly
    reduces expected_cash instead of being invisible to the drawer math (the
    pre-P2-M7 invoice-only sum ignored refunds entirely). tendered/change stay
    invoice-sourced (customer receipt math only).
    """
    pay_rows = (await session.execute(text("""
                SELECT method, COALESCE(SUM(amount), 0) AS net,
                       COUNT(*) FILTER (WHERE invoice_id IS NOT NULL) AS sale_n,
                       COUNT(*) FILTER (WHERE return_id IS NOT NULL) AS refund_n,
                       COALESCE(-SUM(amount) FILTER (WHERE return_id IS NOT NULL), 0) AS refunded,
                       COALESCE(SUM(amount) FILTER (WHERE ledger_entry_id IS NOT NULL), 0) AS coll
                FROM payments
                WHERE cash_session_id = :s AND NOT is_deleted
                GROUP BY method
                """).bindparams(s=cash_session.id))).all()
    pay = {r[0]: r for r in pay_rows}
    cash_pay = pay.get("cash")
    card_pay = pay.get("card")
    credit_pay = pay.get("store_credit")

    cash_total = Decimal(cash_pay[1]) if cash_pay else _ZERO

    # C5 — cash expenses paid out of THIS drawer reduce expected cash (a cash
    # expense not accounted for would surface as a phantom overage at close).
    exp_row = (await session.execute(text("""
                SELECT COUNT(*), COALESCE(SUM(amount), 0)
                FROM expenses
                WHERE cash_session_id = :s AND NOT is_deleted AND payment_method = 'cash'
                """).bindparams(s=cash_session.id))).one()
    cash_expense_count = int(exp_row[0])
    cash_expenses = Decimal(exp_row[1])
    mv_row = (await session.execute(text("""
                SELECT COUNT(*) FILTER (WHERE amount > 0),
                       COALESCE(SUM(amount) FILTER (WHERE amount > 0), 0),
                       COUNT(*) FILTER (WHERE amount < 0),
                       COALESCE(-SUM(amount) FILTER (WHERE amount < 0), 0)
                FROM cash_movements
                WHERE cash_session_id = :s AND NOT is_deleted
                """).bindparams(s=cash_session.id))).one()
    movements_in = Decimal(mv_row[1])
    movements_out = Decimal(mv_row[3])
    expected = _q2(
        cash_session.opening_float + cash_total - cash_expenses + movements_in - movements_out
    )

    tc_row = (await session.execute(text("""
                SELECT COALESCE(SUM(tendered_amount), 0), COALESCE(SUM(change_amount), 0)
                FROM invoices
                WHERE cash_session_id = :s AND NOT is_deleted AND status = 'completed'
                  AND tendered_amount IS NOT NULL
                """).bindparams(s=cash_session.id))).one()

    return {
        "cash_count": int(cash_pay[2]) if cash_pay else 0,
        "cash_total": str(_q2(cash_total)),
        "cash_refund_count": int(cash_pay[3]) if cash_pay else 0,
        "cash_refunded": str(_q2(Decimal(cash_pay[4]))) if cash_pay else str(_ZERO),
        "card_count": int(card_pay[2]) if card_pay else 0,
        "card_total": str(_q2(Decimal(card_pay[1]))) if card_pay else str(_ZERO),
        "card_refund_count": int(card_pay[3]) if card_pay else 0,
        "card_refunded": str(_q2(Decimal(card_pay[4]))) if card_pay else str(_ZERO),
        # Debt collected from customers this shift (already inside cash_total /
        # card_total — shown separately so the drawer math is explainable).
        "cash_collections": str(_q2(Decimal(cash_pay[5]))) if cash_pay else str(_ZERO),
        "card_collections": str(_q2(Decimal(card_pay[5]))) if card_pay else str(_ZERO),
        "store_credit_refunded": str(_q2(Decimal(credit_pay[4]))) if credit_pay else str(_ZERO),
        "cash_expense_count": cash_expense_count,
        "cash_expenses": str(_q2(cash_expenses)),
        "cash_in_count": int(mv_row[0]),
        "cash_in_total": str(_q2(movements_in)),
        "cash_out_count": int(mv_row[2]),
        "cash_out_total": str(_q2(movements_out)),
        "tendered_total": str(_q2(Decimal(tc_row[0]))),
        "change_total": str(_q2(Decimal(tc_row[1]))),
        "expected_cash": str(expected),
    }


MOVEMENT_REASONS: dict[str, tuple[str, ...]] = {
    "in": ("float_topup", "owner_deposit", "other_in"),
    "out": ("safe_drop", "change_purchase", "other_out"),
}


async def record_movement(
    session: AsyncSession,
    *,
    actor: User,
    cash_session: CashSession,
    direction: str,
    amount: Decimal,
    reason_code: str,
    note: str | None,
) -> CashMovement:
    """Pay cash into / out of an OPEN drawer (B-16).

    A pay-out can never exceed what the drawer should hold (expected cash): the
    count would otherwise go negative and the shortage would be hidden. The
    session row lock and the in-transaction summary come from the shared drawer
    choke point (lock_session + require_drawer_covers), which a cash refund and a
    cash expense take too, so the check is race-free against every outflow — not
    only against another movement.
    """
    if direction not in MOVEMENT_REASONS or reason_code not in MOVEMENT_REASONS[direction]:
        raise ApiError(ErrorCode.CASH_MOVEMENT_REASON_INVALID, 422)
    value = _q2(amount)
    if value <= 0:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Amount must be positive.")
    clean_note = note.strip() if note and note.strip() else None
    if reason_code.startswith("other") and clean_note is None:
        raise ApiError(ErrorCode.CASH_MOVEMENT_REASON_INVALID, 422)

    locked = await lock_session(session, cash_session.id)
    if locked is None or locked.status != "open":
        raise ApiError(ErrorCode.SESSION_NOT_OPEN, 409)
    cash_session = locked
    if direction == "out":
        await require_drawer_covers(session, drawer=locked, amount=value, outflow="movement")
    row = CashMovement(
        branch_id=cash_session.branch_id,
        cash_session_id=cash_session.id,
        direction=direction,
        amount=value if direction == "in" else -value,
        reason_code=reason_code,
        note=clean_note,
        created_by=actor.id,
        updated_by=actor.id,
    )
    session.add(row)
    await session.flush()
    await audit_service.record(
        session,
        AuditAction.CASH_MOVEMENT_RECORDED,
        actor=actor,
        branch_id=cash_session.branch_id,
        entity_type="cash_session",
        entity_id=cash_session.id,
        metadata={
            "movement_id": str(row.id),
            "direction": direction,
            "amount": str(value),
            "reason_code": reason_code,
            "note": clean_note,
        },
    )
    await session.commit()
    await session.refresh(row)
    return row


async def list_movements(session: AsyncSession, cash_session: CashSession) -> list[CashMovement]:
    return list(
        (
            await session.execute(
                select(CashMovement)
                .where(CashMovement.cash_session_id == cash_session.id)
                .where(CashMovement.is_deleted.is_(False))
                .order_by(CashMovement.created_at, CashMovement.id)
            )
        ).scalars()
    )


async def close_session(
    session: AsyncSession,
    *,
    actor: User,
    cash_session: CashSession,
    counted_cash: Decimal,
    notes: str | None = None,
) -> CashSession:
    """Close the drawer: freeze expected/counted/discrepancy + audit.

    cashier.close_session belongs to super_admin/branch_manager (the matrix) —
    the router enforces it; the service accepts any actor so the CLI/tests can
    exercise the flow directly.
    """
    # Serialise with record_movement: a movement committed after the summary
    # below would otherwise be missing from the frozen expected cash.
    await session.refresh(cash_session, with_for_update=True)
    if cash_session.status != "open":
        raise ApiError(ErrorCode.SESSION_NOT_OPEN, 409)
    if counted_cash < 0:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Negative counted cash.")

    summary = await session_summary(session, cash_session)
    expected = Decimal(str(summary["expected_cash"]))
    counted = _q2(counted_cash)
    discrepancy = _q2(counted - expected)

    cash_session.status = "closed"
    cash_session.closed_at = dt.datetime.now(dt.UTC)
    cash_session.closed_by = actor.id
    cash_session.expected_cash = expected
    cash_session.counted_cash = counted
    cash_session.discrepancy = discrepancy
    cash_session.closing_notes = notes.strip() if notes and notes.strip() else None
    cash_session.updated_by = actor.id

    metadata = {
        "expected_cash": str(expected),
        "counted_cash": str(counted),
        "discrepancy": str(discrepancy),
        "cash_total": str(summary["cash_total"]),
        "card_total": str(summary["card_total"]),
        "cash_in_total": str(summary["cash_in_total"]),
        "cash_out_total": str(summary["cash_out_total"]),
    }
    await audit_service.record(
        session,
        AuditAction.CASH_SESSION_CLOSED,
        actor=actor,
        branch_id=cash_session.branch_id,
        entity_type="cash_session",
        entity_id=cash_session.id,
        metadata=metadata,
    )
    await session.commit()
    await session.refresh(cash_session)

    if discrepancy != 0:
        # Incident event — its own transaction, after the close is durable
        # (audit_service doc: discrepancy must be recorded regardless).
        await audit_service.record_independent(
            AuditAction.CASH_SESSION_DISCREPANCY,
            actor=actor,
            branch_id=cash_session.branch_id,
            entity_type="cash_session",
            entity_id=cash_session.id,
            metadata=metadata,
        )
    return cash_session


async def list_sessions(
    session: AsyncSession,
    *,
    branch_id: uuid.UUID,
    day: dt.date | None = None,
    status: str | None = None,
) -> list[dict[str, object]]:
    """Sessions for the manager view (cashier name joined), newest first."""
    where = ["cs.branch_id = :b", "NOT cs.is_deleted"]
    params: dict[str, object] = {"b": branch_id}
    if day is not None:
        where.append("CAST(cs.opened_at AS date) = :d")
        params["d"] = day
    if status is not None:
        where.append("cs.status = :st")
        params["st"] = status
    rows = (
        await session.execute(text(f"""
                SELECT cs.id, cs.status, cs.opening_float, cs.opened_at, cs.closed_at,
                       cs.expected_cash, cs.counted_cash, cs.discrepancy, cs.closing_notes,
                       u.username, u.full_name
                FROM cash_sessions cs JOIN users u ON u.id = cs.cashier_id
                WHERE {" AND ".join(where)}
                ORDER BY cs.opened_at DESC
                LIMIT 100
                """).bindparams(**params))  # noqa: S608 (fragments are constant; values are bound)
    ).all()
    return [
        {
            "id": str(r[0]),
            "status": r[1],
            "opening_float": str(r[2]),
            "opened_at": r[3].isoformat(),
            "closed_at": r[4].isoformat() if r[4] else None,
            "expected_cash": str(r[5]) if r[5] is not None else None,
            "counted_cash": str(r[6]) if r[6] is not None else None,
            "discrepancy": str(r[7]) if r[7] is not None else None,
            "closing_notes": r[8],
            "cashier_username": r[9],
            "cashier_full_name": r[10],
        }
        for r in rows
    ]


async def day_report(
    session: AsyncSession, *, branch_id: uuid.UUID, day: dt.date
) -> dict[str, object]:
    """End-of-day Z-report: the branch's local-day GROSS sales by payment
    method, split between in-session sales and sales made outside any drawer
    session (e.g. a pharmacist selling without cashier.open_session) — this
    part is unchanged (still invoice-sourced; existing fields keep their exact
    meaning). P2-M7 adds a refunds breakdown (from the returns ledger, by
    refund_method) and net_total_sales = total_sales - total_refunds, so the
    day view stays consistent with the now refund-aware per-session math
    without changing what the pre-existing fields mean."""
    # Single-method invoices are bucketed from the invoice (unchanged); a split
    # ("mixed") invoice is bucketed from its payment lines so each drawer/card
    # total stays exact. For mixed, `n` counts payment lines, not invoices.
    rows = (await session.execute(text("""
                SELECT payment_method AS method,
                       (cash_session_id IS NOT NULL) AS in_session,
                       COUNT(*) AS n, COALESCE(SUM(total), 0) AS amount
                FROM invoices
                WHERE branch_id = :b AND NOT is_deleted AND status = 'completed'
                  AND payment_method <> 'mixed'
                  AND CAST(created_at AS date) = :d
                GROUP BY payment_method, (cash_session_id IS NOT NULL)
                UNION ALL
                SELECT p.method, (p.cash_session_id IS NOT NULL) AS in_session,
                       COUNT(*) AS n, COALESCE(SUM(p.amount), 0) AS amount
                FROM payments p
                JOIN invoices i ON i.id = p.invoice_id
                WHERE i.branch_id = :b AND NOT i.is_deleted AND i.status = 'completed'
                  AND i.payment_method = 'mixed' AND NOT p.is_deleted AND p.amount > 0
                  AND CAST(i.created_at AS date) = :d
                GROUP BY p.method, (p.cash_session_id IS NOT NULL)
                """).bindparams(b=branch_id, d=day))).all()

    def _bucket(method: str, in_session: bool) -> tuple[int, Decimal]:
        count = 0
        amount = _ZERO
        for r in rows:
            if r[0] == method and bool(r[1]) == in_session:
                count += int(r[2])
                amount += Decimal(r[3])
        return count, _q2(amount)

    cash_in_n, cash_in = _bucket("cash", True)
    card_in_n, card_in = _bucket("card", True)
    cash_out_n, cash_out = _bucket("cash", False)
    card_out_n, card_out = _bucket("card", False)
    # WAVE 2 / D-03: the part of sales left on a customer's account (آجل). It is
    # gross sales but NOT money in the drawer/card terminal, so it has its own line.
    credit_in_n, credit_in = _bucket("credit", True)
    credit_out_n, credit_out = _bucket("credit", False)
    credit_n = credit_in_n + credit_out_n
    credit_sales = _q2(credit_in + credit_out)
    # WAVE 2 / D-04: sales paid with the customer's store credit — gross sales,
    # but no drawer/terminal money (the refund that issued it already left sales).
    sc_in_n, sc_in = _bucket("store_credit", True)
    sc_out_n, sc_out = _bucket("store_credit", False)
    store_credit_sales_n = sc_in_n + sc_out_n
    store_credit_sales = _q2(sc_in + sc_out)
    # WAVE 2 / B19: the trade-in value of an exchange, tendered on the replacement
    # invoice. It is gross sales (the customer bought the replacement at its full
    # price) and it moves no cash — the matching refund line on the credit note
    # carries the other half, so the day nets to the difference the customer paid.
    ex_in_n, ex_in = _bucket("exchange", True)
    ex_out_n, ex_out = _bucket("exchange", False)
    exchange_sales_n = ex_in_n + ex_out_n
    exchange_sales = _q2(ex_in + ex_out)
    total_sales = _q2(
        cash_in + card_in + cash_out + card_out + credit_sales + store_credit_sales + exchange_sales
    )

    # Debt collected today (money IN from debtors) and debt cancelled by returns.
    collection_rows = (await session.execute(text("""
                SELECT method, COUNT(*) AS n, COALESCE(-SUM(amount), 0) AS amount
                FROM customer_ledger_entries
                WHERE branch_id = :b AND NOT is_deleted AND entry_type = 'collection'
                  AND CAST(created_at AS date) = :d
                GROUP BY method
                """).bindparams(b=branch_id, d=day))).all()

    def _collection_bucket(method: str) -> tuple[int, Decimal]:
        for r in collection_rows:
            if r[0] == method:
                return int(r[1]), _q2(Decimal(r[2]))
        return 0, _ZERO

    coll_cash_n, coll_cash = _collection_bucket("cash")
    coll_card_n, coll_card = _collection_bucket("card")

    # A return of a credit sale may be paid partly by cancelling debt (a negative
    # `credit` payment line); only the remainder leaves the drawer/card terminal.
    refund_rows = (await session.execute(text("""
                SELECT r.refund_method,
                       COUNT(*) FILTER (WHERE r.total - COALESCE(rel.amt, 0) > 0) AS n,
                       COALESCE(SUM(r.total - COALESCE(rel.amt, 0)), 0) AS amount
                FROM returns r
                LEFT JOIN (
                    SELECT return_id, -SUM(amount) AS amt
                    FROM payments
                    WHERE method IN ('credit', 'exchange') AND return_id IS NOT NULL
                      AND NOT is_deleted
                    GROUP BY return_id
                ) rel ON rel.return_id = r.id
                WHERE r.branch_id = :b AND NOT r.is_deleted AND CAST(r.created_at AS date) = :d
                GROUP BY r.refund_method
                """).bindparams(b=branch_id, d=day))).all()
    relief_row = (await session.execute(text("""
                SELECT COUNT(*), COALESCE(-SUM(p.amount), 0)
                FROM payments p
                JOIN returns r ON r.id = p.return_id
                WHERE r.branch_id = :b AND NOT r.is_deleted AND NOT p.is_deleted
                  AND p.method = 'credit' AND CAST(r.created_at AS date) = :d
                """).bindparams(b=branch_id, d=day))).one()
    relief_n, relief_total = int(relief_row[0]), _q2(Decimal(relief_row[1]))

    def _refund_bucket(method: str) -> tuple[int, Decimal]:
        for r in refund_rows:
            if r[0] == method:
                return int(r[1]), _q2(Decimal(r[2]))
        return 0, _ZERO

    cash_refund_n, cash_refund = _refund_bucket("cash")
    card_refund_n, card_refund = _refund_bucket("card")
    credit_refund_n, credit_refund = _refund_bucket("store_credit")

    # WAVE 2 / B19 — the part of a credit note applied to a replacement sale. It
    # is not money out of the drawer, but it IS a refund: the customer gave goods
    # back and the day's net sales only balance when both halves are counted.
    exchange_refund_row = (await session.execute(text("""
                SELECT COUNT(*), COALESCE(-SUM(p.amount), 0)
                FROM payments p
                JOIN returns r ON r.id = p.return_id
                WHERE r.branch_id = :b AND NOT r.is_deleted AND NOT p.is_deleted
                  AND p.method = 'exchange' AND CAST(r.created_at AS date) = :d
                """).bindparams(b=branch_id, d=day))).one()
    exchange_refund_n, exchange_refund = int(exchange_refund_row[0]), _q2(
        Decimal(exchange_refund_row[1])
    )
    total_refunds = _q2(cash_refund + card_refund + credit_refund + relief_total + exchange_refund)

    # C5 — the day's expenses (by payment method, on their own expense_date).
    expense_rows = (await session.execute(text("""
                SELECT payment_method, COUNT(*) AS n, COALESCE(SUM(amount), 0) AS amount
                FROM expenses
                WHERE branch_id = :b AND NOT is_deleted AND expense_date = :d
                GROUP BY payment_method
                """).bindparams(b=branch_id, d=day))).all()

    def _expense_bucket(method: str) -> tuple[int, Decimal]:
        for r in expense_rows:
            if r[0] == method:
                return int(r[1]), _q2(Decimal(r[2]))
        return 0, _ZERO

    mv = (await session.execute(text("""
                SELECT COUNT(*) FILTER (WHERE amount > 0),
                       COALESCE(SUM(amount) FILTER (WHERE amount > 0), 0),
                       COUNT(*) FILTER (WHERE amount < 0),
                       COALESCE(-SUM(amount) FILTER (WHERE amount < 0), 0)
                FROM cash_movements
                WHERE branch_id = :b AND NOT is_deleted AND CAST(created_at AS date) = :d
                """).bindparams(b=branch_id, d=day))).one()

    cash_exp_n, cash_exp = _expense_bucket("cash")
    card_exp_n, card_exp = _expense_bucket("card")
    bank_exp_n, bank_exp = _expense_bucket("bank_transfer")
    total_expenses = _q2(cash_exp + card_exp + bank_exp)

    return {
        "date": day.isoformat(),
        "sessions": await list_sessions(session, branch_id=branch_id, day=day),
        "refunds_cash": {"count": cash_refund_n, "total": str(cash_refund)},
        "refunds_card": {"count": card_refund_n, "total": str(card_refund)},
        "refunds_store_credit": {"count": credit_refund_n, "total": str(credit_refund)},
        "refunds_debt_relief": {"count": relief_n, "total": str(relief_total)},
        "refunds_exchange": {"count": exchange_refund_n, "total": str(exchange_refund)},
        "total_refunds": str(total_refunds),
        "credit_sales": {"count": credit_n, "total": str(credit_sales)},
        "store_credit_sales": {"count": store_credit_sales_n, "total": str(store_credit_sales)},
        "exchange_sales": {"count": exchange_sales_n, "total": str(exchange_sales)},
        "collections_cash": {"count": coll_cash_n, "total": str(coll_cash)},
        "collections_card": {"count": coll_card_n, "total": str(coll_card)},
        "net_total_sales": str(_q2(total_sales - total_refunds)),
        "expenses_cash": {"count": cash_exp_n, "total": str(cash_exp)},
        "expenses_card": {"count": card_exp_n, "total": str(card_exp)},
        "expenses_bank_transfer": {"count": bank_exp_n, "total": str(bank_exp)},
        "total_expenses": str(total_expenses),
        "drawer_cash_in": {"count": int(mv[0]), "total": str(_q2(Decimal(mv[1])))},
        "drawer_cash_out": {"count": int(mv[2]), "total": str(_q2(Decimal(mv[3])))},
        "cash_in_session": {"count": cash_in_n, "total": str(cash_in)},
        "card_in_session": {"count": card_in_n, "total": str(card_in)},
        "cash_outside_sessions": {"count": cash_out_n, "total": str(cash_out)},
        "card_outside_sessions": {"count": card_out_n, "total": str(card_out)},
        "invoice_count": cash_in_n
        + card_in_n
        + cash_out_n
        + card_out_n
        + credit_n
        + store_credit_sales_n
        + exchange_sales_n,
        "total_sales": str(total_sales),
    }
