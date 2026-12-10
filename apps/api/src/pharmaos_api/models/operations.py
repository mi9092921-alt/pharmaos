"""Operational table mirrors (batches / movements / invoices / items)."""

import datetime as dt
import uuid
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, Numeric, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from pharmaos_api.models.base import Base, MandatoryColumnsMixin


class MedicationBatch(MandatoryColumnsMixin, Base):
    __tablename__ = "medication_batches"

    branch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("branches.id"), nullable=False
    )
    medication_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("medications.id"), nullable=False
    )
    batch_number: Mapped[str] = mapped_column(String(50), nullable=False)
    expiry_date: Mapped[dt.date] = mapped_column(Date, nullable=False)
    quantity: Mapped[Decimal] = mapped_column(
        Numeric(12, 3), nullable=False, server_default=text("0")
    )
    purchase_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    supplier_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'active'"))
    received_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("NOW()")
    )


class StockMovement(MandatoryColumnsMixin, Base):
    __tablename__ = "stock_movements"

    branch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("branches.id"), nullable=False
    )
    batch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("medication_batches.id"), nullable=False
    )
    movement_type: Mapped[str] = mapped_column(String(30), nullable=False)
    quantity_delta: Mapped[Decimal] = mapped_column(Numeric(12, 3), nullable=False)
    reference_type: Mapped[str | None] = mapped_column(String(30), nullable=True)
    reference_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    reason: Mapped[str | None] = mapped_column(String, nullable=True)


class CashSession(MandatoryColumnsMixin, Base):
    """Cashier drawer session (P1-M10). expected/counted/discrepancy freeze at
    close — a shift's Z numbers never drift when later data changes."""

    __tablename__ = "cash_sessions"

    branch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("branches.id"), nullable=False
    )
    cashier_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(10), nullable=False, server_default=text("'open'"))
    opening_float: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, server_default=text("0")
    )
    opened_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("NOW()")
    )
    closed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    expected_cash: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    counted_cash: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    discrepancy: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    closing_notes: Mapped[str | None] = mapped_column(String, nullable=True)


class CashMovement(MandatoryColumnsMixin, Base):
    """Cash paid into (+) or out of (-) the drawer outside a sale (WAVE 2 / B-16).
    Append-only (DB trigger); corrections are compensating movements."""

    __tablename__ = "cash_movements"

    branch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("branches.id"), nullable=False
    )
    cash_session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("cash_sessions.id"), nullable=False
    )
    direction: Mapped[str] = mapped_column(String(3), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    reason_code: Mapped[str] = mapped_column(String(30), nullable=False)
    note: Mapped[str | None] = mapped_column(String(300), nullable=True)


class Invoice(MandatoryColumnsMixin, Base):
    __tablename__ = "invoices"

    branch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("branches.id"), nullable=False
    )
    invoice_number: Mapped[str] = mapped_column(String(30), nullable=False)
    invoice_type: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'retail'")
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'completed'")
    )
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    subtotal: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    discount_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, server_default=text("0")
    )
    tax_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, server_default=text("0")
    )
    total: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    payment_method: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'cash'")
    )
    # P1-M10 — session linkage + customer cash carry-through
    cash_session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("cash_sessions.id"), nullable=True
    )
    tendered_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    change_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    # P2-M5 — optional customer link (loyalty accrual + purchase history).
    customer_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("customers.id"), nullable=True
    )
    # WAVE 2 / D-05: manual discount requested (%), and the manager who approved it
    # when it exceeded the requester's own authority. discount_amount stays the total.
    manual_discount_percent: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    discount_approved_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    # F-004 — client retry key (unique per branch+cashier when set).
    idempotency_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    idempotency_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)


