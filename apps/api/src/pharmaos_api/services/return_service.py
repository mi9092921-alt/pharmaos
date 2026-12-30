"""Returns / credit notes (P2-M7; stock disposition per plan D3 / review C6).

CLAUDE.md rule 14: a completed invoice is NEVER modified. A return is a separate
credit note that references the original invoice, lands the returned units in a
DISTINCT batch (quarantined by default for pharmacist review, or active if the
branch opts in via settings.returned_stock_to_active), credits the customer at
the ORIGINAL price and VAT rate, reverses the loyalty points earned on the sale
and restores redeemed points proportionally (both clamped), and records a
NEGATIVE payment (refund) in the money ledger.
Everything happens in ONE transaction.
"""

import uuid
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.audit import AuditAction
from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import (
    Invoice,
    InvoiceItem,
    Medication,
    MedicationBatch,
    MedicationPackaging,
    Return,
    ReturnItem,
    Settings,
    StockMovement,
    User,
)
from pharmaos_api.services import (
    audit_service,
    cashier_service,
    customer_service,
    inventory_service,
    payment_service,
    receivables_service,
    store_credit_service,
    tax_service,
)
from pharmaos_api.services.compliance import ereceipt_service
from pharmaos_api.timeutil import pharmacy_today

_CENTS = Decimal("0.01")
_QTY = Decimal("0.001")
_REFUND_METHODS = {"cash", "card", "store_credit"}
MAX_PAGE_SIZE = 100


@dataclass(frozen=True)
class ReturnLine:
    invoice_item_id: uuid.UUID
    quantity: Decimal  # at the sold packaging level (<= sold - already returned)


@dataclass
class _Computed:
    """A validated return line with its credit amounts (pre-stock)."""

    item: InvoiceItem
    qty: Decimal
    qty_smallest: Decimal
    line_total: Decimal
    tax: Decimal
    tax_rate: Decimal


def _merge_lines(lines: list[ReturnLine]) -> list[ReturnLine]:
    """Validate quantities and collapse repeated sale lines into one (first-seen order).

    Two guarantees the per-line checks below cannot give on their own:
    * the sold-quantity cap is applied to the SUM requested for a sale line — a request
      naming the same line twice (2 + 2 of a 3-unit line) must not slip past a check
      that compares each entry to the already-RETURNED quantity only; and
    * return_items.quantity is NUMERIC(10,3): a quantity with more than 3 decimals would
      be stored rounded (0.0004 -> 0.000) while the credit is computed from the raw
      value, so the 'already returned' counter would never move. Refuse it outright.
    """
    merged: dict[uuid.UUID, Decimal] = {}
    for line in lines:
        if line.quantity <= 0:
            raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Quantity must be positive.")
        if line.quantity != line.quantity.quantize(_QTY, rounding=ROUND_HALF_UP):
            raise ApiError(
                ErrorCode.VALIDATION_FAILED,
                422,
                message="Quantity supports at most 3 decimal places.",
            )
        merged[line.invoice_item_id] = merged.get(line.invoice_item_id, Decimal(0)) + line.quantity
    return [ReturnLine(invoice_item_id=i, quantity=q) for i, q in merged.items()]


async def _paid_ratio(session: AsyncSession, invoice: Invoice) -> Decimal:
    """Fraction of the recorded line prices the customer actually paid.

    The line rows carry ``subtotal + tax_amount`` (that is how the sale writes
    them: every line's total is net of the concession the invoice took off the
    VAT-reducing base), and the customer paid ``total``. The ratio is therefore
    ``total / (subtotal + tax_amount)`` in EVERY era and under both readings of
    the loyalty switch, with nothing inferred from a comparison that can be true
    for the wrong reason:

    * before the discount rework, the lines kept the pre-discount prices and the
      invoice kept the pre-discount subtotal, so the same fraction applies;
    * a manual discount and a loyalty redemption on the SAME invoice (the case
      the old ``subtotal + tax == total`` probe got wrong once the switch was
      off) needs no special case: the lines are what they are.

    A 100%-discounted invoice (total 0) refunds 0, which the old "ratio is 1"
    reading would have refunded in full.
    """
    # The LINE rows are the truth, not the header: migration 000300 lists (and
    # deliberately does not repair) invoices whose stored subtotal disagrees with
    # their items, and on such a row the header formula refunds short. The items
    # are what the customer was charged, so the ratio is measured against them.
    lines_total = (
        await session.execute(
            select(func.coalesce(func.sum(InvoiceItem.line_total), 0)).where(
                InvoiceItem.invoice_id == invoice.id, InvoiceItem.is_deleted.is_(False)
            )
        )
    ).scalar_one()
    if lines_total <= 0:
        lines_total = invoice.subtotal + invoice.tax_amount
    if lines_total <= 0:
        return Decimal(1)
    ratio = invoice.total / lines_total
    # Defensive: a return never refunds more than was paid.
    return ratio if ratio < 1 else Decimal(1)


