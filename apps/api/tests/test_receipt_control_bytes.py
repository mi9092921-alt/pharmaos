"""Receipt text must never become a printer command.

ESC/POS has no separation between "bytes to print" and "commands": the same
stream carries both, and a command is just a control byte in the right place.
So every text field on a receipt is a place where a control character could
turn into an instruction: the pharmacy name from settings, the branch label, an
item name, a note, the currency symbol. ``ESC @`` resets the printer,
``GS V B`` cuts the paper, ``ESC p`` kicks the cash drawer open.

These tests plant those sequences in the fields a user can actually type or
import, and pin two things:

  * the injected command does not reach the byte stream: the payload is
    byte-identical to the same receipt rendered from the text that survives
    stripping, so nothing was shifted or re-encoded on the way through;
  * ordinary receipts are untouched: Arabic text, tabs and newlines still
    render exactly as before.

What stripping does and does not do: the control byte is removed, so the
command cannot execute, but the command's printable arguments stay behind as
ordinary characters. A name of "Pharmacy" followed by the raw bytes of a cut
prints as "Pharmacy@VBp": visible debris on the paper, not an instruction.
That is deliberate: silently deleting the rest of the name would be a second
kind of surprise on a receipt.

The tests cover all three places text becomes bytes: the plain text path, the
firmware encode path (UTF-8 and Windows-1256 models), and the raster renderer
(single lines and amount rows). The printer test print is covered too, because
it prints the pharmacy's own settings to paper.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from pharmaos_api.printing.capabilities import (
    ArabicCapability,
    PrinterProfile,
    TextMode,
    encode_for_printer,
)
from pharmaos_api.printing.escpos import CUT, ReceiptData, ReceiptLine, render_receipt
from pharmaos_api.printing.raster import render_columns, render_line
from pharmaos_api.printing.sanitize import sanitize_text
from pharmaos_api.services import printer_test_service

#: A name that tries to be a printer command, carrying the real bytes of:
#: ESC @ (initialise), GS V B (cut), ESC p (drawer pulse), plus NUL padding and DEL.
HOSTILE = "Pharmacy\x1b@\x1dV\x42\x00\x1bp\x00\x19\xfa\x7f"
#: What is left of that name once the control bytes are gone: the command
#: arguments survive as ordinary characters, which the printer prints.
RESIDUE = "Pharmacy@VBp\xfa"
#: The same attack without the one byte Windows-1256 cannot encode, for the
#: firmware encode path (``\xfa`` is the drawer pulse's last argument).
HOSTILE_ENCODABLE = "Pharmacy\x1b@\x1dV\x42\x00\x1bp\x00\x19\x7f"
RESIDUE_ENCODABLE = "Pharmacy@VBp"
#: A purely ASCII name with command bytes in it. ASCII takes the plain text path
#: (``value.encode``), which is the path the original defect was found on.
ASCII_HOSTILE = "Pharmacy\x1b@\x1dV\x42\x00"
ASCII_RESIDUE = "Pharmacy@VB"

RASTER_PROFILE = PrinterProfile(
    model="unknown",
    family="generic-escpos",
    arabic=ArabicCapability.NONE,
    arabic_verified=False,
    notes="test profile: raster for Arabic",
)
UTF8_PROFILE = PrinterProfile(
    model="test-utf8",
    family="test",
    arabic=ArabicCapability.FIRMWARE_UTF8,
    arabic_verified=True,
    notes="test profile: firmware UTF-8",
)
CODEPAGE_PROFILE = PrinterProfile(
    model="test-cp1256",
    family="test",
    arabic=ArabicCapability.FIRMWARE_CODEPAGE,
    arabic_verified=True,
    notes="test profile: firmware Windows-1256",
    codepage_page=48,
)
PROFILES = (RASTER_PROFILE, UTF8_PROFILE, CODEPAGE_PROFILE)


def _strip_reference(value: str) -> str:
    """The rule, written out independently of the implementation under test."""
    return "".join(
        char for char in value if char in "\n\t" or (char >= " " and char != "\x7f")
    )


def _receipt(pharmacy_name: str, branch_name: str, item_name: str, note: str) -> ReceiptData:
    """A receipt with the hostile text where a user's own text goes."""
    return ReceiptData(
        pharmacy_name=pharmacy_name,
        branch_name=branch_name,
        invoice_number="INV-20260711-0042",
        created_at_display="2026-07-11 22:00",
        lines=[
            ReceiptLine(
                name=item_name,
                quantity=Decimal(1),
                unit_name="علبة",
                line_total=Decimal("25.00"),
            )
        ],
        subtotal=Decimal("25.00"),
        discount=Decimal("0.00"),
        total=Decimal("25.00"),
        currency_symbol="ج.م",
        thank_you_message="شكراً لتعاملكم معنا",
        extra_lines=[note],
    )


# ------------------------------ the sanitizer ------------------------------


def test_sanitize_drops_command_bytes_and_keeps_layout() -> None:
    assert sanitize_text("a\tb\nc") == "a\tb\nc"
    assert sanitize_text("Pharm\x1b@acy") == "Pharm@acy"
    assert sanitize_text(HOSTILE) == RESIDUE
    assert sanitize_text(HOSTILE) == _strip_reference(HOSTILE)
    # Arabic and ordinary punctuation are not touched.
    assert sanitize_text("صيدلية — ٥٠٠ ج.م") == "صيدلية — ٥٠٠ ج.م"


