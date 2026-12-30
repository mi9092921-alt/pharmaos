"""Walking-skeleton sale flow (Phase 0 / M12).

One ATOMIC transaction covers: barcode resolution -> unit conversion ->
FEFO batch picking -> batch decrement + stock_movements entries ->
invoice + invoice_items. A crash mid-sale persists NOTHING (offline
correctness: no partial invoices — CLAUDE.md crash-recovery requirement).

Inventory rules enforced here (CLAUDE.md):
- batches are the only quantity truth; every change writes a stock_movement
- quantities converted to the SMALLEST unit via medication_packaging
- FEFO: nearest expiry first
- no sale from a batch with status != 'active' or an expired batch (E-STK-002)
- insufficient stock -> E-STK-001, nothing persisted

P2-M8 — prescriptions + controlled substances (same one transaction):
- a requires_prescription medication needs a linked, valid prescription_item
  with enough remaining quantity (E-RX-001/002/003); dispensing increments the
  item's running total and the prescription's status is recomputed
- a controlled_substance medication ALWAYS writes an append-only
  controlled_substance_log row per batch slice, regardless of Rx linkage
"""

import hashlib
import json
import uuid
from dataclasses import dataclass, replace
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.audit import AuditAction
from pharmaos_api.config import get_settings as get_app_settings
from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.gs1 import Gs1ParseError, parse_gs1
from pharmaos_api.models import (
    Branch,
    Customer,
    CustomerBranch,
    Invoice,
    InvoiceItem,
    Medication,
    MedicationBarcode,
    MedicationBatch,
    MedicationPackaging,
    StockMovement,
    User,
)
from pharmaos_api.services import (
    audit_service,
    cashier_service,
    catalog_service,
    controlled_substance_service,
    customer_service,
    ddi_service,
    discount_service,
    pack_serial_service,
    payment_service,
    prescription_service,
    receivables_service,
    store_credit_service,
    tax_service,
)
from pharmaos_api.services.compliance import ereceipt_service
from pharmaos_api.timeutil import pharmacy_today

_QTY = Decimal("0.001")


@dataclass(frozen=True)
class ScanResult:
    medication_id: uuid.UUID
    trade_name: str
    trade_name_ar: str | None
    packaging_id: uuid.UUID
    packaging_name_ar: str
    level: int
    selling_price: Decimal
    requires_prescription: bool
    controlled_substance: bool
    is_medicine: bool


@dataclass(frozen=True)
class SaleLine:
    """One cart line (M8 POS).

    Identification — one of:
    - barcode only: the scanned/default packaging level (skeleton behavior);
    - barcode + packaging_id: POS unit switching — the cashier scanned the pack
      but sells a different level (box/strip/tablet) of the SAME medication;
    - medication_id + packaging_id: name-search line (no barcode on hand).

    prescription_item_id (P2-M8): required when the resolved medication has
    requires_prescription=True (else E-RX-001); validated against the item's
    remaining quantity (else E-RX-002) and its parent prescription's status
    (else E-RX-003 / PRESCRIPTION_INVALID).
    """

    quantity: Decimal  # at the sold packaging level
    barcode: str | None = None
    medication_id: uuid.UUID | None = None
    packaging_id: uuid.UUID | None = None
    prescription_item_id: uuid.UUID | None = None


@dataclass(frozen=True)
class PaymentLine:
    """One tender of a (possibly split) sale: how much was paid by which method.

    `amount=None` means "the rest of the total" (at most one line per sale), so a
    client never has to reproduce the server's rounding/VAT/loyalty math to the cent."""

    method: str
    amount: Decimal | None = None


@dataclass(frozen=True)
class ResolvedPayment:
    """A tender line after validation: the amount is always known."""

    method: str
    amount: Decimal


# Methods a sale can be tendered with. "credit" (آجل, WAVE 2 / D-03) leaves the
# line on the customer's account — only valid in `payments` with a customer whose
# credit limit allows it. "store_credit" (رصيد متجر, WAVE 2 / D-04) spends the
# customer's issued store credit — also needs a customer (and enough balance).
SALE_PAYMENT_METHODS = ("cash", "card", "credit", "store_credit")
# WAVE 2 / B19: the trade-in value of an exchange. NOT in SALE_PAYMENT_METHODS on
# purpose — a client can never tender a sale with "exchange" (that would be free
# money); the line exists only when create_sale is called by exchange_service
# with `exchange_credit_available`, which is the value of a credit note this
# transaction is creating.
EXCHANGE_PAYMENT_METHOD = "exchange"
LEGACY_PAYMENT_METHODS = ("cash", "card")  # the single `payment_method` field
MIXED_PAYMENT_METHOD = "mixed"
_MAX_PAYMENT_LINES = len(SALE_PAYMENT_METHODS)
_CENT = Decimal("0.01")


def _validate_payment_lines(payments: list[PaymentLine], total: Decimal) -> list[ResolvedPayment]:
    """Authoritative check of split-tender lines against the server total.

    One line per method (a sale has at most one cash and one card tender),
    every amount strictly positive, and the lines must add up to the total to
    the cent — never more (no silent overpayment) and never less (an unpaid
    remainder must be an explicit `credit` line). One line may omit its amount to take
    whatever is left of the total."""
    if not payments or len(payments) > _MAX_PAYMENT_LINES:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Invalid payment lines.")
    methods = [line.method for line in payments]
    if len(set(methods)) != len(methods) or any(m not in SALE_PAYMENT_METHODS for m in methods):
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Invalid payment method.")
    open_lines = [line for line in payments if line.amount is None]
    if len(open_lines) > 1:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Only one line may take the rest.")

    fixed: dict[str, Decimal] = {}
    for line in payments:
        if line.amount is None:
            continue
        amount = line.amount.quantize(_CENT, rounding=ROUND_HALF_UP)
        if amount <= 0:
            raise ApiError(
                ErrorCode.VALIDATION_FAILED, 422, message="Payment amount must be positive."
            )
        fixed[line.method] = amount
    fixed_sum = sum(fixed.values(), Decimal("0.00"))
    resolved: list[ResolvedPayment] = []
    for line in payments:
        if line.amount is None:
            rest = (total - fixed_sum).quantize(_CENT, rounding=ROUND_HALF_UP)
            if rest <= 0:
                raise ApiError(
                    ErrorCode.VALIDATION_FAILED, 422, message="Nothing is left for the open line."
                )
            resolved.append(ResolvedPayment(method=line.method, amount=rest))
        else:
            resolved.append(ResolvedPayment(method=line.method, amount=fixed[line.method]))
    paid = sum((line.amount for line in resolved), Decimal("0.00"))
    if paid != total:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED, 422, message="Payment lines must equal the sale total."
        )
    return resolved