async def _next_return_number(session: AsyncSession, branch_id: uuid.UUID) -> str:
    today = pharmacy_today().strftime("%Y%m%d")
    prefix = f"RET-{today}-"
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
        {"lock_key": f"retnum:{branch_id}:{today}"},
    )
    count = (
        await session.execute(
            select(func.count(Return.id)).where(
                Return.branch_id == branch_id, Return.return_number.like(prefix + "%")
            )
        )
    ).scalar_one()
    return f"{prefix}{count + 1:04d}"


async def _returned_stock_to_active(session: AsyncSession, branch_id: uuid.UUID) -> bool:
    """Branch policy (plan D3): returned stock is quarantined by default; a branch
    may opt in to sending it straight back to sellable. Missing settings row ⇒
    the safe default (quarantine)."""
    value = (
        await session.execute(
            select(Settings.returned_stock_to_active).where(
                Settings.branch_id == branch_id, Settings.is_deleted.is_(False)
            )
        )
    ).scalar_one_or_none()
    return bool(value)


async def _returned_qty(session: AsyncSession, invoice_item_id: uuid.UUID) -> Decimal:
    """Display-unit quantity already returned against an invoice line."""
    total = (
        await session.execute(
            select(func.coalesce(func.sum(ReturnItem.quantity), 0)).where(
                ReturnItem.invoice_item_id == invoice_item_id, ReturnItem.is_deleted.is_(False)
            )
        )
    ).scalar_one()
    return Decimal(total)


def _allocate_cents(total: Decimal, weights: list[Decimal]) -> list[Decimal]:
    """Split `total` (already an exact number of cents) across `weights` by largest
    remainder, so the parts sum to `total` exactly and no part drifts a piaster."""
    if not weights:
        return []
    cents = int((total * 100).to_integral_value())
    weight_sum = sum(weights, Decimal("0"))
    if cents <= 0 or weight_sum <= 0:
        return [Decimal("0.00") for _ in weights]
    raw = [Decimal(cents) * weight / weight_sum for weight in weights]
    floors = [int(value) for value in raw]
    leftover = cents - sum(floors)
    order = sorted(range(len(raw)), key=lambda i: raw[i] - floors[i], reverse=True)
    for index in order[:leftover]:
        floors[index] += 1
    return [Decimal(value) / Decimal(100) for value in floors]


async def _prior_gross_returned(session: AsyncSession, invoice: Invoice) -> Decimal:
    """Gross value (before any invoice-level discount) of everything already returned
    against this invoice, derived from the sold slices themselves so it stays exact
    even for returns recorded before the cumulative-rounding fix."""
    items = (
        (
            await session.execute(
                select(InvoiceItem).where(
                    InvoiceItem.invoice_id == invoice.id, InvoiceItem.is_deleted.is_(False)
                )
            )
        )
        .scalars()
        .all()
    )
    gross = Decimal("0")
    for item in items:
        returned = await _returned_qty(session, item.id)
        if returned:
            gross += item.line_total * returned / item.quantity
    return gross