class InvoiceItem(MandatoryColumnsMixin, Base):
    __tablename__ = "invoice_items"

    branch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("branches.id"), nullable=False
    )
    invoice_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("invoices.id"), nullable=False
    )
    medication_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("medications.id"), nullable=False
    )
    packaging_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("medication_packaging.id"), nullable=False
    )
    batch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("medication_batches.id"), nullable=False
    )
    quantity: Mapped[Decimal] = mapped_column(Numeric(10, 3), nullable=False)
    qty_smallest: Mapped[Decimal] = mapped_column(Numeric(12, 3), nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    line_total: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    # COGS snapshot: the unit cost (per SMALLEST unit) this slice was costed at
    # when the sale was written. Reports read THIS, never the batch's current
    # purchase_price, so correcting a batch price cannot rewrite sold history.
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    # P2-M6 — per-line VAT snapshot (prices are inclusive; tax_amount is the VAT
    # extracted from line_total at tax_rate).
    tax_rate: Mapped[Decimal] = mapped_column(
        Numeric(5, 2), nullable=False, server_default=text("0")
    )
    tax_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, server_default=text("0")
    )


class PackSerial(MandatoryColumnsMixin, Base):
    """Per-pack GS1 serial (P2-M3, EDA track & trace). Captured on receive
    (in_stock), linked to an invoice on dispense. UNIQUE(gtin, serial_number)."""

    __tablename__ = "pack_serials"

    branch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("branches.id"), nullable=False
    )
    batch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("medication_batches.id"), nullable=False
    )
    serial_number: Mapped[str] = mapped_column(String(64), nullable=False)
    gtin: Mapped[str] = mapped_column(String(14), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'in_stock'")
    )
    dispensed_invoice_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("invoices.id"), nullable=True
    )
    tt_report_status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'pending'")
    )


class Return(MandatoryColumnsMixin, Base):
    """Credit note (P2-M7) — references the original invoice; the invoice itself
    is never modified (CLAUDE.md rule 14). Amounts are magnitudes (the credit)."""

    __tablename__ = "returns"

    branch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("branches.id"), nullable=False
    )
    original_invoice_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("invoices.id"), nullable=False
    )
    return_number: Mapped[str] = mapped_column(String(30), nullable=False)
    reason: Mapped[str | None] = mapped_column(String, nullable=True)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    subtotal: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    tax_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, server_default=text("0")
    )
    total: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    refund_method: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'cash'")
    )
    customer_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("customers.id"), nullable=True
    )
    cash_session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("cash_sessions.id"), nullable=True
    )
    # WAVE 2 / B19: the part of this credit note applied to a replacement sale
    # instead of being paid out. `total` stays the full credit.
    exchange_credit: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, server_default=text("0")
    )


class ReturnItem(MandatoryColumnsMixin, Base):
    __tablename__ = "return_items"

    branch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("branches.id"), nullable=False
    )
    return_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("returns.id"), nullable=False
    )
    invoice_item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("invoice_items.id"), nullable=True
    )
    medication_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("medications.id"), nullable=False
    )
    packaging_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("medication_packaging.id"), nullable=False
    )
    batch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("medication_batches.id"), nullable=False
    )
    quantity: Mapped[Decimal] = mapped_column(Numeric(10, 3), nullable=False)
    qty_smallest: Mapped[Decimal] = mapped_column(Numeric(12, 3), nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    line_total: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    # Copied from the ORIGINAL sale line's unit_cost: returned units cost exactly
    # what the sale was costed at (symmetric P&L), whatever the batch price is now.
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    tax_rate: Mapped[Decimal] = mapped_column(
        Numeric(5, 2), nullable=False, server_default=text("0")
    )
    tax_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, server_default=text("0")
    )


class Payment(MandatoryColumnsMixin, Base):
    """Signed money ledger (P2-M7): +amount for a sale receipt, -amount for a
    refund. Belongs to EITHER an invoice or a return."""

    __tablename__ = "payments"

    branch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("branches.id"), nullable=False
    )
    invoice_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("invoices.id"), nullable=True
    )
    return_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("returns.id"), nullable=True
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    method: Mapped[str] = mapped_column(String(20), nullable=False)
    cash_session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("cash_sessions.id"), nullable=True
    )
    reference: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # WAVE 2 / D-03: a customer collection (debt payment) belongs to its ledger entry.
    ledger_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("customer_ledger_entries.id"), nullable=True
    )