# ------------------------------ whole receipts ------------------------------


@pytest.mark.parametrize("profile", PROFILES, ids=lambda p: p.model)
def test_hostile_receipt_sends_only_the_text_that_survives(profile: PrinterProfile) -> None:
    """End to end: the payload is what the sanitized fields would have produced."""
    hostile = render_receipt(
        _receipt(HOSTILE, HOSTILE, HOSTILE, HOSTILE), open_drawer=False, printer=profile
    )
    residue = render_receipt(
        _receipt(RESIDUE, RESIDUE, RESIDUE, RESIDUE), open_drawer=False, printer=profile
    )

    assert hostile.payload == residue.payload, (
        "a receipt whose text fields carry control bytes must render exactly like the "
        "same receipt typed with those bytes removed"
    )
    # The renderer emits one initialise and one cut; the name adds none of either.
    assert hostile.payload.count(b"\x1b@") == 1
    assert hostile.payload.count(b"\x1dV") == 1


@pytest.mark.parametrize("profile", PROFILES, ids=lambda p: p.model)
def test_ascii_name_takes_the_plain_path_and_still_cannot_issue_a_command(
    profile: PrinterProfile,
) -> None:
    """The plain-text path is the one that had no filtering at all."""
    hostile = render_receipt(
        _receipt(ASCII_HOSTILE, ASCII_HOSTILE, ASCII_HOSTILE, ASCII_HOSTILE),
        open_drawer=False,
        printer=profile,
    )
    residue = render_receipt(
        _receipt(ASCII_RESIDUE, ASCII_RESIDUE, ASCII_RESIDUE, ASCII_RESIDUE),
        open_drawer=False,
        printer=profile,
    )

    assert hostile.payload == residue.payload
    assert hostile.payload.count(b"\x1b@") == 1
    assert hostile.payload.count(b"\x1dV") == 1


def test_a_name_cannot_open_the_cash_drawer() -> None:
    """A receipt printed with the drawer closed must not open it because of a name."""
    rendered = render_receipt(
        _receipt(HOSTILE, HOSTILE, HOSTILE, HOSTILE), open_drawer=False, printer=RASTER_PROFILE
    )
    assert b"\x1bp" not in rendered.payload


def test_a_name_cannot_cut_the_paper_early() -> None:
    """One cut, at the end, even when a name spells one."""
    rendered = render_receipt(
        _receipt(HOSTILE, HOSTILE, HOSTILE, HOSTILE), open_drawer=False, printer=RASTER_PROFILE
    )
    assert rendered.payload.count(b"\x1dV") == 1
    assert rendered.payload.endswith(CUT)


# ------------------------------ the firmware encode path ------------------------------


@pytest.mark.parametrize("mode", [TextMode.NATIVE_UTF8, TextMode.CODEPAGE_1256], ids=str)
def test_encode_for_printer_strips_controls(mode: TextMode) -> None:
    encoded = encode_for_printer(HOSTILE_ENCODABLE, mode, page=48)

    assert encoded == encode_for_printer(RESIDUE_ENCODABLE, mode, page=48)
    assert encoded is not None
    assert b"\x1b@" not in encoded
    assert b"\x1dV" not in encoded
    assert b"\x1bp" not in encoded


# ------------------------------ the raster path ------------------------------


def test_raster_line_drawn_from_hostile_text_matches_the_clean_line() -> None:
    """A raster line is pixels, but the text still enters the renderer."""
    hostile_bytes, hostile_missing = render_line(HOSTILE, bold=True)
    clean_bytes, clean_missing = render_line(RESIDUE, bold=True)

    assert hostile_bytes == clean_bytes
    assert hostile_missing == clean_missing


def test_raster_amount_row_drawn_from_hostile_text_matches_the_clean_row() -> None:
    """The amount row draws two strings; a hostile currency symbol is one of them."""
    hostile_bytes, hostile_missing = render_columns(HOSTILE, HOSTILE, bold=True)
    clean_bytes, clean_missing = render_columns(RESIDUE, RESIDUE, bold=True)

    assert hostile_bytes == clean_bytes
    assert hostile_missing == clean_missing


# ------------------------------ the printer test print ------------------------------


def test_printer_test_receipt_carries_no_control_bytes() -> None:
    """The setup test prints the pharmacy's own name; it must not print a command."""
    hostile = printer_test_service.build_test_receipt(
        pharmacy_name=HOSTILE, branch_name=HOSTILE
    )
    clean = printer_test_service.build_test_receipt(
        pharmacy_name=RESIDUE, branch_name=RESIDUE
    )

    assert hostile.payload == clean.payload
    assert hostile.payload.count(b"\x1b@") == 1
    assert hostile.payload.count(b"\x1dV") == 1
    assert b"\x1bp" not in hostile.payload


# ------------------------------ ordinary receipts are untouched ------------------------------


def test_newlines_and_tabs_still_reach_the_printer() -> None:
    """Multi-line notes and tabbed columns are layout, not commands."""
    assert sanitize_text("line one\nline two") == "line one\nline two"
    assert sanitize_text("col\tcol") == "col\tcol"
    receipt = _receipt("صيدلية", "فرع", "بنادول", "سطر أول\nسطر ثانٍ")
    assert render_receipt(receipt, open_drawer=False, printer=RASTER_PROFILE).payload
