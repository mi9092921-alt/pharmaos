"""ETA e-receipt outbox service (P2-M10, slice A of the legal-receipt wave).

`enqueue_for_invoice` runs INSIDE the sale transaction (no network, no commit) so
the sale never blocks; `enqueue_for_return` does the same inside the return
transaction. A worker (drain, triggered on demand / CLI / the scheduled task)
builds the document, signs + submits it through the ETA port/adapter (local
simulator by default), and records the returned UUID + QR. Submission is audited
(`ereceipt.submitted` on success; `ereceipt.failed` independently on failure).

Two document types share this queue:
  * `receipt`     — a sale. One row per invoice.
  * `credit_note` — a return, against the ORIGINAL invoice, carrying that
                    receipt's ETA UUID when it has one. One row per return.

Payload shapes are versioned (`payload_version`): 1 is the original sale-only
document (description/quantity/price/tax, no item code), 2 adds the document
type and the per-line item code the authority's receipt schema needs. A queued
row keeps the version it was built with, so an old row is still readable.
"""

import datetime as dt
import logging
import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.audit import AuditAction
from pharmaos_api.models import (
    EReceiptQueue,
    Invoice,
    InvoiceItem,
    Medication,
    MedicationBarcode,
    MedicationPackaging,
    Return,
    ReturnItem,
    Settings,
    User,
)
from pharmaos_api.services import audit_service
from pharmaos_api.services.compliance import eta_adapter, fail_closed

logger = logging.getLogger(__name__)

ETA_SYSTEM = "eta_ereceipt"
MAX_PAGE_SIZE = 100

#: Payload shape this build writes. Bump when the document changes shape, and
#: keep the reader tolerant: a row carries the version it was built with.
PAYLOAD_SCHEMA_VERSION = 2

DOCUMENT_RECEIPT = "receipt"
DOCUMENT_CREDIT_NOTE = "credit_note"
DOCUMENT_TYPES = (DOCUMENT_RECEIPT, DOCUMENT_CREDIT_NOTE)

#: Code types the payload may name for a line. GS1 is the pack's GTIN (what the
#: authority wants); the barcode types are what the pack actually carries; the
#: internal code is the last resort when the catalog has neither, and it is
#: labelled as such so a reviewer can see which lines still need an EGS code.
CODE_GS1 = "GS1"
CODE_INTERNAL = "INTERNAL"

_TERMINAL = ("accepted", "rejected")
_NEEDS_WORK = ("pending", "building", "signed", "submitting", "submitted", "failed")


def _item_code(
    *,
    gtin: str | None,
    barcodes: list[tuple[str, str]],
    medication_id: uuid.UUID,
) -> tuple[str, str]:
    """The line's item code and the type we are naming it by.

    Precedence: the product's GTIN (a GS1 code, what the authority's schema
    expects) -> a barcode recorded for the pack (its own type) -> the internal
    id, explicitly labelled INTERNAL so nobody mistakes it for a registered code.
    """
    if gtin:
        return gtin, CODE_GS1
    for barcode, barcode_type in barcodes:
        if barcode:
            return barcode, (CODE_GS1 if barcode_type == "GS1_DATAMATRIX" else barcode_type)
    return str(medication_id), CODE_INTERNAL


async def _barcodes_for(
    session: AsyncSession, medication_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[tuple[str, str]]]:
    """Every recorded barcode per medication, primary first."""
    if not medication_ids:
        return {}
    rows = (
        await session.execute(
            select(
                MedicationBarcode.medication_id,
                MedicationBarcode.barcode,
                MedicationBarcode.barcode_type,
            )
            .where(
                MedicationBarcode.medication_id.in_(medication_ids),
                MedicationBarcode.is_deleted.is_(False),
            )
            .order_by(MedicationBarcode.is_primary.desc(), MedicationBarcode.created_at)
        )
    ).all()
    out: dict[uuid.UUID, list[tuple[str, str]]] = {}
    for medication_id, barcode, barcode_type in rows:
        out.setdefault(medication_id, []).append((str(barcode), str(barcode_type)))
    return out


def _line(
    *,
    item_code: tuple[str, str],
    description: str,
    unit: str,
    unit_level: int,
    quantity: object,
    unit_price: object,
    tax_rate: object,
    tax_amount: object,
    line_total: object,
) -> dict[str, object]:
    """One document line. Amounts stay strings: they are money, not floats."""
    code, code_type = item_code
    return {
        "item_code": code,
        "code_type": code_type,
        "description": description,
        "unit": unit,
        "unit_level": unit_level,
        "quantity": str(quantity),
        "unit_price": str(unit_price),
        "tax_rate": str(tax_rate),
        "tax_amount": str(tax_amount),
        "line_total": str(line_total),
    }


