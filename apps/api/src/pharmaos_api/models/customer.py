"""Customer + loyalty models (P2-M5).

PII (national_id, insurance_number) is AES-256-GCM field-encrypted in the
service layer -> LargeBinary/BYTEA; name and phone are plaintext (the pharmacy's
primary search/lookup keys). loyalty_points is the derived balance; the
append-only loyalty_transactions ledger is the truth.
"""

import uuid
from decimal import Decimal

from sqlalchemy import BigInteger, Boolean, ForeignKey, LargeBinary, Numeric, String, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from pharmaos_api.models.base import Base, MandatoryColumnsMixin


class Customer(MandatoryColumnsMixin, Base):
    __tablename__ = "customers"

    name: Mapped[str] = mapped_column(String(160), nullable=False)
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    national_id_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    insurance_number_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    loyalty_points: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default=text("0")
    )
    notes: Mapped[str | None] = mapped_column(String, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"))
    # WAVE 2 / D-03: NULL = credit sales not allowed for this customer.
    credit_limit: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)


class CustomerBranch(MandatoryColumnsMixin, Base):
    """Branch scope for customer PII and loyalty operations.

    Customers may be shared deliberately, but only among branches that have an
    explicit membership row.  This keeps the customer master usable without
    making every customer globally readable by every branch user.
    """

    __tablename__ = "customer_branches"

    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("customers.id"), nullable=False
    )
    branch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("branches.id"), nullable=False
    )


class LoyaltyTransaction(MandatoryColumnsMixin, Base):
    __tablename__ = "loyalty_transactions"

    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("customers.id"), nullable=False
    )
    points_delta: Mapped[int] = mapped_column(BigInteger, nullable=False)
    txn_type: Mapped[str] = mapped_column(String(20), nullable=False)
    reference_type: Mapped[str | None] = mapped_column(String(30), nullable=True)
    reference_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    reason: Mapped[str | None] = mapped_column(String, nullable=True)


class CustomerLedgerEntry(MandatoryColumnsMixin, Base):
    """Append-only receivables sub-ledger (WAVE 2 / D-03). Signed amount:
    + credit_sale (debt), - collection / return_relief. The DB trigger forbids
    UPDATE/DELETE; a mistake is fixed by a compensating entry."""

    __tablename__ = "customer_ledger_entries"

    branch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("branches.id"), nullable=False
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("customers.id"), nullable=False
    )
    entry_type: Mapped[str] = mapped_column(String(20), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    invoice_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("invoices.id"), nullable=True
    )
    return_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("returns.id"), nullable=True
    )
    cash_session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("cash_sessions.id"), nullable=True
    )
    method: Mapped[str | None] = mapped_column(String(20), nullable=True)
    note: Mapped[str | None] = mapped_column(String(200), nullable=True)


class CustomerStoreCreditEntry(MandatoryColumnsMixin, Base):
    """Append-only store-credit sub-ledger (WAVE 2 / D-04). + issue (a return
    refunded as store credit), - spend (a sale tendered with it)."""

    __tablename__ = "customer_store_credit_entries"

    branch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("branches.id"), nullable=False
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("customers.id"), nullable=False
    )
    entry_type: Mapped[str] = mapped_column(String(20), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    invoice_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("invoices.id"), nullable=True
    )
    return_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("returns.id"), nullable=True
    )