async def get_returnable_by_number(
    session: AsyncSession, *, branch_id: uuid.UUID, invoice_number: str
) -> dict[str, object]:
    """Resolve a human-facing invoice number (as printed on the receipt) within a
    branch, then return the same shape as get_returnable — the entry point for
    the returns UI, which never sees invoice UUIDs."""
    invoice = (
        await session.execute(
            select(Invoice).where(
                Invoice.branch_id == branch_id,
                Invoice.invoice_number == invoice_number.strip(),
                Invoice.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    if invoice is None:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 404, message="Invoice not found.")
    return await get_returnable(session, invoice.id)


async def get_returnable(session: AsyncSession, invoice_id: uuid.UUID) -> dict[str, object]:
    """Per original line: sold / already-returned / still-returnable quantities.
    Drives the return UI. Lines are aggregated by invoice_item (a FEFO-sliced sale
    keeps one return line per batch, so stock returns to the exact batch)."""
    invoice = (
        await session.execute(
            select(Invoice).where(Invoice.id == invoice_id, Invoice.is_deleted.is_(False))
        )
    ).scalar_one_or_none()
    if invoice is None:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 404, message="Invoice not found.")

    rows = (
        await session.execute(
            select(InvoiceItem, Medication, MedicationPackaging)
            .join(Medication, Medication.id == InvoiceItem.medication_id)
            .join(MedicationPackaging, MedicationPackaging.id == InvoiceItem.packaging_id)
            .where(InvoiceItem.invoice_id == invoice_id, InvoiceItem.is_deleted.is_(False))
            .order_by(InvoiceItem.created_at)
        )
    ).all()

    lines: list[dict[str, object]] = []
    for item, medication, packaging in rows:
        returned = await _returned_qty(session, item.id)
        returnable = item.quantity - returned
        lines.append(
            {
                "invoice_item_id": str(item.id),
                "medication_id": str(item.medication_id),
                "trade_name": medication.trade_name,
                "trade_name_ar": medication.trade_name_ar,
                "packaging_name_ar": packaging.name_ar,
                "unit_price": str(item.unit_price),
                "tax_rate": str(item.tax_rate),
                "sold_qty": str(item.quantity),
                "returned_qty": str(returned),
                "returnable_qty": str(returnable if returnable > 0 else Decimal("0.000")),
            }
        )
    return {
        "invoice_id": str(invoice.id),
        "invoice_number": invoice.invoice_number,
        "invoice_type": invoice.invoice_type,
        "status": invoice.status,
        "currency_code": invoice.currency_code,
        # Fraction of each line's price actually paid after a loyalty redemption
        # discount (1 when none) — lets the UI preview the refund.
        "paid_ratio": str((await _paid_ratio(session, invoice)).quantize(Decimal("0.000001"))),
        "lines": lines,
    }


async def create_return(
    session: AsyncSession,
    *,
    actor: User,
    original_invoice_id: uuid.UUID,
    lines: list[ReturnLine],
    reason: str | None = None,
    refund_method: str = "cash",
    defer_settlement: bool = False,
    commit: bool = True,
) -> Return:
    """Create a credit note for part or all of a completed sale (one atomic tx).

    `defer_settlement` (WAVE 2 / B19) builds the credit note — stock back, lines,
    loyalty reversal, debt relief, audit — but leaves the money booking to the
    caller, which is what an exchange needs: the credit note's value is only known
    to be a trade-in once the replacement invoice exists. `commit=False` keeps the
    whole exchange (return + replacement) in the caller's transaction.
    """
    if not lines:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Empty return.")
    if refund_method not in _REFUND_METHODS:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Invalid refund method.")
    lines = _merge_lines(lines)

    invoice = (
        await session.execute(
            select(Invoice).where(Invoice.id == original_invoice_id, Invoice.is_deleted.is_(False))
            # Serialize concurrent returns of the SAME invoice: the already-returned
            # quantities and the cumulative refund cap below are read after this lock,
            # so a double-submit waits and then sees the first return's rows.
            # Lock order: invoice row first, stock rows after. The sale path locks
            # batches and then inserts a NEW invoice, never an existing one, so the
            # two paths cannot wait on each other.
            .with_for_update()
        )
    ).scalar_one_or_none()
    if invoice is None:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 404, message="Invoice not found.")
    if invoice.status != "completed":
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Invoice is not completed.")
    if invoice.invoice_type == "return":
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Cannot return a credit note.")
    if refund_method == "store_credit" and invoice.customer_id is None:
        # Reject before touching stock: store credit needs an owner.
        raise ApiError(ErrorCode.STORE_CREDIT_CUSTOMER_REQUIRED, 422)

    # Pass 1: validate every line and compute credits BEFORE touching stock, so a
    # bad line rejects the whole return cleanly (no partial state).
    #
    # Money rule: the credit is derived from the CUMULATIVE gross returned and
    # rounded ONCE, then split across the lines by largest remainder. Rounding each
    # line on its own drifts a piaster against what the customer paid: three 4.45
    # slices of a 13.35 line with a 0.20 loyalty discount refund 13.14 instead of
    # 13.15, and the same shape refunds a piaster too much in other directions.
    computed: list[_Computed] = []
    gross_request = Decimal("0")
    # A loyalty redemption discount is spread pro rata over the invoice's lines, so a
    # return refunds what was actually PAID (never more than the customer paid).
    paid_ratio = await _paid_ratio(session, invoice)
    for line in lines:
        if line.quantity <= 0:
            raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Quantity must be positive.")
        item = (
            await session.execute(
                select(InvoiceItem).where(
                    InvoiceItem.id == line.invoice_item_id,
                    InvoiceItem.invoice_id == original_invoice_id,
                    InvoiceItem.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if item is None:
            raise ApiError(ErrorCode.VALIDATION_FAILED, 404, message="Invoice line not found.")
        already = await _returned_qty(session, item.id)
        if line.quantity > item.quantity - already:
            raise ApiError(
                ErrorCode.VALIDATION_FAILED, 422, message="Return exceeds the sold quantity."
            )
        # Multiply before dividing so whole-unit splits stay exact (70 x 1 / 7 = 10).
        qty_smallest = (item.qty_smallest * line.quantity / item.quantity).quantize(
            _QTY, rounding=ROUND_HALF_UP
        )
        # This slice's own recorded total is the amount it was charged before the
        # invoice-level discount; a FULL slice takes it verbatim, a partial slice
        # takes its share of it.
        gross = item.line_total * line.quantity / item.quantity
        gross_request += gross
        computed.append(
            _Computed(
                item=item,
                qty=line.quantity,
                qty_smallest=qty_smallest,
                line_total=gross,
                tax=Decimal("0.00"),
                tax_rate=item.tax_rate,
            )
        )

    prior_gross_returned = await _prior_gross_returned(session, invoice)
    paid_before = (prior_gross_returned * paid_ratio).quantize(_CENTS, rounding=ROUND_HALF_UP)
    paid_after = ((prior_gross_returned + gross_request) * paid_ratio).quantize(
        _CENTS, rounding=ROUND_HALF_UP
    )
    total = paid_after - paid_before
    if total < 0:  # a pre-existing return already refunded more than was paid
        total = Decimal("0.00")
    for c, share in zip(
        computed, _allocate_cents(total, [c.line_total for c in computed]), strict=True
    ):
        c.line_total = share
        _, c.tax = tax_service.split_inclusive(share, c.tax_rate)
    tax_total = sum((c.tax for c in computed), Decimal("0.00"))
    prior_refunded = Decimal("0.00")
    prior_gross = Decimal("0.00")
    if invoice.discount_amount > 0 or invoice.customer_id is not None:
        prior_refunded = Decimal(
            (
                await session.execute(
                    select(func.coalesce(func.sum(Return.total), 0)).where(
                        Return.original_invoice_id == invoice.id, Return.is_deleted.is_(False)
                    )
                )
            ).scalar_one()
        )
        if invoice.total == Decimal("0.00") and invoice.discount_amount > 0:
            prior_gross = Decimal(
                (
                    await session.execute(
                        select(
                            func.coalesce(func.sum(ReturnItem.unit_price * ReturnItem.quantity), 0)
                        )
                        .join(Return, Return.id == ReturnItem.return_id)
                        .where(
                            Return.original_invoice_id == invoice.id,
                            Return.is_deleted.is_(False),
                            ReturnItem.is_deleted.is_(False),
                        )
                    )
                ).scalar_one()
            )
    if invoice.discount_amount > 0:
        # Pro-rata rounding can leave the cumulative refund a cent or two above what
        # was paid; trim the last line so refunds never exceed the invoice total.
        excess = total + prior_refunded - invoice.total
        if excess > 0:
            last = computed[-1]
            last.line_total = max(last.line_total - excess, Decimal("0.00"))
            _, last.tax = tax_service.split_inclusive(last.line_total, last.tax_rate)
            total = sum((c.line_total for c in computed), Decimal("0.00"))
            tax_total = sum((c.tax for c in computed), Decimal("0.00"))
    subtotal = (total - tax_total).quantize(_CENTS, rounding=ROUND_HALF_UP)

    open_session = await cashier_service.get_open_session(
        session, branch_id=invoice.branch_id, cashier_id=actor.id
    )
    credit_note = Return(
        branch_id=invoice.branch_id,
        original_invoice_id=invoice.id,
        return_number=await _next_return_number(session, invoice.branch_id),
        reason=(reason.strip() or None) if reason else None,
        currency_code=invoice.currency_code,
        subtotal=subtotal,
        tax_amount=tax_total,
        total=total,
        refund_method=refund_method,
        customer_id=invoice.customer_id,
        cash_session_id=open_session.id if open_session is not None else None,
        created_by=actor.id,
    )
    session.add(credit_note)
    await session.flush()

    # Returned stock lands in a DISTINCT batch (plan D3): quarantined by default
    # (pharmacist review before resale), or active if the branch opts in. Using a
    # separate batch — rather than merging back into the original — lets returned
    # units carry their own status so only inspected stock becomes sellable.
    to_active = await _returned_stock_to_active(session, invoice.branch_id)
    return_status = "active" if to_active else "quarantined"

    # Pass 2: land returned stock in its return batch + write the credit lines.
    for c in computed:
        item = c.item
        origin = (
            await session.execute(
                select(MedicationBatch).where(MedicationBatch.id == item.batch_id)
            )
        ).scalar_one()
        return_batch = MedicationBatch(
            branch_id=invoice.branch_id,
            medication_id=item.medication_id,
            batch_number=origin.batch_number,
            expiry_date=origin.expiry_date,
            quantity=c.qty_smallest,
            # The returned units carry the cost the SALE was costed at (frozen on
            # the sale line), not the origin batch's possibly-corrected price.
            purchase_price=item.unit_cost,
            supplier_id=origin.supplier_id,
            status=return_status,
            created_by=actor.id,
        )
        session.add(return_batch)
        await session.flush()  # resolve return_batch.id for the movement/line FKs
        session.add(
            StockMovement(
                branch_id=invoice.branch_id,
                batch_id=return_batch.id,
                movement_type="return_in",
                quantity_delta=c.qty_smallest,
                reference_type="return",
                reference_id=credit_note.id,
                reason="customer_return",
                created_by=actor.id,
            )
        )
        # Only ACTIVE batches contribute to the derived cache (invariant holds);
        # quarantined returned stock is added to the cache on later release
        # (inventory_service.set_batch_status).
        if return_status == "active":
            await inventory_service.apply_cache_delta(
                session, invoice.branch_id, item.medication_id, c.qty_smallest
            )
        session.add(
            ReturnItem(
                branch_id=invoice.branch_id,
                return_id=credit_note.id,
                invoice_item_id=item.id,
                medication_id=item.medication_id,
                packaging_id=item.packaging_id,
                batch_id=return_batch.id,
                quantity=c.qty,
                qty_smallest=c.qty_smallest,
                unit_price=item.unit_price,
                line_total=c.line_total,
                unit_cost=item.unit_cost,
                tax_rate=c.tax_rate,
                tax_amount=c.tax,
                created_by=actor.id,
            )
        )

    # Reverse loyalty points earned on the original sale (clamped, never negative)
    # — atomic with the credit note. No-op for a walk-in sale (no customer).
    if invoice.customer_id is not None:
        await customer_service.reverse_for_return(
            session,
            actor=actor,
            customer_id=invoice.customer_id,
            refunded_total=total,
            return_id=credit_note.id,
            already_refunded=prior_refunded,
        )
        redeem_refunded = min(invoice.total, prior_refunded + total)
        redeem_original = invoice.total
        if invoice.total == Decimal("0.00") and invoice.discount_amount > 0:
            original_gross = invoice.total + invoice.discount_amount
            current_gross = sum(
                (
                    (c.item.unit_price * c.qty).quantize(_CENTS, rounding=ROUND_HALF_UP)
                    for c in computed
                ),
                Decimal("0.00"),
            )
            redeem_refunded = min(original_gross, prior_gross + current_gross)
            redeem_original = original_gross
        await customer_service.reverse_redeemed_for_return(
            session,
            actor=actor,
            customer_id=invoice.customer_id,
            invoice_id=invoice.id,
            refunded_total=redeem_refunded,
            original_total=redeem_original,
            return_id=credit_note.id,
        )

    # WAVE 2 / D-03: a return of (part of) a credit sale first cancels the debt
    # still owed on that invoice; only the remainder is paid back in cash/card —
    # never refund money that was not received.
    relief = await receivables_service.relief_for_return(
        session,
        actor=actor,
        invoice=invoice,
        return_id=credit_note.id,
        branch_id=invoice.branch_id,
        refund_total=total,
        cash_session_id=credit_note.cash_session_id,
    )

    # A store-credit refund becomes a spendable balance for the customer, and the
    # rest of the credit leaves through the money ledger (negative), atomic with
    # the credit note. WAVE 2 / B19: an exchange settles the same credit note
    # against a replacement sale instead (settle_refund, called by
    # exchange_service after the replacement invoice exists), so it defers this.
    if not defer_settlement:
        await settle_refund(
            session,
            actor=actor,
            credit_note=credit_note,
            invoice=invoice,
            refund_method=refund_method,
            relief=relief,
        )

    # Slice A of the legal-receipt wave: a return is its own ETA document (a
    # credit note against the original receipt). Same rule as the sale: a local
    # insert inside this transaction, never a network call, so a counter with no
    # internet still takes goods back. The original receipt's ETA UUID is copied
    # when it has one; when it has not been accepted yet the credit note carries
    # no reference and its payload says so instead of inventing one.
    tax_profile = await tax_service.resolve_for_branch(session, invoice.branch_id)
    original_receipt = await ereceipt_service.get_for_invoice(session, invoice.id)
    original_eta_uuid = original_receipt.get("eta_uuid") if original_receipt else None
    await ereceipt_service.enqueue_for_return(
        session,
        credit_note=credit_note,
        einvoice_system=tax_profile.einvoice_system if tax_profile else None,
        original_eta_uuid=str(original_eta_uuid) if original_eta_uuid else None,
    )

    await audit_service.record(
        session,
        AuditAction.RETURN_CREATED,
        actor=actor,
        branch_id=invoice.branch_id,
        entity_type="return",
        entity_id=credit_note.id,
        metadata={
            "return_number": credit_note.return_number,
            "original_invoice": invoice.invoice_number,
            "total": str(total),
            "debt_relief": str(relief),
            "line_count": len(computed),
        },
    )
    if commit:
        await session.commit()
        await session.refresh(credit_note)
    else:
        await session.flush()
    return credit_note


async def settle_refund(
    session: AsyncSession,
    *,
    actor: User,
    credit_note: Return,
    invoice: Invoice,
    refund_method: str,
    relief: Decimal = Decimal("0.00"),
    exchange_credit: Decimal = Decimal("0.00"),
) -> Decimal:
    """Book how a credit note's value leaves the pharmacy (NO commit).

    `exchange_credit` is the part applied to a replacement sale: it is booked as
    an `exchange` line on the credit note (negative, mirrored by the positive
    `exchange` tender on the replacement invoice) and recorded on the row, so the
    report can tell a trade-in from money paid out. Whatever is left leaves by
    `refund_method` (store credit is issued as a balance instead of cash).
    """
    net_refund = (credit_note.total - relief).quantize(_CENTS, rounding=ROUND_HALF_UP)
    applied = Decimal(exchange_credit).quantize(_CENTS, rounding=ROUND_HALF_UP)
    if applied < 0:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Negative exchange credit.")
    if applied > net_refund:
        raise ApiError(
            ErrorCode.EXCHANGE_DIFFERENCE_UNSETTLED,
            422,
            message="The exchange credit is larger than the credit note.",
        )
    remainder = (net_refund - applied).quantize(_CENTS, rounding=ROUND_HALF_UP)
    credit_note.exchange_credit = applied

    if applied > 0:
        await payment_service.record(
            session,
            actor=actor,
            branch_id=credit_note.branch_id,
            amount=-applied,
            method="exchange",
            return_id=credit_note.id,
            cash_session_id=credit_note.cash_session_id,
        )
    if remainder > 0:
        if refund_method == "store_credit":
            await store_credit_service.issue_for_return(
                session,
                actor=actor,
                invoice=invoice,
                return_id=credit_note.id,
                branch_id=credit_note.branch_id,
                amount=remainder,
            )
        if refund_method == "cash" and credit_note.cash_session_id is not None:
            # Cash leaving the drawer goes through the SAME choke point as a
            # pay-out: lock the session row, then check the live balance under
            # it. Without this a refund booked its payment row without ever
            # touching cash_sessions, so a pay-out racing it read the drawer as
            # full, both committed, and expected_cash went negative.
            drawer = await cashier_service.lock_session(session, credit_note.cash_session_id)
            if drawer is not None and drawer.status == "open":
                await cashier_service.require_drawer_covers(
                    session, drawer=drawer, amount=remainder, outflow="refund"
                )
        await payment_service.record(
            session,
            actor=actor,
            branch_id=credit_note.branch_id,
            amount=-remainder,
            method=refund_method,
            return_id=credit_note.id,
            cash_session_id=credit_note.cash_session_id,
        )
    return applied


# --------------------------- read models ---------------------------


async def get_return(session: AsyncSession, return_id: uuid.UUID) -> dict[str, object]:
    row = (
        await session.execute(
            select(Return, Invoice.invoice_number)
            .join(Invoice, Invoice.id == Return.original_invoice_id)
            .where(Return.id == return_id, Return.is_deleted.is_(False))
        )
    ).first()
    if row is None:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 404, message="Return not found.")
    credit_note, invoice_number = row
    rows = (
        await session.execute(
            select(ReturnItem, Medication, MedicationPackaging)
            .join(Medication, Medication.id == ReturnItem.medication_id)
            .join(MedicationPackaging, MedicationPackaging.id == ReturnItem.packaging_id)
            .where(ReturnItem.return_id == return_id, ReturnItem.is_deleted.is_(False))
            .order_by(ReturnItem.created_at)
        )
    ).all()
    return {
        **_summary(credit_note, invoice_number),
        "items": [_item(i, m, p) for i, m, p in rows],
    }


async def list_returns(
    session: AsyncSession, *, branch_id: uuid.UUID, skip: int = 0, limit: int = 50
) -> tuple[list[dict[str, object]], int]:
    capped = min(max(limit, 1), MAX_PAGE_SIZE)
    conditions = [Return.branch_id == branch_id, Return.is_deleted.is_(False)]
    total = (await session.execute(select(func.count(Return.id)).where(*conditions))).scalar_one()
    rows = (
        await session.execute(
            select(Return, Invoice.invoice_number)
            .join(Invoice, Invoice.id == Return.original_invoice_id)
            .where(*conditions)
            .order_by(Return.created_at.desc())
            .offset(max(skip, 0))
            .limit(capped)
        )
    ).all()
    return [_summary(r, invoice_number) for r, invoice_number in rows], int(total)


def _summary(r: Return, invoice_number: str) -> dict[str, object]:
    return {
        "id": str(r.id),
        "return_number": r.return_number,
        "original_invoice_id": str(r.original_invoice_id),
        "original_invoice_number": invoice_number,
        "currency_code": r.currency_code,
        "subtotal": str(r.subtotal),
        "tax_amount": str(r.tax_amount),
        "total": str(r.total),
        "refund_method": r.refund_method,
        "reason": r.reason,
        "customer_id": str(r.customer_id) if r.customer_id else None,
        "created_at": r.created_at.isoformat(),
    }


def _item(
    item: ReturnItem, medication: Medication, packaging: MedicationPackaging
) -> dict[str, object]:
    return {
        "id": str(item.id),
        "medication_id": str(item.medication_id),
        "trade_name": medication.trade_name,
        "trade_name_ar": medication.trade_name_ar,
        "packaging_name_ar": packaging.name_ar,
        "quantity": str(item.quantity),
        "unit_price": str(item.unit_price),
        "line_total": str(item.line_total),
        "tax_amount": str(item.tax_amount),
    }