async def _seller(session: AsyncSession, branch_id: uuid.UUID) -> dict[str, object]:
    settings = (
        await session.execute(
            select(Settings).where(Settings.branch_id == branch_id, Settings.is_deleted.is_(False))
        )
    ).scalar_one_or_none()
    return {
        "name": settings.pharmacy_name if settings else None,
        "tax_registration_no": settings.tax_registration_no if settings else None,
    }


async def enqueue_for_invoice(
    session: AsyncSession, *, invoice: Invoice, einvoice_system: str | None
) -> None:
    """Outbox-enqueue an e-receipt for a completed sale — NO commit (atomic with
    the sale). Only when the branch's tax profile uses the ETA e-receipt system;
    otherwise a no-op. The UNIQUE(invoice_id) guard makes a re-enqueue harmless."""
    if einvoice_system != ETA_SYSTEM:
        return
    session.add(
        EReceiptQueue(
            branch_id=invoice.branch_id,
            invoice_id=invoice.id,
            document_type=DOCUMENT_RECEIPT,
            payload_version=PAYLOAD_SCHEMA_VERSION,
            status="pending",
            created_by=invoice.created_by,
        )
    )


async def enqueue_for_return(
    session: AsyncSession,
    *,
    credit_note: Return,
    einvoice_system: str | None,
    original_eta_uuid: str | None,
) -> None:
    """Outbox-enqueue a CREDIT NOTE for a return — NO commit (atomic with the
    return), same rules as the sale: a local insert, never a network call.

    The row repeats the original invoice id (the credit is against that sale) and
    is keyed by `return_id`, so a second partial return gets its own document.
    `original_eta_uuid` is the original receipt's ETA UUID when it has been
    accepted, and None when it has not: the payload then says so instead of
    inventing a reference.
    """
    if einvoice_system != ETA_SYSTEM:
        return
    session.add(
        EReceiptQueue(
            branch_id=credit_note.branch_id,
            invoice_id=credit_note.original_invoice_id,
            document_type=DOCUMENT_CREDIT_NOTE,
            return_id=credit_note.id,
            original_eta_uuid=original_eta_uuid,
            payload_version=PAYLOAD_SCHEMA_VERSION,
            status="pending",
            created_by=credit_note.created_by,
        )
    )


async def build_payload(session: AsyncSession, invoice: Invoice) -> dict[str, object]:
    """The ETA-style receipt document (payload version 2) from the persisted sale."""
    rows = (
        await session.execute(
            select(InvoiceItem, Medication, MedicationPackaging)
            .join(Medication, Medication.id == InvoiceItem.medication_id)
            .join(MedicationPackaging, MedicationPackaging.id == InvoiceItem.packaging_id)
            .where(InvoiceItem.invoice_id == invoice.id, InvoiceItem.is_deleted.is_(False))
            .order_by(InvoiceItem.created_at)
        )
    ).all()
    barcodes = await _barcodes_for(session, [item.medication_id for item, _, _ in rows])
    return {
        "schema_version": PAYLOAD_SCHEMA_VERSION,
        "document_type": DOCUMENT_RECEIPT,
        "invoice_id": str(invoice.id),
        "invoice_number": invoice.invoice_number,
        "issued_at": invoice.created_at.isoformat(),
        "currency_code": invoice.currency_code,
        "seller": await _seller(session, invoice.branch_id),
        "totals": {
            "net": str(invoice.subtotal),
            "tax": str(invoice.tax_amount),
            "discount": str(invoice.discount_amount),
            "total": str(invoice.total),
        },
        "lines": [
            _line(
                item_code=_item_code(
                    gtin=med.gtin,
                    barcodes=barcodes.get(item.medication_id, []),
                    medication_id=item.medication_id,
                ),
                description=med.trade_name_ar or med.trade_name,
                unit=packaging.name_ar,
                unit_level=int(packaging.level),
                quantity=item.quantity,
                unit_price=item.unit_price,
                tax_rate=item.tax_rate,
                tax_amount=item.tax_amount,
                line_total=item.line_total,
            )
            for item, med, packaging in rows
        ],
    }