# The owner's legal decision, isolated to one switch point: is a loyalty
# redemption a DISCOUNT (it reduces the consideration, so VAT is due on 90 of a
# 100 sale) or a MEANS OF PAYMENT (the consideration stays 100, so VAT is due on
# 100 and the points are simply how part of it was paid)? Default: discount,
# because the customer hands over less and the receipt shows the reduction.
# Flipping this changes the VAT base and nothing else: the money the customer
# pays and the points consumed are identical either way. A full means-of-payment
# representation would also have to split the payment across cash and points,
# which the invoice model does not carry yet.
LOYALTY_REDEMPTION_IS_A_DISCOUNT = True


def _sale_fingerprint(
    *,
    branch_id: uuid.UUID,
    lines: list[SaleLine],
    payment_method: str,
    tendered: Decimal | None,
    serials: list[str] | None,
    customer_id: uuid.UUID | None,
    redeem_points: int,
    ddi_ack_token: str | None,
    payments: list[PaymentLine] | None = None,
    discount_percent: Decimal | None = None,
    manual_discount: Decimal | None = None,
) -> str:
    """Canonical request identity used to make idempotency keys safe to reuse.

    The fingerprint intentionally covers every client-controlled sale input. A
    retry with the same key but a different basket/payment/customer is a conflict,
    not an invitation to return an unrelated invoice.
    """
    payload: dict[str, object] = {
        "branch_id": str(branch_id),
        "lines": [
            {
                "quantity": str(line.quantity),
                "barcode": line.barcode,
                "medication_id": str(line.medication_id) if line.medication_id else None,
                "packaging_id": str(line.packaging_id) if line.packaging_id else None,
                "prescription_item_id": (
                    str(line.prescription_item_id) if line.prescription_item_id else None
                ),
            }
            for line in lines
        ],
        "payment_method": payment_method,
        "tendered": str(tendered) if tendered is not None else None,
        "serials": serials,
        "customer_id": str(customer_id) if customer_id else None,
        "redeem_points": redeem_points,
        "ddi_ack_token": ddi_ack_token,
        # The discount is part of the request identity: the same key resent with a
        # different concession is a different sale and must conflict, not return
        # the first invoice. Normalised to cents so "5" and "5.00" are one value.
        "manual_discount": (
            str(manual_discount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
            if manual_discount is not None
            else None
        ),
    }
    if payments is not None:
        # Added only for split-tender payments so single-method fingerprints (and
        # any retry that straddles an upgrade) stay byte-identical to before.
        payload["payments"] = [
            [p.method, str(p.amount) if p.amount is not None else "rest"] for p in payments
        ]
    if discount_percent is not None:
        # Same rule as `payments`: only present when a manual discount is requested.
        # The approval TOKEN is deliberately excluded (a single-use secret, and the
        # retry that returns the original invoice must not depend on it).
        payload["discount_percent"] = str(discount_percent)
    encoded = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _scan_result(medication: Medication, packaging: MedicationPackaging) -> ScanResult:
    return ScanResult(
        medication_id=medication.id,
        trade_name=medication.trade_name,
        trade_name_ar=medication.trade_name_ar,
        packaging_id=packaging.id,
        packaging_name_ar=packaging.name_ar,
        level=packaging.level,
        selling_price=packaging.selling_price,
        requires_prescription=medication.requires_prescription,
        controlled_substance=medication.controlled_substance,
        is_medicine=medication.is_medicine,
    )


async def resolve_barcode(session: AsyncSession, barcode: str) -> ScanResult:
    """Exact barcode match — the fastest POS path (indexed; scan->display < 50ms)."""
    stmt = (
        select(MedicationBarcode, Medication)
        .join(Medication, Medication.id == MedicationBarcode.medication_id)
        .where(
            MedicationBarcode.barcode == barcode,
            MedicationBarcode.is_deleted.is_(False),
            Medication.is_deleted.is_(False),
            Medication.is_active.is_(True),
        )
    )
    row = (await session.execute(stmt)).first()
    if row is None:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 404, message="Unknown barcode.")
    barcode_row, medication = row

    packaging = await _resolve_sale_packaging(session, medication.id, barcode_row.packaging_id)
    return _scan_result(medication, packaging)


async def resolve_scan_code(session: AsyncSession, code: str) -> ScanResult:
    """POS scan entry point: exact barcode first (fast path), then a GS1
    DataMatrix fallback — Egyptian packs carry 2D codes (EDA track & trace),
    so a POS scanner may hand us a full GS1 element string instead of an EAN13.
    The embedded GTIN resolves via medications.gtin or a stored barcode."""
    try:
        return await resolve_barcode(session, code)
    except ApiError as unknown_barcode:
        try:
            pack = parse_gs1(code)
        except Gs1ParseError:
            raise unknown_barcode from None
        if pack.gtin is None:
            raise unknown_barcode from None
        medication = await catalog_service.find_by_gtin(session, pack.gtin)
        if medication is None or not medication.is_active:
            raise unknown_barcode from None
        packaging = await _resolve_sale_packaging(session, medication.id, None)
        return _scan_result(medication, packaging)


async def _get_sellable_packaging_of(
    session: AsyncSession, medication_id: uuid.UUID, packaging_id: uuid.UUID
) -> MedicationPackaging:
    """A packaging override is only valid for the SAME medication and must be
    sellable — a foreign or retired level would silently sell the wrong item."""
    packaging = await session.get(MedicationPackaging, packaging_id)
    if (
        packaging is None
        or packaging.is_deleted
        or packaging.medication_id != medication_id
        or not packaging.is_sellable
    ):
        raise ApiError(
            ErrorCode.VALIDATION_FAILED,
            422,
            message="Packaging level does not belong to this medication or is not sellable.",
        )
    return packaging


