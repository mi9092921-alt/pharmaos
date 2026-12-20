"""Slice A of the legal-receipt wave: the pure decisions.

No database here. These are the choices that decide what leaves the counter:
which item code a line names, which QR the printed receipt carries, and what the
paper says while the authority has not answered yet. A wrong answer prints the
wrong thing on a receipt a customer keeps, so they are tested directly.
"""

import datetime as dt
import uuid
from decimal import Decimal

from pharmaos_api.printing import escpos
from pharmaos_api.services import receipt_service
from pharmaos_api.services.compliance import ereceipt_service

CREATED_AT = dt.datetime(2026, 12, 10, 10, 30, tzinfo=dt.UTC)


# --- the payload ------------------------------------------------------------


def test_the_payload_shape_is_versioned() -> None:
    assert ereceipt_service.PAYLOAD_SCHEMA_VERSION == 2
    assert ereceipt_service.DOCUMENT_TYPES == ("receipt", "credit_note")


def test_the_item_code_prefers_the_gtin() -> None:
    code = ereceipt_service._item_code(
        gtin="06220123456789",
        barcodes=[("6221234567890", "EAN13")],
        medication_id=uuid.uuid4(),
    )
    assert code == ("06220123456789", "GS1")


def test_the_item_code_falls_back_to_the_pack_barcode() -> None:
    assert ereceipt_service._item_code(
        gtin=None, barcodes=[("6221234567890", "EAN13")], medication_id=uuid.uuid4()
    ) == ("6221234567890", "EAN13")
    assert ereceipt_service._item_code(
        gtin=None, barcodes=[("0106221234567890", "GS1_DATAMATRIX")], medication_id=uuid.uuid4()
    ) == ("0106221234567890", "GS1")


def test_the_item_code_labels_an_internal_id_as_internal() -> None:
    """No GTIN and no barcode: the line says INTERNAL, so a reviewer can see
    which lines still need an EGS code instead of mistaking an id for one."""
    medication_id = uuid.uuid4()
    code, code_type = ereceipt_service._item_code(
        gtin=None, barcodes=[], medication_id=medication_id
    )
    assert code == str(medication_id)
    assert code_type == ereceipt_service.CODE_INTERNAL


def test_line_amounts_stay_strings() -> None:
    line = ereceipt_service._line(
        item_code=("6221234567890", "EAN13"),
        description="صنف",
        unit="علبة",
        unit_level=1,
        quantity=Decimal("2.000"),
        unit_price=Decimal("57.00"),
        tax_rate=Decimal("14.00"),
        tax_amount=Decimal("14.00"),
        line_total=Decimal("114.00"),
    )
    assert line["item_code"] == "6221234567890"
    assert line["code_type"] == "EAN13"
    assert line["unit"] == "علبة"
    assert line["quantity"] == "2.000"
    assert line["line_total"] == "114.00"
    # Money is text: a float here would round a receipt.
    assert isinstance(line["line_total"], str)


# --- what the printed receipt carries ---------------------------------------


def _state(**overrides: object) -> dict[str, object]:
    state: dict[str, object] = {
        "status": "accepted",
        "eta_uuid": "0f4c2b9e-1111-2222-3333-444455556666",
        "qr_data": "https://eta.gov.eg/receipts/0f4c2b9e",
        "accepted": True,
        "submission_attempts": 1,
    }
    state.update(overrides)
    return state


def test_an_accepted_receipt_prints_the_authority_qr_and_uuid() -> None:
    qr, eta_uuid, state = receipt_service.select_receipt_qr(
        show_qr_code=False,  # the authority QR is not the shop's optional QR
        invoice_number="INV-1",
        total=Decimal("114.00"),
        currency_code="EGP",
        created_at=CREATED_AT,
        state=_state(),
    )
    assert qr == "https://eta.gov.eg/receipts/0f4c2b9e"
    assert eta_uuid == "0f4c2b9e-1111-2222-3333-444455556666"
    assert state == "accepted"


def test_a_pending_receipt_prints_the_local_reference_and_no_uuid() -> None:
    qr, eta_uuid, state = receipt_service.select_receipt_qr(
        show_qr_code=True,
        invoice_number="INV-1",
        total=Decimal("114.00"),
        currency_code="EGP",
        created_at=CREATED_AT,
        state=_state(status="pending", accepted=False, eta_uuid=None, qr_data=None),
    )
    assert qr is not None and qr.startswith("PHARMAOS|INV-1|114.00")
    assert eta_uuid is None
    assert state == "pending"


def test_a_failed_receipt_says_failed() -> None:
    qr, eta_uuid, state = receipt_service.select_receipt_qr(
        show_qr_code=True,
        invoice_number="INV-1",
        total=Decimal("114.00"),
        currency_code="EGP",
        created_at=CREATED_AT,
        state=_state(status="failed", accepted=False, eta_uuid=None, qr_data=None),
    )
    assert qr is not None and qr.startswith("PHARMAOS|")
    assert eta_uuid is None
    assert state == "failed"


def test_a_branch_without_the_eta_system_prints_nothing_extra() -> None:
    qr, eta_uuid, state = receipt_service.select_receipt_qr(
        show_qr_code=False,
        invoice_number="INV-1",
        total=Decimal("114.00"),
        currency_code="EGP",
        created_at=CREATED_AT,
        state=None,
    )
    assert (qr, eta_uuid, state) == (None, None, None)


# --- the bytes that reach the printer ---------------------------------------


def _receipt(**overrides: object) -> escpos.ReceiptData:
    base: dict[str, object] = {
        "pharmacy_name": "صيدلية",
        "branch_name": "فرع",
        "invoice_number": "INV-1",
        "created_at_display": "2026-12-10 10:30",
        "lines": [],
        "subtotal": Decimal("100.00"),
        "discount": Decimal("0.00"),
        "total": Decimal("114.00"),
        "currency_symbol": "ج.م",
        "thank_you_message": "شكرًا",
    }
    base.update(overrides)
    return escpos.ReceiptData(**base)  # type: ignore[arg-type]


def test_the_printed_receipt_carries_the_uuid_when_accepted() -> None:
    rendered = escpos.render_receipt(
        _receipt(eta_uuid="0f4c2b9e-1111-2222-3333-444455556666"), open_drawer=False
    )
    assert b"0f4c2b9e-1111-2222-3333-444455556666" in rendered.payload
    assert any("الرقم الضريبي للإيصال" in line.text for line in rendered.lines)


def test_the_printed_receipt_says_it_was_not_sent_yet() -> None:
    rendered = escpos.render_receipt(
        _receipt(ereceipt_note="الإيصال الإلكتروني لم يُرسل بعد"), open_drawer=False
    )
    printed = "\n".join(line.text for line in rendered.lines)
    assert "لم يُرسل بعد" in printed
    # No UUID label on a receipt that has no UUID.
    assert "الرقم الضريبي للإيصال" not in printed


def test_a_plain_receipt_gains_no_eta_lines() -> None:
    rendered = escpos.render_receipt(_receipt(), open_drawer=False)
    assert all("الرقم الضريبي للإيصال" not in line.text for line in rendered.lines)