async def build_credit_note_payload(
    session: AsyncSession, *, row: EReceiptQueue, credit_note: Return
) -> dict[str, object]:
    """The credit-note document for a return, referencing the original receipt."""
    original = (
        await session.execute(select(Invoice).where(Invoice.id == credit_note.original_invoice_id))
    ).scalar_one()
    rows = (
        await session.execute(
            select(ReturnItem, Medication, MedicationPackaging)
            .join(Medication, Medication.id == ReturnItem.medication_id)
            .join(MedicationPackaging, MedicationPackaging.id == ReturnItem.packaging_id)
            .where(ReturnItem.return_id == credit_note.id, ReturnItem.is_deleted.is_(False))
            .order_by(ReturnItem.created_at)
        )
    ).all()
    barcodes = await _barcodes_for(session, [item.medication_id for item, _, _ in rows])
    return {
        "schema_version": PAYLOAD_SCHEMA_VERSION,
        "document_type": DOCUMENT_CREDIT_NOTE,
        "credit_note_id": str(credit_note.id),
        "credit_note_number": credit_note.return_number,
        "issued_at": credit_note.created_at.isoformat(),
        "currency_code": credit_note.currency_code,
        "seller": await _seller(session, credit_note.branch_id),
        "original": {
            "invoice_id": str(original.id),
            "invoice_number": original.invoice_number,
            # None when the original sale was never accepted by the authority:
            # the credit note states the truth rather than a fake reference.
            "eta_uuid": row.original_eta_uuid,
        },
        "totals": {
            "net": str(credit_note.subtotal),
            "tax": str(credit_note.tax_amount),
            "total": str(credit_note.total),
        },
        "lines": [
            _line(
                item_code=_item_code(
                    gtin=med.gtin,
                    barcodes=barcodes.get(item.medication_id, []),
                    medication_id=item.medication_id,
                ),
                description=med.trade_name_ar or med.trade_name,
                unit=packaging.name_ar,
                unit_level=int(packaging.level),
                quantity=item.quantity,
                unit_price=item.unit_price,
                tax_rate=item.tax_rate,
                tax_amount=item.tax_amount,
                line_total=item.line_total,
            )
            for item, med, packaging in rows
        ],
    }


async def process_one(
    session: AsyncSession, *, row: EReceiptQueue, actor: User | None = None
) -> EReceiptQueue:
    """Build → sign → submit ONE queued document via the adapter; commits the
    row. Terminal rows are left untouched. Failure marks the row 'failed' with
    the error and audits independently (so the failure persists)."""
    if row.status in _TERMINAL:
        return row
    invoice = (
        await session.execute(select(Invoice).where(Invoice.id == row.invoice_id))
    ).scalar_one()
    adapter = eta_adapter.get_adapter()
    # Fail-closed (installer decision 8): production + simulator raises BEFORE
    # the row is touched — a scheduled drain can never mark simulated rows as
    # accepted. drain() catches this per row and leaves it pending.
    fail_closed.ensure_allowed(simulator=adapter.is_simulator)
    row.submission_attempts = row.submission_attempts + 1
    try:
        if row.document_type == DOCUMENT_CREDIT_NOTE:
            credit_note = (
                await session.execute(select(Return).where(Return.id == row.return_id))
            ).scalar_one()
            payload = await build_credit_note_payload(session, row=row, credit_note=credit_note)
        else:
            payload = await build_payload(session, invoice)
        signed = adapter.sign(payload)
        result = adapter.submit(signed_payload=signed, payload=payload)
        row.payload = payload
        row.signed_payload = signed
        row.eta_uuid = result.eta_uuid
        row.qr_data = result.qr_data
        row.submitted_at = dt.datetime.now(dt.UTC)
        row.status = "accepted" if result.accepted else "rejected"
        if result.accepted:
            row.accepted_at = dt.datetime.now(dt.UTC)
        row.last_error = None
        await audit_service.record(
            session,
            AuditAction.ERECEIPT_SUBMITTED,
            actor=actor,
            branch_id=row.branch_id,
            entity_type="ereceipt_queue",
            entity_id=row.id,
            metadata={
                "invoice_id": str(row.invoice_id),
                "document_type": row.document_type,
                "return_id": str(row.return_id) if row.return_id else None,
                "payload_version": row.payload_version,
                "eta_uuid": row.eta_uuid,
                "status": row.status,
                "simulated": adapter.is_simulator,
            },
        )
        await session.commit()
        await session.refresh(row)
        return row
    except eta_adapter.EtaAdapterError as exc:
        row.status = "failed"
        row.last_error = str(exc)
        await session.commit()
        await audit_service.record_independent(
            AuditAction.ERECEIPT_FAILED,
            actor=actor,
            branch_id=row.branch_id,
            entity_type="ereceipt_queue",
            entity_id=row.id,
            metadata={
                "invoice_id": str(row.invoice_id),
                "document_type": row.document_type,
                "error": str(exc),
            },
        )
        await session.refresh(row)
        return row


