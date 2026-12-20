"""Receipt composition (P1-M9) — one source of truth for what a receipt shows.

Loads a completed invoice with its items, aggregates FEFO batch slices back
into sold lines (the sale engine may split one cart line across batches — the
customer sees ONE line per medication+packaging), merges the branch's
invoice-template settings (M4) with safe defaults, and renders ESC/POS bytes.

Both the thermal path (POST /pos/invoices/{id}/print) and the browser-print
fallback (GET /pos/invoices/{id}/receipt) consume this module, so the two
outputs can never drift.

QR content is a structured placeholder (invoice number/total/timestamp) until
the Egyptian e-receipt integration (Phase 2) supplies the official ETA UUID —
settings.show_qr_code already controls its presence either way.
"""

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from sqlalchemy import case, select
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import (
    Branch,
    Invoice,
    InvoiceItem,
    Medication,
    MedicationPackaging,
    Payment,
)
from pharmaos_api.printing.capabilities import resolve_printer
from pharmaos_api.printing.escpos import ReceiptData, ReceiptLine, build_receipt
from pharmaos_api.services import config_service
from pharmaos_api.services.compliance import ereceipt_service

DEFAULT_THANK_YOU = "شكراً لزيارتكم — نتمنى لكم الشفاء العاجل"
_CURRENCY_SYMBOLS = {"EGP": "ج.م"}
_PAYMENT_DISPLAY = {
    "cash": "نقدي",
    "card": "بطاقة",
    "credit": "آجل",
    "store_credit": "رصيد متجر",
    "mixed": "مختلط",
}
THERMAL_PAPER = "80mm"


@dataclass(frozen=True)
class ReceiptLineOut:
    name: str
    unit_name: str
    quantity: Decimal
    unit_price: Decimal
    line_total: Decimal


@dataclass(frozen=True)
class PaymentLineOut:
    method: str
    amount: Decimal

    @property
    def display(self) -> str:
        return _PAYMENT_DISPLAY.get(self.method, self.method)


@dataclass(frozen=True)
class InvoiceReceipt:
    invoice_id: uuid.UUID
    invoice_number: str
    created_at: datetime
    payment_method: str
    currency_code: str
    subtotal: Decimal
    discount: Decimal
    tax: Decimal
    total: Decimal
    tendered: Decimal | None
    change_due: Decimal | None
    branch_name: str
    pharmacy_name: str
    address: str | None
    phone: str | None
    license_number: str | None
    tax_registration_no: str | None
    thank_you_message: str
    return_policy: str | None
    paper_size: str
    show_qr_code: bool
    show_pharmacist_signature: bool
    qr_content: str | None
    lines: list[ReceiptLineOut]
    # WAVE 2: the money ledger's tender lines for this sale (split payments).
    payment_lines: list[PaymentLineOut] = field(default_factory=list)
    # Slice A: the ETA document behind this sale. `eta_uuid`/authority QR exist
    # only once the outbox row is accepted; before that the receipt prints the
    # local reference and `ereceipt_state` says what is happening.
    eta_uuid: str | None = None
    ereceipt_state: str | None = None

    @property
    def has_cash_payment(self) -> bool:
        """The drawer opens when cash changes hands — a cash line of a split sale
        counts; a legacy invoice without ledger lines falls back to its method."""
        if self.payment_lines:
            return any(line.method == "cash" for line in self.payment_lines)
        return self.payment_method == "cash"

    @property
    def currency_symbol(self) -> str:
        return _CURRENCY_SYMBOLS.get(self.currency_code, self.currency_code)

    @property
    def payment_method_display(self) -> str:
        return _PAYMENT_DISPLAY.get(self.payment_method, self.payment_method)


async def load_payment_lines(session: AsyncSession, invoice_id: uuid.UUID) -> list[PaymentLineOut]:
    """Positive (sale) tender lines of an invoice from the payments ledger."""
    rows = (
        await session.execute(
            select(Payment.method, Payment.amount).where(
                Payment.invoice_id == invoice_id,
                Payment.is_deleted.is_(False),
                Payment.amount > 0,
            )
            # Same transaction => same created_at: show cash before card, stably.
            .order_by(
                Payment.created_at,
                case((Payment.method == "cash", 0), (Payment.method == "card", 1), else_=2),
            )
        )
    ).all()
    return [PaymentLineOut(method=str(r[0]), amount=Decimal(r[1])) for r in rows]


def select_receipt_qr(
    *,
    show_qr_code: bool,
    invoice_number: str,
    total: Decimal,
    currency_code: str,
    created_at: datetime,
    state: dict[str, object] | None,
) -> tuple[str | None, str | None, str | None]:
    """(qr_content, eta_uuid, ereceipt_state) for the printed receipt.

    Accepted: the authority's own QR and UUID, because that is what the printed
    receipt must carry. Not accepted (pending, failed, or the branch is not on
    the ETA e-receipt system): the local reference only, never a QR that looks
    like the authority's, and the state is returned so the paper can say so.
    """
    if state is not None and state.get("accepted") and state.get("qr_data"):
        uuid_value = state.get("eta_uuid")
        return (
            str(state["qr_data"]),
            str(uuid_value) if uuid_value else None,
            "accepted",
        )
    local = (
        f"PHARMAOS|{invoice_number}|{total:.2f}|{currency_code}|{created_at.isoformat()}"
        if show_qr_code
        else None
    )
    return local, None, (str(state["status"]) if state is not None else None)