class Alert(MandatoryColumnsMixin, Base):
    """Smart alert state (P3-M6, CLAUDE.md ALERT_RULES / ratified D4).

    alerts = WHAT is wrong (lifecycle: active -> acknowledged -> resolved);
    notifications (P3-M7) = HOW it is delivered. One live alert per
    (branch_id, dedup_key) — the partial unique index uq_alerts_dedup_active —
    so idempotent rule evaluation never duplicates rows. System-generated rows
    carry created_by NULL."""

    __tablename__ = "alerts"

    branch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("branches.id"), nullable=False
    )
    rule_key: Mapped[str] = mapped_column(String(40), nullable=False)
    severity: Mapped[str] = mapped_column(String(10), nullable=False)
    entity_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    entity_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    message_key: Mapped[str] = mapped_column(String(60), nullable=False)
    params: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    status: Mapped[str] = mapped_column(String(15), nullable=False, server_default=text("'active'"))
    dedup_key: Mapped[str] = mapped_column(String(160), nullable=False)
    first_seen: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("NOW()")
    )
    last_seen: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("NOW()")
    )
    acknowledged_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    acknowledged_at: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class Notification(MandatoryColumnsMixin, Base):
    """Notification DELIVERY row (P3-M7, ratified D4/D5).

    Separate from alerts (STATE): an alert is "what is wrong", a notification
    is "how a human is told". in_app/desktop rows are delivered on creation
    (sent_at set); email rows queue behind a provider gateway (sent_at NULL
    until a configured provider actually sends). user_id NULL = branch
    broadcast (no user-branch membership exists to fan out per individual)."""

    __tablename__ = "notifications"

    branch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("branches.id"), nullable=False
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    channel: Mapped[str] = mapped_column(
        String(10), nullable=False, server_default=text("'in_app'")
    )
    priority: Mapped[str] = mapped_column(
        String(10), nullable=False, server_default=text("'medium'")
    )
    title_key: Mapped[str] = mapped_column(String(60), nullable=False)
    body_key: Mapped[str] = mapped_column(String(60), nullable=False)
    params: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    read_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sent_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    related_alert_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("alerts.id"), nullable=True
    )


class StocktakeSession(MandatoryColumnsMixin, Base):
    """One stocktake run (الجرد) — daily quick / weekly cycle / custom.

    Count is per BATCH: stocktake_lines snapshot the batch quantity under a
    row lock when a count is recorded, so concurrent sales never corrupt the
    diff. Approval re-locks and applies the diffs in ONE transaction via the
    shared adjustment primitive (movement_type='adjustment',
    reference_type='stocktake'); controlled diffs additionally hit
    controlled_substance_log(source='stocktake')."""

    __tablename__ = "stocktake_sessions"

    branch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("branches.id"), nullable=False
    )
    session_type: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'custom'")
    )
    scope: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    status: Mapped[str] = mapped_column(String(15), nullable=False, server_default=text("'draft'"))
    blind: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"))
    started_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    started_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    approved_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lines_expected: Mapped[int] = mapped_column(nullable=False, server_default=text("0"))
    lines_counted: Mapped[int] = mapped_column(nullable=False, server_default=text("0"))
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class StocktakeLine(MandatoryColumnsMixin, Base):
    """One counted batch. system_qty_at_count is snapshotted UNDER LOCK at
    count-record time; diff = counted_qty - system_qty_at_count. flag
    'needs_recount' marks lines whose live quantity moved against the diff at
    approval — they are skipped (no movement) instead of failing the session."""

    __tablename__ = "stocktake_lines"

    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("stocktake_sessions.id"), nullable=False
    )
    branch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("branches.id"), nullable=False
    )
    batch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("medication_batches.id"), nullable=False
    )
    medication_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("medications.id"), nullable=False
    )
    system_qty_at_count: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    counted_qty: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    diff: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    reason_code: Mapped[str | None] = mapped_column(String(30), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    counted_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    counted_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    adjustment_movement_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("stock_movements.id"), nullable=True
    )
    flag: Mapped[str | None] = mapped_column(String(20), nullable=True)