async def drain(
    session: AsyncSession, *, branch_id: uuid.UUID, actor: User | None = None, limit: int = 50
) -> dict[str, int]:
    """Process pending/failed documents for a branch (oldest first)."""
    rows = (
        (
            await session.execute(
                select(EReceiptQueue)
                .where(
                    EReceiptQueue.branch_id == branch_id,
                    EReceiptQueue.status.in_(_NEEDS_WORK),
                    EReceiptQueue.is_deleted.is_(False),
                )
                .order_by(EReceiptQueue.created_at)
                .limit(min(max(limit, 1), MAX_PAGE_SIZE))
            )
        )
        .scalars()
        .all()
    )
    accepted = failed = skipped = 0
    for row in rows:
        try:
            processed = await process_one(session, row=row, actor=actor)
        except fail_closed.ComplianceFailClosedError:
            skipped += 1
            continue
        if processed.status == "accepted":
            accepted += 1
        elif processed.status in ("failed", "rejected"):
            failed += 1
    if skipped:
        logger.warning(
            "fail-closed: %d e-receipt(s) left untouched — production is not "
            "configured with real ETA credentials",
            skipped,
        )
    return {
        "processed": len(rows),
        "accepted": accepted,
        "failed": failed,
        "skipped_fail_closed": skipped,
    }


def _out(row: EReceiptQueue, invoice_number: str | None = None) -> dict[str, object]:
    return {
        "id": str(row.id),
        "invoice_id": str(row.invoice_id),
        "invoice_number": invoice_number,
        "document_type": row.document_type,
        "return_id": str(row.return_id) if row.return_id else None,
        "original_eta_uuid": row.original_eta_uuid,
        "payload_version": row.payload_version,
        "status": row.status,
        "eta_uuid": row.eta_uuid,
        "qr_data": row.qr_data,
        "submission_attempts": row.submission_attempts,
        "last_error": row.last_error,
        "submitted_at": row.submitted_at.isoformat() if row.submitted_at else None,
        "created_at": row.created_at.isoformat(),
    }


async def list_queue(
    session: AsyncSession,
    *,
    branch_id: uuid.UUID,
    status: str | None = None,
    document_type: str | None = None,
    skip: int = 0,
    limit: int = 50,
) -> tuple[list[dict[str, object]], int]:
    capped = min(max(limit, 1), MAX_PAGE_SIZE)
    conditions = [EReceiptQueue.branch_id == branch_id, EReceiptQueue.is_deleted.is_(False)]
    if status is not None:
        conditions.append(EReceiptQueue.status == status)
    if document_type is not None:
        conditions.append(EReceiptQueue.document_type == document_type)
    total = (
        await session.execute(select(func.count(EReceiptQueue.id)).where(*conditions))
    ).scalar_one()
    # Join the invoice number so the UI can show WHICH invoice each queued
    # row belongs to (answers "where are the pending e-receipts?" — the
    # queue row alone carries only an opaque invoice_id).
    pairs = (
        await session.execute(
            select(EReceiptQueue, Invoice.invoice_number)
            .join(Invoice, Invoice.id == EReceiptQueue.invoice_id)
            .where(*conditions)
            .order_by(EReceiptQueue.created_at.desc())
            .offset(max(skip, 0))
            .limit(capped)
        )
    ).all()
    return [_out(row, inv_no) for row, inv_no in pairs], int(total)


async def get_for_invoice(session: AsyncSession, invoice_id: uuid.UUID) -> dict[str, object] | None:
    """The SALE receipt of an invoice (a credit note shares the invoice_id)."""
    row = (
        await session.execute(
            select(EReceiptQueue).where(
                EReceiptQueue.invoice_id == invoice_id,
                EReceiptQueue.document_type == DOCUMENT_RECEIPT,
                EReceiptQueue.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    return _out(row) if row is not None else None


async def get_for_return(session: AsyncSession, return_id: uuid.UUID) -> dict[str, object] | None:
    row = (
        await session.execute(
            select(EReceiptQueue).where(
                EReceiptQueue.return_id == return_id,
                EReceiptQueue.document_type == DOCUMENT_CREDIT_NOTE,
                EReceiptQueue.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    return _out(row) if row is not None else None


async def receipt_state(session: AsyncSession, invoice_id: uuid.UUID) -> dict[str, object] | None:
    """What the printed receipt needs to know about the sale's e-receipt.

    Returns None when the branch is not on the ETA e-receipt system (nothing to
    say on paper), otherwise the status plus the authority UUID/QR once the
    document is accepted.
    """
    row = (
        await session.execute(
            select(EReceiptQueue).where(
                EReceiptQueue.invoice_id == invoice_id,
                EReceiptQueue.document_type == DOCUMENT_RECEIPT,
                EReceiptQueue.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    if row is None:
        return None
    return {
        "status": row.status,
        "eta_uuid": row.eta_uuid,
        "qr_data": row.qr_data,
        "accepted": row.status == "accepted",
        "submission_attempts": row.submission_attempts,
    }