async def _resolve_line(session: AsyncSession, line: SaleLine) -> ScanResult:
    """Resolve a SaleLine to its medication + sold packaging level (see SaleLine)."""
    if line.barcode:
        scan = await resolve_barcode(session, line.barcode)
        if line.packaging_id is None or line.packaging_id == scan.packaging_id:
            return scan
        packaging = await _get_sellable_packaging_of(session, scan.medication_id, line.packaging_id)
        return replace(
            scan,
            packaging_id=packaging.id,
            packaging_name_ar=packaging.name_ar,
            level=packaging.level,
            selling_price=packaging.selling_price,
        )

    if line.medication_id is None or line.packaging_id is None:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED,
            422,
            message="Sale line needs a barcode or medication_id + packaging_id.",
        )
    medication = (
        await session.execute(
            select(Medication).where(
                Medication.id == line.medication_id,
                Medication.is_deleted.is_(False),
                Medication.is_active.is_(True),
            )
        )
    ).scalar_one_or_none()
    if medication is None:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 404, message="Unknown medication.")
    packaging = await _get_sellable_packaging_of(session, medication.id, line.packaging_id)
    return _scan_result(medication, packaging)


async def _resolve_sale_packaging(
    session: AsyncSession, medication_id: uuid.UUID, packaging_id: uuid.UUID | None
) -> MedicationPackaging:
    """Barcode-linked level wins; otherwise the medication's default sale level."""
    if packaging_id is not None:
        packaging = await session.get(MedicationPackaging, packaging_id)
        if packaging is not None and not packaging.is_deleted and packaging.is_sellable:
            return packaging
    stmt = (
        select(MedicationPackaging)
        .where(
            MedicationPackaging.medication_id == medication_id,
            MedicationPackaging.is_deleted.is_(False),
            MedicationPackaging.is_sellable.is_(True),
        )
        .order_by(MedicationPackaging.is_default_sale.desc(), MedicationPackaging.level)
        .limit(1)
    )
    packaging = (await session.execute(stmt)).scalar_one_or_none()
    if packaging is None:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="No sellable packaging level.")
    return packaging


async def _next_invoice_number(session: AsyncSession, branch_id: uuid.UUID) -> str:
    """Skeleton numbering: INV-YYYYMMDD-NNNN per branch per day.

    LOCAL device date — the pharmacy's daily sequence resets at local
    midnight (cash sessions and Z-reports are local-day concepts).
    The UNIQUE(branch_id, invoice_number) constraint is the correctness
    backstop; on a rare collision the client re-submits the sale.
    """
    today = pharmacy_today().strftime("%Y%m%d")
    prefix = f"INV-{today}-"
    # Serialize concurrent sales of this branch+day so the count+1 below can
    # neither collide nor leave gaps: the lock releases with the transaction,
    # and a rolled-back sale never advanced the count it observed.
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
        {"lock_key": f"invnum:{branch_id}:{today}"},
    )
    stmt = select(func.count(Invoice.id)).where(
        Invoice.branch_id == branch_id, Invoice.invoice_number.like(prefix + "%")
    )
    count = (await session.execute(stmt)).scalar_one()
    return f"{prefix}{count + 1:04d}"


def allocate_line_slices(
    *,
    line_quantity: Decimal,
    line_total: Decimal,
    line_vat: Decimal,
    slice_quantities: list[Decimal],
) -> list[tuple[Decimal, Decimal, Decimal]]:
    """Split ONE sale line across FEFO batch slices -> (display_qty, total, vat).

    The line's total and VAT are authoritative: every slice is rounded to the
    cent (display qty to 3 dp) proportionally, and the LAST slice takes the
    exact remainder, so the slices always sum to the line total, the line VAT
    and the line quantity - independent per-slice rounding can never drift a
    piaster (e.g. 24.99 x 3 = 74.97 over 15/15 units, or VAT 0.01 off).
    """
    needed = sum(slice_quantities, Decimal(0))
    out: list[tuple[Decimal, Decimal, Decimal]] = []
    alloc_q = Decimal("0.000")
    alloc_t = Decimal("0.00")
    alloc_v = Decimal("0.00")
    last = len(slice_quantities) - 1
    for i, q in enumerate(slice_quantities):
        if i == last:
            # Explicit 3 dp: the DB column rounds anyway, so make the rounding visible.
            disp = (line_quantity - alloc_q).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
            tot, vat = line_total - alloc_t, line_vat - alloc_v
        else:
            disp = (line_quantity * q / needed).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
            tot = (line_total * q / needed).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            vat = (line_vat * q / needed).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            # A slice's VAT can never exceed its own total.
            vat = min(vat, tot)
        alloc_q += disp
        alloc_t += tot
        alloc_v += vat
        out.append((disp, tot, vat))
    return out


def _apply_discount_to_items(items: list[InvoiceItem], discount: Decimal) -> None:
    """Push an invoice-level discount down onto the lines, VAT included.

    Each slice's total drops by its pro-rata share (last one absorbs the rounding
    so the shares add to exactly `discount`), then its VAT is re-extracted from
    the smaller total at the same rate. `unit_price` deliberately keeps the shelf
    price: the discount is an invoice-level concession, not a repricing of the
    catalogue, and the receipt shows both.
    """
    gross = sum((item.line_total for item in items), Decimal("0.00"))
    if gross <= 0 or not items:
        return
    allocated = Decimal("0.00")
    last = len(items) - 1
    for idx, item in enumerate(items):
        if idx == last:
            share = discount - allocated
        else:
            share = (discount * item.line_total / gross).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            allocated += share
        if share > item.line_total:
            share = item.line_total
        item.line_total = (item.line_total - share).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        _, item.tax_amount = tax_service.split_inclusive(item.line_total, item.tax_rate)