class StocktakeSettings(MandatoryColumnsMixin, Base):
    """One row per branch: stocktake cadence knobs (overdue alert window,
    blind-by-default for new sessions)."""

    __tablename__ = "stocktake_settings"

    branch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("branches.id"), primary_key=True
    )
    daily_overdue_days: Mapped[int] = mapped_column(nullable=False, server_default=text("7"))
    blind_default: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("TRUE")
    )


class ShortageItem(MandatoryColumnsMixin, Base):
    """النواقص — pharmacy (own stockouts, auto-fed from the alert engine) and
    market (customer requests the branch cannot fill). Auto-sync never
    resurrects a staff-closed item: closed rows carry suppress_auto_resync
    until stock actually arrives (recovered → cleared)."""

    __tablename__ = "shortage_items"

    branch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("branches.id"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    source: Mapped[str] = mapped_column(String(20), nullable=False)
    medication_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("medications.id"), nullable=True
    )
    name_text: Mapped[str] = mapped_column(String(255), nullable=False)
    qty_needed: Mapped[Decimal] = mapped_column(
        Numeric(12, 3), nullable=False, server_default=text("1")
    )
    status: Mapped[str] = mapped_column(String(15), nullable=False, server_default=text("'open'"))
    supplier_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("suppliers.id"), nullable=True
    )
    purchase_order_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("purchase_orders.id"), nullable=True
    )
    customer_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    customer_phone: Mapped[str | None] = mapped_column(String(30), nullable=True)
    ask_count: Mapped[int] = mapped_column(nullable=False, server_default=text("1"))
    last_asked_at: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    ordered_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    received_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_checked_at: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    suppress_auto_resync: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("FALSE")
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class DiscountApproval(MandatoryColumnsMixin, Base):
    """Single-use manager approval for a manual discount (WAVE 2 / D-05). Only the
    SHA-256 of the token is stored; bound to branch + requester + exact percent."""

    __tablename__ = "discount_approvals"

    branch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("branches.id"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    requested_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    approved_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    discount_percent: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_invoice_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("invoices.id"), nullable=True, unique=True
    )
    consumed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Exchange(MandatoryColumnsMixin, Base):
    """A return and its replacement in one movement (WAVE 2 / B19).

    `exchange_credit` is what the credit note contributed to the replacement
    (min of the two totals); `difference` is signed (positive = the customer paid
    the difference, negative = the customer was refunded it)."""

    __tablename__ = "exchanges"

    branch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("branches.id"), nullable=False
    )
    original_invoice_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("invoices.id"), nullable=False
    )
    return_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("returns.id"), nullable=False, unique=True
    )
    new_invoice_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("invoices.id"), nullable=False, unique=True
    )
    return_total: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    new_total: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    exchange_credit: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    difference: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    settlement_method: Mapped[str] = mapped_column(String(20), nullable=False)
    cash_session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("cash_sessions.id"), nullable=True
    )
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)


class ParkedSale(MandatoryColumnsMixin, Base):
    """A held cart (WAVE 2 / B18). Books nothing: no stock, no money, no invoice.

    `cart` is the POS payload verbatim; the lifecycle moves parked -> resumed,
    resumed -> parked (requeue, a claim nobody finished) or parked -> cancelled,
    and every transition is audited."""

    __tablename__ = "parked_sales"

    branch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("branches.id"), nullable=False
    )
    cash_session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("cash_sessions.id"), nullable=True
    )
    customer_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("customers.id"), nullable=True
    )
    label: Mapped[str | None] = mapped_column(String(120), nullable=True)
    cart: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False)
    line_count: Mapped[int] = mapped_column(Integer, nullable=False)
    expected_total: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    currency_code: Mapped[str | None] = mapped_column(String(3), nullable=True)
    status: Mapped[str] = mapped_column(String(10), nullable=False, server_default=text("'parked'"))
    parked_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("NOW()")
    )
    resumed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Who CLAIMED the cart at resume time (20261210000500). `updated_by` cannot
    # answer that: the completion link rewrites it.
    resumed_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    cancelled_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resumed_invoice_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("invoices.id"), nullable=True
    )