async def load_invoice_receipt(session: AsyncSession, invoice_id: uuid.UUID) -> InvoiceReceipt:
    invoice = (
        await session.execute(
            select(Invoice).where(Invoice.id == invoice_id, Invoice.is_deleted.is_(False))
        )
    ).scalar_one_or_none()
    if invoice is None:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 404, message="Invoice not found.")

    branch = await session.get(Branch, invoice.branch_id)
    if branch is None:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 404, message="Branch not found.")
    settings = await config_service.get_settings(session, invoice.branch_id)

    rows = (
        await session.execute(
            select(InvoiceItem, Medication, MedicationPackaging)
            .join(Medication, Medication.id == InvoiceItem.medication_id)
            .join(MedicationPackaging, MedicationPackaging.id == InvoiceItem.packaging_id)
            .where(InvoiceItem.invoice_id == invoice.id, InvoiceItem.is_deleted.is_(False))
            .order_by(InvoiceItem.created_at)
        )
    ).all()

    # Re-aggregate FEFO slices: one printed line per (medication, packaging).
    aggregated: dict[tuple[uuid.UUID, uuid.UUID], ReceiptLineOut] = {}
    for item, medication, packaging in rows:
        key = (item.medication_id, item.packaging_id)
        existing = aggregated.get(key)
        if existing is None:
            aggregated[key] = ReceiptLineOut(
                name=medication.trade_name_ar or medication.trade_name,
                unit_name=packaging.name_ar,
                quantity=item.quantity,
                unit_price=item.unit_price,
                line_total=item.line_total,
            )
        else:
            aggregated[key] = ReceiptLineOut(
                name=existing.name,
                unit_name=existing.unit_name,
                quantity=existing.quantity + item.quantity,
                unit_price=existing.unit_price,
                line_total=existing.line_total + item.line_total,
            )

    pharmacy_name = settings.pharmacy_name if settings else branch.name
    thank_you = (settings.thank_you_message if settings else None) or DEFAULT_THANK_YOU
    show_qr = bool(settings.show_qr_code) if settings else False
    qr_content, eta_uuid, ereceipt_state = select_receipt_qr(
        show_qr_code=show_qr,
        invoice_number=invoice.invoice_number,
        total=invoice.total,
        currency_code=invoice.currency_code,
        created_at=invoice.created_at,
        state=await ereceipt_service.receipt_state(session, invoice.id),
    )

    return InvoiceReceipt(
        invoice_id=invoice.id,
        invoice_number=invoice.invoice_number,
        created_at=invoice.created_at,
        payment_method=invoice.payment_method,
        currency_code=invoice.currency_code,
        subtotal=invoice.subtotal,
        discount=invoice.discount_amount,
        tax=invoice.tax_amount,
        total=invoice.total,
        tendered=invoice.tendered_amount,
        change_due=invoice.change_amount,
        branch_name=branch.name,
        pharmacy_name=pharmacy_name,
        address=settings.address if settings else None,
        phone=settings.phone if settings else None,
        license_number=settings.license_number if settings else None,
        tax_registration_no=settings.tax_registration_no if settings else None,
        thank_you_message=thank_you,
        return_policy=settings.return_policy if settings else None,
        paper_size=settings.paper_size if settings else THERMAL_PAPER,
        show_qr_code=show_qr,
        show_pharmacist_signature=(bool(settings.show_pharmacist_signature) if settings else False),
        qr_content=qr_content,
        eta_uuid=eta_uuid,
        ereceipt_state=ereceipt_state,
        lines=list(aggregated.values()),
        payment_lines=await load_payment_lines(session, invoice.id),
    )


def to_receipt_data(receipt: InvoiceReceipt) -> ReceiptData:
    """Map the loaded invoice receipt onto the printer's data model.

    Split out from :func:`to_escpos` so tests (and any future preview) can see
    the receipt's lines without going through ESC/POS encoding — Arabic lines
    are rasterised, so their text is not in the byte stream.
    """
    return ReceiptData(
        pharmacy_name=receipt.pharmacy_name,
        branch_name=receipt.branch_name,
        invoice_number=receipt.invoice_number,
        created_at_display=receipt.created_at.strftime("%Y-%m-%d %H:%M"),
        lines=[
            ReceiptLine(
                name=line.name,
                quantity=line.quantity,
                unit_name=line.unit_name,
                line_total=line.line_total,
            )
            for line in receipt.lines
        ],
        subtotal=receipt.subtotal,
        discount=receipt.discount,
        tax=receipt.tax,
        total=receipt.total,
        currency_symbol=receipt.currency_symbol,
        thank_you_message=receipt.thank_you_message,
        address=receipt.address,
        phone=receipt.phone,
        license_number=receipt.license_number,
        tax_registration_no=receipt.tax_registration_no,
        payment_method_display=receipt.payment_method_display,
        payment_lines=(
            [(line.display, line.amount) for line in receipt.payment_lines]
            if len(receipt.payment_lines) > 1
            else []
        ),
        tendered=receipt.tendered,
        change_due=receipt.change_due,
        qr_content=receipt.qr_content,
        eta_uuid=receipt.eta_uuid,
        ereceipt_note=(
            None
            if receipt.ereceipt_state in (None, "accepted")
            else "الإيصال الإلكتروني لم يُرسل بعد — أعد طباعة الإيصال بعد الإرسال"
        ),
        show_signature=receipt.show_pharmacist_signature,
    )


def to_escpos(
    receipt: InvoiceReceipt, *, open_drawer: bool, printer_model: str | None = None
) -> bytes:
    """Render the loaded receipt to the ESC/POS byte stream (80mm thermal).

    printer_model comes from the device config (``PRINTER_MODEL``); when it is
    absent or unrecognised the Arabic text is drawn as a raster image, which is
    correct on every ESC/POS printer instead of a guess about firmware.
    """
    return build_receipt(
        to_receipt_data(receipt),
        open_drawer=open_drawer,
        printer=resolve_printer(printer_model),
    )