async def create_sale(
    session: AsyncSession,
    *,
    branch_id: uuid.UUID,
    lines: list[SaleLine],
    cashier: User,
    payment_method: str = "cash",
    tendered: Decimal | None = None,
    expected_total: Decimal | None = None,
    serials: list[str] | None = None,
    customer_id: uuid.UUID | None = None,
    redeem_points: int = 0,
    manual_discount: Decimal | None = None,
    ddi_ack_token: str | None = None,
    idempotency_key: str | None = None,
    payments: list[PaymentLine] | None = None,
    discount_percent: Decimal | None = None,
    discount_approval_token: str | None = None,
    exchange_credit_available: Decimal | None = None,
    commit: bool = True,
) -> Invoice:
    """Create a completed sale invoice in ONE transaction (see module docstring).

    WAVE 2: `payments` (split tender, e.g. cash + card) replaces the single
    `payment_method`; the lines must sum to the server total. The invoice's
    `payment_method` is the method for one line and "mixed" for several; the money
    ledger (`payments` table) always carries the exact per-method lines.

    M10: the invoice links to the seller's OPEN cash session when one exists
    (sales without a session stay legal — a pharmacist holds sales.create but
    not cashier.open_session). `tendered` persists the customer cash math
    (cash only; change = tendered − total).

    WAVE 2 / B19: `exchange_credit_available` is the value of the credit note the
    exchange flow is creating in THIS transaction. The trade-in is applied first
    (at most the sale total) and `payments` only has to cover the difference, so
    a 60.00 trade-in against a 100.00 sale is 60.00 exchange + 40.00 cash. It is
    never accepted from a client: the value comes from a return this transaction
    just booked. `commit=False` lets that flow (and only it) commit the return,
    the sale and the exchange row as one atomic unit.
    """
    if not lines:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Empty sale.")
    manual_percent = (
        discount_service.normalize_percent(discount_percent)
        if discount_percent is not None
        else None
    )

    branch = await session.get(Branch, branch_id)
    if branch is None or branch.is_deleted or not branch.is_active:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Unknown branch.")

    # Enforce customer scope inside the service too. The desktop/CLI callers do
    # not pass through the HTTP branch guard, so transport-level authorization
    # cannot be the only protection for loyalty and customer history.
    if customer_id is not None and (cashier.role is None or cashier.role.code != "super_admin"):
        customer_exists = (
            await session.execute(
                select(Customer.id).where(
                    Customer.id == customer_id,
                    Customer.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if customer_exists is None:
            raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Unknown customer.")
        customer_branch = (
            await session.execute(
                select(CustomerBranch.id).where(
                    CustomerBranch.customer_id == customer_id,
                    CustomerBranch.branch_id == branch_id,
                    CustomerBranch.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if customer_branch is None:
            raise ApiError(ErrorCode.PERMISSION_DENIED, 403)

    fingerprint = _sale_fingerprint(
        branch_id=branch_id,
        lines=lines,
        payment_method=payment_method,
        tendered=tendered,
        serials=serials,
        customer_id=customer_id,
        redeem_points=redeem_points,
        ddi_ack_token=ddi_ack_token,
        payments=payments,
        discount_percent=manual_percent,
        manual_discount=manual_discount,
    )
    if idempotency_key is not None:
        # F-004: a retried request returns the original invoice (no second sale, no
        # second stock deduction). The advisory lock serialises two concurrent retries.
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:k))"),
            {"k": f"idem:{branch_id}:{cashier.id}:{idempotency_key}"},
        )
        existing_rows = (
            (
                await session.execute(
                    select(Invoice)
                    .where(
                        Invoice.branch_id == branch_id,
                        Invoice.created_by == cashier.id,
                        Invoice.idempotency_key == idempotency_key,
                    )
                    .order_by(Invoice.created_at)
                )
            )
            .scalars()
            .all()
        )
        if len(existing_rows) > 1:
            raise ApiError(
                ErrorCode.SYNC_CONFLICT,
                409,
                message="Idempotency key is ambiguous; contact support before retrying.",
            )
        if existing_rows:
            existing = existing_rows[0]
            if existing.idempotency_fingerprint != fingerprint:
                raise ApiError(
                    ErrorCode.SYNC_CONFLICT,
                    409,
                    message="Idempotency key was already used for a different sale.",
                )
            return existing

    # Expiry is a LOCAL-date concept: a batch expired "yesterday" on the
    # pharmacy's clock must not sell, even while UTC is still on that date
    # (Egypt is UTC+2/+3 — a UTC date check would allow post-expiry sales
    # for a few hours after midnight).
    today = pharmacy_today()
    # P2-M6 — the branch's VAT profile (via its country); None => 0% VAT.
    tax_profile = await tax_service.resolve_for_branch(session, branch_id)
    gross_total = Decimal("0.00")
    tax_total = Decimal("0.00")
    pending_items: list[InvoiceItem] = []
    pending_movements: list[StockMovement] = []
    # P2-M8 — controlled-substance log entries (one per batch slice, written
    # after invoice_item ids resolve) and the set of prescriptions touched this
    # sale (status is recomputed once per prescription, after all lines).
    pending_controlled: list[tuple[InvoiceItem, uuid.UUID | None]] = []
    touched_prescriptions: set[uuid.UUID] = set()
    resolved_basket_items: list[tuple[str, str, Decimal]] = []

    for line in lines:
        if line.quantity <= 0:
            raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Quantity must be positive.")
        # invoice_items.quantity / qty_smallest are NUMERIC(…,3): a quantity the
        # column cannot hold would be stored rounded while the money was computed
        # from the raw value, and a quantity that rounds to 0.000 smallest units
        # would charge the customer for a line that never moves stock.
        if line.quantity != line.quantity.quantize(_QTY, rounding=ROUND_HALF_UP):
            raise ApiError(
                ErrorCode.VALIDATION_FAILED,
                422,
                message="Quantity supports at most 3 decimal places.",
            )
        scan = await _resolve_line(session, line)
        resolved_basket_items.append(
            (str(scan.medication_id), str(scan.packaging_id), line.quantity)
        )
        factor = await catalog_service.smallest_unit_factor(session, scan.medication_id, scan.level)
        needed = (line.quantity * factor).quantize(_QTY, rounding=ROUND_HALF_UP)
        if needed <= 0:
            # The pack factor can shrink the line below the stored precision even
            # when the quantity itself was valid (a 0.0002 box of 5). Refuse it
            # instead of writing an invoice with no line and no stock movement.
            raise ApiError(
                ErrorCode.VALIDATION_FAILED,
                422,
                message="Quantity is too small to sell at this packaging level.",
            )

        # P2-M8 — a prescription-required medication must link a prescription
        # item with enough remaining quantity; the item's dispensed total is
        # incremented now (rolls back with the whole sale on any later failure,
        # since nothing commits until the end).
        line_prescription_id: uuid.UUID | None = None
        if line.prescription_item_id is not None:
            rx_item = await prescription_service.get_item_for_update(
                session, line.prescription_item_id
            )
            if rx_item.branch_id != branch_id:  # F-001: no cross-branch prescriptions
                raise ApiError(ErrorCode.PRESCRIPTION_INVALID, 422)
            if rx_item.medication_id != scan.medication_id:
                raise ApiError(
                    ErrorCode.PRESCRIPTION_INVALID,
                    422,
                    message="Prescription item does not match this medication.",
                )
            rx_remaining = rx_item.prescribed_qty_smallest - rx_item.dispensed_qty_smallest
            if needed > rx_remaining:
                raise ApiError(ErrorCode.PRESCRIPTION_EXCEEDED, 409)
            rx_item.dispensed_qty_smallest = rx_item.dispensed_qty_smallest + needed
            rx_item.updated_by = cashier.id
            line_prescription_id = rx_item.prescription_id
            touched_prescriptions.add(rx_item.prescription_id)
        elif scan.requires_prescription:
            raise ApiError(ErrorCode.PRESCRIPTION_REQUIRED, 422)

        # FEFO: nearest expiry first; lock candidate rows for this transaction.
        stmt = (
            select(MedicationBatch)
            .where(
                MedicationBatch.branch_id == branch_id,
                MedicationBatch.medication_id == scan.medication_id,
                MedicationBatch.is_deleted.is_(False),
                MedicationBatch.status == "active",
                MedicationBatch.expiry_date >= today,
                MedicationBatch.quantity > 0,
            )
            .order_by(MedicationBatch.expiry_date, MedicationBatch.received_at)
            .with_for_update()
        )
        batches = list((await session.execute(stmt)).scalars())
        available = sum((b.quantity for b in batches), Decimal(0))

        if available < needed:
            # Distinguish "nothing valid but blocked stock exists" (E-STK-002).
            blocked_stmt = select(func.count(MedicationBatch.id)).where(
                MedicationBatch.branch_id == branch_id,
                MedicationBatch.medication_id == scan.medication_id,
                MedicationBatch.is_deleted.is_(False),
                MedicationBatch.quantity > 0,
                (MedicationBatch.status != "active") | (MedicationBatch.expiry_date < today),
            )
            blocked = (await session.execute(blocked_stmt)).scalar_one()
            code = ErrorCode.BATCH_EXPIRED if blocked > 0 else ErrorCode.STOCK_INSUFFICIENT
            raise ApiError(code, 409)

        line_total = (line.quantity * scan.selling_price).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        gross_total += line_total
        line_rate = tax_service.rate_for(tax_profile, is_medicine=scan.is_medicine)
        _, line_vat = tax_service.split_inclusive(line_total, line_rate)
        # FEFO pass: decide each batch slice first so the money can be allocated
        # across ALL slices at once (line total and line VAT are authoritative).
        remaining = needed
        picked: list[tuple[MedicationBatch, Decimal]] = []
        for batch in batches:
            if remaining <= 0:
                break
            slice_qty = min(batch.quantity, remaining)
            batch.quantity = batch.quantity - slice_qty
            if batch.quantity == 0:
                batch.status = "depleted"
            remaining -= slice_qty
            picked.append((batch, slice_qty))
        allocations = allocate_line_slices(
            line_quantity=line.quantity,
            line_total=line_total,
            line_vat=line_vat,
            slice_quantities=[q for _, q in picked],
        )
        tax_total += line_vat
        for (batch, slice_qty), (slice_display, slice_total, slice_vat) in zip(
            picked, allocations, strict=True
        ):
            pending_items.append(
                InvoiceItem(
                    branch_id=branch_id,
                    medication_id=scan.medication_id,
                    packaging_id=scan.packaging_id,
                    batch_id=batch.id,
                    quantity=slice_display,
                    qty_smallest=slice_qty,
                    unit_price=scan.selling_price,
                    line_total=slice_total,
                    # COGS snapshot: freeze this batch's CURRENT unit cost into the
                    # slice — later price corrections must not rewrite this sale.
                    unit_cost=batch.purchase_price,
                    tax_rate=line_rate,
                    tax_amount=slice_vat,
                    created_by=cashier.id,
                )
            )
            # P2-M8 — one controlled-substance register row per batch slice
            # (mirrors the existing per-slice stock_movements granularity);
            # written after invoice_item ids resolve, below.
            if scan.controlled_substance:
                pending_controlled.append((pending_items[-1], line_prescription_id))
            pending_movements.append(
                StockMovement(
                    branch_id=branch_id,
                    batch_id=batch.id,
                    movement_type="sale_out",
                    quantity_delta=-slice_qty,
                    reference_type="invoice",
                    created_by=cashier.id,
                )
            )
            # Derived cache maintained in the SAME transaction (CLAUDE.md).
            from pharmaos_api.services.inventory_service import apply_cache_delta

            await apply_cache_delta(session, branch_id, scan.medication_id, -slice_qty)

    # P2-M8 — re-derive each touched prescription's status now that every
    # line's dispensed_qty_smallest increment is applied (still no commit).
    for prescription_id in touched_prescriptions:
        await prescription_service.recompute_status(session, prescription_id)

    # P2-M6 — prices are VAT-INCLUSIVE: the customer total stays the sum of gross
    # line prices; VAT is extracted into tax_amount and subtotal is the net.
    # P2-M5 (review C3) — loyalty redemption applied as a flat discount off the
    # VAT-inclusive gross (10 pts = 1 currency unit). Requires a customer; cannot
    # exceed the sale. The points are consumed after the invoice flushes (below),
    # atomically with the sale.
    loyalty_discount = Decimal("0.00")
    if redeem_points > 0:
        if customer_id is None:
            raise ApiError(
                ErrorCode.VALIDATION_FAILED, 422, message="Redemption requires a customer."
            )
        loyalty_discount = customer_service.discount_for_points(redeem_points)
        if loyalty_discount > gross_total:
            raise ApiError(
                ErrorCode.VALIDATION_FAILED, 422, message="Redemption exceeds the sale total."
            )
    # Two ways to concede a manual discount, kept from the two lineages:
    #
    # * discount_percent (WAVE 2 / D-05) — the caller's own authority (a manager,
    #   or a pharmacist within the branch ceiling) or a single-use manager
    #   approval bound to this exact percent.
    # * manual_discount (Wave 1) — an exact amount, allowed only to an account
    #   holding the sales.discount grant and only inside the branch's
    #   max_discount_percent cap.
    #
    # They are alternatives, never both: each is a complete statement of the same
    # concession, and accepting two would let a caller stack two different limits.
    if manual_percent is not None and manual_discount is not None:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED,
            422,
            message="Send either discount_percent or manual_discount, not both.",
        )
    # `discount_amount` stays the TOTAL discount (loyalty + manual) so returns'
    # paid-ratio and the high_discount alert keep working.
    manual_amount = Decimal("0.00")
    discount_approver_id: uuid.UUID | None = None
    approval_row = None
    cap_percent = Decimal("0.00")
    allowed: Decimal | None = None
    if manual_percent is not None:
        manual_amount = discount_service.amount_for(gross_total, manual_percent)
        if await discount_service.has_own_authority(session, cashier, branch_id, manual_percent):
            discount_approver_id = cashier.id
        else:
            approval_row = await discount_service.lock_valid_approval(
                session,
                raw_token=discount_approval_token,
                requester=cashier,
                branch_id=branch_id,
                percent=manual_percent,
            )
            discount_approver_id = approval_row.approved_by
        if loyalty_discount + manual_amount > gross_total:
            raise ApiError(
                ErrorCode.VALIDATION_FAILED, 422, message="Discounts exceed the sale total."
            )
    elif manual_discount is not None:
        # A cashier-granted discount, capped by the branch's policy. The cap is a
        # percentage of the pre-discount gross; a branch with no settings row (or
        # the schema default of 0) allows none, which is the safe default rather
        # than an open door.
        from pharmaos_api.services.config_service import get_settings as get_branch_settings

        manual_amount = manual_discount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if manual_amount > 0:
            # Two independent gates, both required: WHO may concede (the
            # sales.discount grant, from the permission matrix seeded out of
            # packages/shared/permissions.ts) and HOW MUCH this branch allows (the
            # cap below). A cashier holds neither by default, and a custom role
            # that is granted the permission still cannot exceed the branch cap.
            #
            # The permission is checked FIRST, before any amount validation: with
            # the total check ahead of it, an unprivileged caller could
            # binary-search a sale's gross from which error came back (422 above
            # the total, 403 below it). The refusal an unprivileged caller gets
            # must not depend on the amount at all.
            from pharmaos_api.deps import user_has_permission

            if not await user_has_permission(session, cashier, "sales.discount"):
                raise ApiError(
                    ErrorCode.PERMISSION_DENIED,
                    403,
                    message="This account may not grant a manual discount.",
                )
            if manual_amount > gross_total:
                raise ApiError(
                    ErrorCode.VALIDATION_FAILED, 422, message="Discount exceeds the sale total."
                )
            branch_settings = await get_branch_settings(session, branch_id)
            cap_percent = (
                Decimal(branch_settings.max_discount_percent)
                if branch_settings is not None
                else Decimal("0.00")
            )
            allowed = (gross_total * cap_percent / Decimal("100")).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            if manual_amount > allowed:
                raise ApiError(
                    ErrorCode.DISCOUNT_LIMIT_EXCEEDED,
                    422,
                    message=(
                        f"Discount {manual_amount} exceeds the branch limit of "
                        f"{cap_percent}% ({allowed} on this sale)."
                    ),
                    details=[
                        {
                            "max_discount_percent": str(cap_percent),
                            "max_discount_amount": str(allowed),
                        }
                    ],
                )
            # An amount concession is authorised by the account that granted it,
            # so the invoice records that account the same way the percent path
            # records its approver.
            discount_approver_id = cashier.id

    # What the customer gets off, and what the tax is due on. VAT is charged on
    # the consideration actually received, so a discount granted at the moment of
    # sale shrinks the taxable base; the switch above decides whether the loyalty
    # redemption does too.
    discount_amount = loyalty_discount + manual_amount
    vat_reducing_discount = manual_amount + (
        loyalty_discount if LOYALTY_REDEMPTION_IS_A_DISCOUNT else Decimal("0.00")
    )
    total = (gross_total - discount_amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    # Allocate the discount across the lines and recompute each line's VAT from
    # its own rate, so the per-line snapshots (what the VAT return and the
    # e-receipt report) sum to the invoice and subtotal + tax == total.
    if vat_reducing_discount > 0:
        _apply_discount_to_items(pending_items, vat_reducing_discount)
        tax_amount = sum((item.tax_amount for item in pending_items), Decimal("0.00"))
        net_subtotal = (gross_total - vat_reducing_discount - tax_amount).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
    else:
        tax_amount = tax_total
        net_subtotal = (gross_total - tax_total).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    # The price that was on the screen when the cashier took the money. Without
    # this a price that moved under a full cart posts silently (the request
    # carries no prices, the server prices at submit) and the gap only surfaces
    # at the drawer count. Refusing is better than warning: the cashier has
    # already taken the cash, so the sale must not post at a different total than
    # the customer was told. 409 lets the client re-price and re-confirm.
    if expected_total is not None:
        shown_total = expected_total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if shown_total != total:
            raise ApiError(
                ErrorCode.SYNC_CONFLICT,
                409,
                message="The total changed since the cart was priced - re-check it.",
                details=[{"expected_total": str(shown_total), "server_total": str(total)}],
            )

    # M10 — customer cash carry-through (validated against the AUTHORITATIVE total).
    # WAVE 2: normalise to payment lines. A legacy single-method sale is one line
    # for the whole total; split tender is validated against the same total.
    if exchange_credit_available is not None:
        # WAVE 2 / B19 — the exchange tender comes first and is capped at the
        # sale total; the caller's lines only have to cover what is left.
        available = Decimal(exchange_credit_available).quantize(_CENT, rounding=ROUND_HALF_UP)
        if available <= 0:
            raise ApiError(ErrorCode.EXCHANGE_EMPTY, 422)
        applied = min(available, total).quantize(_CENT, rounding=ROUND_HALF_UP)
        remainder = (total - applied).quantize(_CENT, rounding=ROUND_HALF_UP)
        if remainder > 0:
            if not payments:
                raise ApiError(ErrorCode.EXCHANGE_DIFFERENCE_UNSETTLED, 422)
            payment_lines = _validate_payment_lines(payments, remainder)
        else:
            if payments:
                raise ApiError(
                    ErrorCode.EXCHANGE_DIFFERENCE_UNSETTLED,
                    422,
                    message="The trade-in covers the whole sale; nothing is left to pay.",
                )
            payment_lines = []
        payment_lines = [
            ResolvedPayment(method=EXCHANGE_PAYMENT_METHOD, amount=applied)
        ] + payment_lines
        stored_method = payment_lines[0].method if len(payment_lines) == 1 else MIXED_PAYMENT_METHOD
    elif payments is not None:
        payment_lines = _validate_payment_lines(payments, total)
        stored_method = payment_lines[0].method if len(payment_lines) == 1 else MIXED_PAYMENT_METHOD
    else:
        if payment_method not in LEGACY_PAYMENT_METHODS:
            raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Invalid payment method.")
        payment_lines = [ResolvedPayment(method=payment_method, amount=total)]
        stored_method = payment_method
    cash_due = sum((p.amount for p in payment_lines if p.method == "cash"), Decimal("0.00"))

    tendered_amount: Decimal | None = None
    change_amount: Decimal | None = None
    if tendered is not None:
        if cash_due <= 0:
            raise ApiError(
                ErrorCode.VALIDATION_FAILED, 422, message="Tendered applies to cash sales only."
            )
        tendered_amount = tendered.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        # Change is owed on the CASH portion only (a card tender is exact).
        if tendered_amount < cash_due:
            raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Tendered is below the total.")
        change_amount = (tendered_amount - cash_due).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )

    # M10 — attach the seller's open drawer session (if any) for the Z-report.
    open_session = await cashier_service.get_open_session(
        session, branch_id=branch_id, cashier_id=cashier.id
    )

    invoice = Invoice(
        branch_id=branch_id,
        invoice_number=await _next_invoice_number(session, branch_id),
        invoice_type="retail",
        status="completed",
        currency_code=branch.currency_code,
        subtotal=net_subtotal,
        discount_amount=discount_amount,
        manual_discount_percent=manual_percent,
        discount_approved_by=discount_approver_id,
        tax_amount=tax_amount,
        total=total,
        payment_method=stored_method,
        cash_session_id=open_session.id if open_session is not None else None,
        tendered_amount=tendered_amount,
        change_amount=change_amount,
        created_by=cashier.id,
        idempotency_key=idempotency_key,
        idempotency_fingerprint=fingerprint if idempotency_key is not None else None,
    )
    session.add(invoice)
    try:
        await session.flush()
    except IntegrityError as exc:
        # UNIQUE(branch_id, invoice_number) backstop fired (rare on a single
        # device). The rollback discards EVERYTHING (atomicity) — the client
        # simply re-submits the sale.
        await session.rollback()
        raise ApiError(
            ErrorCode.SYNC_CONFLICT, 409, message="Invoice number collision — retry the sale."
        ) from exc

    if approval_row is not None:
        discount_service.mark_consumed(approval_row, invoice.id)
    for item in pending_items:
        item.invoice_id = invoice.id
    for movement in pending_movements:
        movement.reference_id = invoice.id
    session.add_all(pending_items)
    session.add_all(pending_movements)

    # DDI-M5: recompute authoritative check_hash inside create_sale transaction and
    # atomically consume the single-use ack token when alerts exist or token is supplied.
    ddi_med_ids = list(dict.fromkeys(uuid.UUID(m) for m, _, _ in resolved_basket_items))
    reviewed_mappings = await ddi_service.load_reviewed_medication_ingredients(session, ddi_med_ids)
    ddi_ingredients: list[str] = []
    unmapped_meds: list[str] = []
    for med_uuid in ddi_med_ids:
        mapped = reviewed_mappings.get(med_uuid)
        if mapped:
            ddi_ingredients.extend(mapped)
        else:
            unmapped_meds.append(str(med_uuid))
    ddi_settings = get_app_settings()
    ddi_result = ddi_service.check_basket(
        ddi_settings.ddi_dataset_dir or None,
        medication_ids=unmapped_meds,
        ingredient_ids=ddi_ingredients,
        source_medication_ids=[str(m) for m in ddi_med_ids],
        allow_test_warnings=False,
        branch_id=branch_id,
        basket_items=resolved_basket_items,
    )
    await ddi_service.verify_and_consume_ack_in_sale(
        session,
        raw_token=ddi_ack_token,
        invoice_id=invoice.id,
        branch_id=branch_id,
        cashier_id=cashier.id,
        computed_check_hash=ddi_result.get("check_hash") or "",
        alerts=ddi_result.get("alerts") or [],
        dataset_version=ddi_result.get("dataset_version"),
    )

    # P2-M8 — the controlled-substance register needs the FLUSHED invoice_item
    # ids (server-generated UUIDs), so flush now before writing log rows.
    if pending_controlled:
        await session.flush()
        for item, rx_id in pending_controlled:
            await controlled_substance_service.record_dispense(
                session,
                actor=cashier,
                branch_id=branch_id,
                medication_id=item.medication_id,
                batch_id=item.batch_id,
                invoice_id=invoice.id,
                invoice_item_id=item.id,
                quantity_dispensed=item.qty_smallest,
                prescription_id=rx_id,
            )

    # P2-M3: link scanned 2D pack serials to this invoice (dispensed) — atomic
    # with the sale, so an unknown/already-dispensed serial rolls it ALL back.
    # C1: each serial must belong to a batch this sale actually decremented.
    if serials:
        dispensed_batch_ids = {item.batch_id for item in pending_items}
        await pack_serial_service.link_dispensed(
            session,
            actor=cashier,
            branch_id=branch_id,
            invoice_id=invoice.id,
            serials=serials,
            dispensed_batch_ids=dispensed_batch_ids,
        )

    # P2-M5: attach the customer, redeem points (if any) as the discount, then
    # accrue on the amount actually paid — all atomic with the sale (an unknown/
    # inactive customer or insufficient balance rolls the whole sale back).
    # Redeem BEFORE accrue so the balance moves down then up on the one row.
    if customer_id is not None:
        if redeem_points > 0:
            await customer_service.redeem_for_sale(
                session,
                cashier=cashier,
                customer_id=customer_id,
                points=redeem_points,
                invoice_id=invoice.id,
            )
        await customer_service.accrue_for_sale(
            session,
            cashier=cashier,
            customer_id=customer_id,
            invoice_id=invoice.id,
            total=total,
        )
        invoice.customer_id = customer_id

    # P2-M7: record the receipt in the money ledger (+total), atomic with the sale.
    for tender in payment_lines:
        if tender.method == "credit":
            # Debt on the customer's account: validates customer + limit under a
            # row lock, appends the ledger entry and audits — atomic with the sale.
            await receivables_service.book_credit_sale(
                session,
                actor=cashier,
                customer_id=customer_id,
                branch_id=branch_id,
                invoice=invoice,
                amount=tender.amount,
            )
        if tender.method == "store_credit":
            await store_credit_service.spend_on_sale(
                session,
                actor=cashier,
                customer_id=customer_id,
                branch_id=branch_id,
                invoice=invoice,
                amount=tender.amount,
            )
        await payment_service.record(
            session,
            actor=cashier,
            branch_id=branch_id,
            amount=tender.amount,
            method=tender.method,
            invoice_id=invoice.id,
            cash_session_id=invoice.cash_session_id,
        )

    # P2-M10: outbox-enqueue an ETA e-receipt (only for an ETA-e-receipt branch),
    # atomic with the sale — a local insert, never a network call, so the sale
    # never blocks on connectivity. The worker submits it later (drain).
    await ereceipt_service.enqueue_for_invoice(
        session,
        invoice=invoice,
        einvoice_system=tax_profile.einvoice_system if tax_profile else None,
    )

    # Audit the sale IN THE SAME transaction (CLAUDE.md: audit from the first
    # write). If the commit fails, the audit entry rolls back with the sale.
    await audit_service.record(
        session,
        AuditAction.INVOICE_CREATED,
        actor=cashier,
        branch_id=branch_id,
        entity_type="invoice",
        entity_id=invoice.id,
        metadata={
            "invoice_number": invoice.invoice_number,
            "total": str(invoice.total),
            "currency_code": invoice.currency_code,
            "line_count": len(pending_items),
        },
    )
    # Any concession is an audited operation (CLAUDE.md AUDITED_OPERATIONS:
    # invoice.discount_applied), and the entry must say WHICH concession it was:
    # a cashier's manual discount is not loyalty points, and a reviewer reading
    # the trail has to be able to tell them apart without re-deriving the invoice.
    if discount_amount > 0:
        # One string per path, and it is the contract the shipping lineage
        # already writes: any manual concession (a percent with its approval, or
        # an exact amount inside the branch cap) is "manual_discount"; loyalty
        # alone is "loyalty"; both together is "loyalty_and_manual".
        if manual_amount > 0 and loyalty_discount > 0:
            discount_source = "loyalty_and_manual"
        elif manual_amount > 0:
            discount_source = "manual_discount"
        else:
            discount_source = "loyalty"
        discount_meta: dict[str, object] = {
            "invoice_number": invoice.invoice_number,
            "discount_amount": str(discount_amount),
            "source": discount_source,
            "manual_discount": str(manual_amount),
            "loyalty_discount": str(loyalty_discount),
            "points_redeemed": redeem_points,
        }
        if manual_percent is not None:
            # WAVE 2 / D-05: the exact percent, who authorised it, and whether it
            # stood on the caller's own authority or on a manager's single-use
            # approval (both are what a reviewer needs to judge the concession).
            discount_meta["manual_percent"] = str(manual_percent)
            discount_meta["manual_amount"] = str(manual_amount)
            discount_meta["approved_by"] = str(discount_approver_id)
            discount_meta["self_authorised"] = approval_row is None
        elif manual_amount > 0:
            # The exact-amount path writes the same audit fields the percent
            # path writes (how much, who, on whose authority) plus the policy it
            # was measured against at the moment it was granted, since the cap
            # can change later and the entry must not move. An amount concession
            # stands on the caller's own authority once it clears the
            # sales.discount grant and the branch cap.
            discount_meta["manual_amount"] = str(manual_amount)
            discount_meta["approved_by"] = str(discount_approver_id)
            discount_meta["self_authorised"] = True
            discount_meta["max_discount_percent"] = str(cap_percent)
            discount_meta["max_discount_amount"] = str(allowed)
        await audit_service.record(
            session,
            AuditAction.INVOICE_DISCOUNT_APPLIED,
            actor=cashier,
            branch_id=branch_id,
            entity_type="invoice",
            entity_id=invoice.id,
            metadata=discount_meta,
        )

    if commit:
        await session.commit()  # ONE atomic unit: batches + movements + invoice + items + audit
        await session.refresh(invoice)
    else:
        # The exchange flow owns the transaction: flush so every id exists, let it
        # write its own rows, and it commits (or rolls the whole thing back).
        await session.flush()
    return invoice
