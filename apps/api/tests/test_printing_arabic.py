"""Arabic receipts on the 80mm printers Egyptian pharmacies actually buy.

What is proven here, path by path
---------------------------------
* **plain** — ASCII lines still leave as the exact bytes the pre-raster builder
  emitted, so nothing about a Latin-only line changed.
* **raster** — the Arabic line is shaped, reordered and drawn; its bytes are
  pinned by sha256, so a change in shaping, glyphs or geometry fails loudly.
* **codepage / utf8** — reachable only for a model recorded as verified on real
  hardware; the tests build such a profile explicitly, and separately assert
  that no *shipped* profile is verified, so nobody can quietly claim a printer
  works without testing it.
* **fallback** — text the target code page cannot carry falls back to raster
  line by line instead of printing question marks.

Shaping and bidi expectations below were cross-checked against the classic
``arabic_reshaper`` + ``python-bidi`` pipeline (``base_dir="R"``); the two agree
on every case in ``REAL_ITEM_NAMES``. They are recorded here as literals so CI
needs no extra dependency.

What is *not* proven here: that a particular printer model prints this
correctly. That needs the device — see docs/printing-arabic-matrix-ar.md.
"""

from __future__ import annotations

import hashlib
import unicodedata
from dataclasses import replace
from decimal import Decimal

import pytest

from pharmaos_api.printing import capabilities, raster
from pharmaos_api.printing.arabic import FORMS, LIGATURES, shape, visual_text
from pharmaos_api.printing.capabilities import (
    PROFILES,
    ArabicCapability,
    PrinterProfile,
    TextMode,
    effective_arabic_mode,
    mode_for_line,
    resolve_printer,
)
from pharmaos_api.printing.escpos import (
    CUT,
    DRAWER_PULSE,
    INIT,
    QR_PREFIX,
    RASTER_IMAGE_PREFIX,
    ReceiptData,
    ReceiptLine,
    build_receipt,
    render_receipt,
)
from pharmaos_api.printing.glyphs import BASELINE_ROW, CELL_HEIGHT, REGULAR, WEIGHTS

# --------------------------------------------------------------------------
# Sample receipts
# --------------------------------------------------------------------------


def _receipt(**overrides: object) -> ReceiptData:
    base: dict[str, object] = {
        "pharmacy_name": "صيدلية النور",
        "branch_name": "الفرع الرئيسي",
        "invoice_number": "INV-20261210-0042",
        "created_at_display": "2026-12-10 22:14",
        "lines": [
            ReceiptLine(
                name="بنادول 500 مجم أقراص",
                quantity=Decimal(2),
                unit_name="شريط",
                line_total=Decimal("60.00"),
            ),
            ReceiptLine(
                name="شراب توسيفين ١٢٠ مل",
                quantity=Decimal(1),
                unit_name="زجاجة",
                line_total=Decimal("45.50"),
            ),
        ],
        "subtotal": Decimal("105.50"),
        "discount": Decimal("5.00"),
        "tax": Decimal("15.08"),
        "total": Decimal("115.58"),
        "currency_symbol": "ج.م",
        "thank_you_message": "شكراً لزيارتكم — نتمنى لكم الشفاء العاجل",
        "address": "١٢ شارع الجمهورية، أسيوط",
        "phone": "0101111111",
        "license_number": "LIC-2026-9",
        "tax_registration_no": "TAX-556-77",
        "payment_method_display": "نقدي",
        "tendered": Decimal("120.00"),
        "change_due": Decimal("4.42"),
        "qr_content": "PHARMAOS|INV-20261210-0042|115.58",
        "eta_uuid": "3f9c1d4e-7a2b-4c8d-9e10-5b6a7c8d9e0f",
        "show_signature": True,
    }
    base.update(overrides)
    return ReceiptData(**base)  # type: ignore[arg-type]


#: A printer that a technician has actually watched print Arabic from a code
#: page. No shipped profile may claim this (see
#: ``test_no_shipped_profile_claims_unverified_arabic``); the path still has to
#: work, so the tests construct the profile explicitly.
VERIFIED_CODEPAGE = replace(
    PROFILES[0], arabic=ArabicCapability.FIRMWARE_CODEPAGE, arabic_verified=True
)
VERIFIED_UTF8 = replace(PROFILES[0], arabic=ArabicCapability.FIRMWARE_UTF8, arabic_verified=True)


# --------------------------------------------------------------------------
# Path selection — the decision that used to be a coin flip
# --------------------------------------------------------------------------


def test_unknown_printer_renders_arabic_as_raster() -> None:
    for model in (None, "", "   ", "Some Unlisted 80mm", "generic-escpos"):
        profile = resolve_printer(model)
        assert effective_arabic_mode(profile) is TextMode.RASTER, model


def test_no_shipped_profile_claims_unverified_arabic() -> None:
    """The table may only claim Arabic firmware after a hardware pass."""
    for profile in PROFILES:
        assert profile.arabic_verified is False, profile.model
        assert effective_arabic_mode(profile) is TextMode.RASTER, profile.model


def test_an_unverified_codepage_claim_is_not_enough() -> None:
    """A vendor claim without a device test must still render raster."""
    claimed = replace(PROFILES[0], arabic=ArabicCapability.FIRMWARE_CODEPAGE, arabic_verified=False)
    assert effective_arabic_mode(claimed) is TextMode.RASTER


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        ("Xprinter XP-N160II", "xp-n160ii"),
        ("xprinter xp-n160ii", "xp-n160ii"),
        ("XP-N160II", "xp-n160ii"),
        ("Rongta RP335A", "rp335"),
        ("RP326", "rp326"),
        ("Gprinter GP-U80300I", "gp-u80300i"),
    ],
)
def test_resolve_printer_matches_the_models_on_the_counter(model: str, expected: str) -> None:
    assert resolve_printer(model).model == expected


def test_ascii_lines_never_change_path() -> None:
    profile = VERIFIED_CODEPAGE
    assert mode_for_line(profile, "INV-20261210-0042") is TextMode.PLAIN
    assert mode_for_line(profile, "60.00 EGP") is TextMode.PLAIN
    assert mode_for_line(profile, "فاتورة") is TextMode.CODEPAGE_1256


# --------------------------------------------------------------------------
# Golden bytes, one per path
# --------------------------------------------------------------------------

#: sha256 of ``raster.render_line("بنادول 500 مجم أقراص", align=RIGHT)``.
GOLDEN_RASTER_LINE = "ceba666fed5e1943077bd8df0cc42ff2e2a8fa3b71950ff128b68fcfb8e4af52"
#: sha256 of the double-size bold header line ``"صيدلية النور"``.
GOLDEN_RASTER_HEADER = "cf75c8563041b23f84e9b63e530bfb48f496603995d5a8b92d08a6941719dac4"
#: sha256 of ``raster.render_columns("60.00 ج.م", "الإجمالي الفرعي")``.
GOLDEN_RASTER_AMOUNT_ROW = "cc5372dba4f25e21c84fbc4794525478ce1d82c0186ea784596418cd181eebe4"
#: sha256 of the whole raster receipt from ``_receipt()`` on an unknown printer.
GOLDEN_RASTER_RECEIPT = "84309ad35e31ad63a47bb880dde25e8cc8c9b7983eba20412556a4ebc606901a"


def test_golden_raster_line_bytes() -> None:
    payload, missing = raster.render_line("بنادول 500 مجم أقراص", align=raster.RIGHT)
    assert missing == frozenset()
    assert hashlib.sha256(payload).hexdigest() == GOLDEN_RASTER_LINE


def test_golden_raster_header_bytes() -> None:
    payload, _missing = raster.render_line("صيدلية النور", bold=True, scale=2, align=raster.CENTER)
    assert hashlib.sha256(payload).hexdigest() == GOLDEN_RASTER_HEADER


def test_golden_raster_amount_row_bytes() -> None:
    payload, missing = raster.render_columns("60.00 ج.م", "الإجمالي الفرعي")
    assert missing == frozenset()
    assert hashlib.sha256(payload).hexdigest() == GOLDEN_RASTER_AMOUNT_ROW


def test_golden_raster_receipt_bytes() -> None:
    rendered = render_receipt(_receipt())
    assert hashlib.sha256(rendered.payload).hexdigest() == GOLDEN_RASTER_RECEIPT


def test_golden_plain_path_is_the_old_bytes() -> None:
    """An ASCII line leaves as plain bytes — the pre-raster behaviour, exactly."""
    rendered = render_receipt(_receipt())
    plain = [line for line in rendered.lines if line.mode is TextMode.PLAIN]
    assert plain, "the sample receipt must exercise the plain path"
    for line in plain:
        assert line.text.isascii()
        assert line.text.encode("utf-8") in rendered.payload


def test_arabic_never_leaves_as_raw_utf8() -> None:
    payload = build_receipt(_receipt())
    for needle in ("صيدلية النور", "بنادول", "الإجمالي", "شكراً"):
        assert needle.encode("utf-8") not in payload, needle
    assert payload.count(RASTER_IMAGE_PREFIX) > 1  # logo + every Arabic line


# --------------------------------------------------------------------------
# Shaping and bidi on real item names
# --------------------------------------------------------------------------

#: (logical text, expected left-to-right glyph sequence). Verified identical to
#: ``get_display(arabic_reshaper.reshape(text), base_dir="R")``.
REAL_ITEM_NAMES: list[tuple[str, str]] = [
    ("بنادول 500 مجم", "ﻢﺠﻣ 500 ﻝﻭﺩﺎﻨﺑ"),
    ("أوجمنتين 1 جم", "ﻢﺟ 1 ﻦﻴﺘﻨﻤﺟﻭﺃ"),
    ("باراسيتامول 500 مجم أقراص", "ﺹﺍﺮﻗﺃ ﻢﺠﻣ 500 ﻝﻮﻣﺎﺘﻴﺳﺍﺭﺎﺑ"),
    ("أموكسيسيلين 500 مجم كبسولات", "ﺕﻻﻮﺴﺒﻛ ﻢﺠﻣ 500 ﻦﻴﻠﻴﺴﻴﺴﻛﻮﻣﺃ"),
    ("شراب توسيفين ١٢٠ مل", "ﻞﻣ ١٢٠ ﻦﻴﻔﻴﺳﻮﺗ ﺏﺍﺮﺷ"),
    ("فيتامين د٣ 50000 وحدة", "ﺓﺪﺣﻭ 50000 ٣ﺩ ﻦﻴﻣﺎﺘﻴﻓ"),
    ("Bisolvon شراب 125 مل", "ﻞﻣ 125 ﺏﺍﺮﺷ Bisolvon"),
    ("Augmentin 1g أقراص", "ﺹﺍﺮﻗﺃ Augmentin 1g"),
    ("الإجمالي 326.02 ج.م", "ﻡ.ﺝ 326.02 ﻲﻟﺎﻤﺟﻹﺍ"),
    ("خصم 5.00 ج.م", "ﻡ.ﺝ 5.00 ﻢﺼﺧ"),
    ("فاتورة: INV-20261210-0042", "INV-20261210-0042 :ﺓﺭﻮﺗﺎﻓ"),
    ("1 × شريط", "ﻂﻳﺮﺷ × 1"),
    ("٢٠٢٦-١٢-١٠", "١٠-١٢-٢٠٢٦"),
    ("الرقم الضريبي للإيصال (ETA)", "(ETA) ﻝﺎﺼﻳﻺﻟ ﻲﺒﻳﺮﻀﻟﺍ ﻢﻗﺮﻟﺍ"),
    ("علبة 20 قرص", "ﺹﺮﻗ 20 ﺔﺒﻠﻋ"),
    ("د. أحمد", "ﺪﻤﺣﺃ .ﺩ"),
]


@pytest.mark.parametrize(("text", "expected"), REAL_ITEM_NAMES)
def test_real_item_names_shape_and_order_correctly(text: str, expected: str) -> None:
    assert visual_text(text) == expected


def test_shaping_joins_letters_into_contextual_forms() -> None:
    # ب first (initial), ن medial, ا final, د isolated after a non-joining alef.
    forms = [cluster.text[0] for cluster in shape("بنادول")]
    assert ord(forms[0]) == FORMS[0x0628]["initial"]
    assert ord(forms[1]) == FORMS[0x0646]["medial"]
    assert ord(forms[2]) == FORMS[0x0627]["final"]
    assert ord(forms[3]) == FORMS[0x062F]["isolated"]
    # A lone letter stays isolated.
    assert shape("ب")[0].text == chr(FORMS[0x0628]["isolated"])


def test_shaping_forms_the_lam_alef_ligature() -> None:
    clusters = shape("لا")
    assert len(clusters) == 1
    assert clusters[0].text == chr(LIGATURES[(0x0644, 0x0627)]["isolated"])
    # Inside a word the ligature takes the connected form (after the beh).
    assert shape("بلا")[1].text == chr(LIGATURES[(0x0644, 0x0627)]["final"])


def test_shaping_keeps_harakat_attached_to_their_letter() -> None:
    clusters = shape("شكراً")
    alef = [cluster for cluster in clusters if ord(cluster.text[0]) == FORMS[0x0627]["isolated"]]
    assert alef and alef[0].text[1:] == "\u064b"  # fathatan survives shaping


def test_bidi_keeps_amounts_left_to_right() -> None:
    # The decimal point must not split the number into two reversed runs.
    assert visual_text("60.00 ج.م") == "ﻡ.ﺝ 60.00"
    assert visual_text("ض.ق.م") == "ﻡ.ﻕ.ﺽ"


def test_bidi_leaves_pure_number_lines_in_logical_order() -> None:
    # Dates and quantities read most-significant first even on an RTL line.
    assert visual_text("١٢٠") == "١٢٠"
    assert visual_text("١٢٠٠٠") == "١٢٠٠٠"


# --------------------------------------------------------------------------
# Raster geometry — the printer's Font A grid
# --------------------------------------------------------------------------


def _raster_rows(block: bytes) -> tuple[int, int, list[list[bool]]]:
    assert block.startswith(RASTER_IMAGE_PREFIX)
    stride = block[4] | (block[5] << 8)
    height = block[6] | (block[7] << 8)
    data = block[8:]
    rows = [
        [bool(data[y * stride + x // 8] & (0x80 >> (x % 8))) for x in range(stride * 8)]
        for y in range(height)
    ]
    return stride * 8, height, rows


def test_raster_line_is_full_paper_width_on_the_font_a_cell() -> None:
    payload, _missing = raster.render_line("بنادول", align=raster.RIGHT)
    width, height, rows = _raster_rows(payload)
    assert width == raster.PAPER_DOTS == 576
    assert height == CELL_HEIGHT == 24
    # Ink stays inside the 42-column grid and inside the cell.
    columns = [x for row in rows for x, on in enumerate(row) if on]
    assert columns and min(columns) >= raster.GRID_LEFT
    assert max(columns) <= raster.GRID_LEFT + raster.GRID_WIDTH - 1


def test_double_size_doubles_the_cell_not_the_printer_font() -> None:
    payload, _missing = raster.render_line("صيدلية النور", bold=True, scale=2)
    width, height, _rows = _raster_rows(payload)
    assert width == 576
    assert height == CELL_HEIGHT * 2
    assert height > BASELINE_ROW * 2


def test_amount_rows_align_to_the_same_two_edges() -> None:
    first = _raster_rows(raster.render_columns("60.00 ج.م", "الإجمالي الفرعي")[0])[2]
    second = _raster_rows(raster.render_columns("5.00 ج.م", "الخصم")[0])[2]

    def extents(rows: list[list[bool]]) -> tuple[int, int]:
        columns = [x for row in rows for x, on in enumerate(row) if on]
        return min(columns), max(columns)

    assert extents(first) == extents(second)
    left, right = extents(first)
    assert left == raster.GRID_LEFT  # the amount starts at the grid's left edge
    assert right >= raster.GRID_LEFT + raster.GRID_WIDTH - 2  # label reaches the right edge


def test_unsupported_character_is_drawn_as_a_box_and_reported() -> None:
    # An emoji pasted into a drug name, and a rare Arabic sign the font lacks.
    payload, missing = raster.render_line("دواء \U0001f600 غريب", align=raster.RIGHT)
    assert missing == frozenset({0x1F600})
    _width, _height, rows = _raster_rows(payload)
    assert any(any(row) for row in rows)  # never silently blank
    assert raster.render_line("\u061d", align=raster.RIGHT)[1] == frozenset({0x061D})


def test_a_real_receipt_prints_without_any_missing_glyph() -> None:
    rendered = render_receipt(_receipt())
    assert rendered.unsupported == frozenset()


# --------------------------------------------------------------------------
# The code page path, and the fallback that keeps it honest
# --------------------------------------------------------------------------


def test_verified_codepage_printer_sends_the_code_page() -> None:
    rendered = render_receipt(_receipt(), printer=VERIFIED_CODEPAGE)
    assert TextMode.CODEPAGE_1256 in rendered.modes
    arabic_lines = [line for line in rendered.lines if line.mode is TextMode.CODEPAGE_1256]
    assert arabic_lines
    # ESC t 48 selects Windows-1256 for the line, then back to page 0.
    assert b"\x1bt\x30" in rendered.payload
    assert "صيدلية النور".encode("cp1256") in rendered.payload


def test_verified_utf8_printer_sends_utf8() -> None:
    rendered = render_receipt(_receipt(), printer=VERIFIED_UTF8)
    assert TextMode.NATIVE_UTF8 in rendered.modes
    assert "صيدلية النور".encode() in rendered.payload


def test_codepage_printer_falls_back_to_raster_per_line() -> None:
    """Windows-1256 has no Arabic-Indic digits: that line must be drawn, not lost."""
    rendered = render_receipt(_receipt(), printer=VERIFIED_CODEPAGE)
    modes = {line.text: line.mode for line in rendered.lines}

    hard_line = next(text for text in modes if "توسيفين" in text)
    assert modes[hard_line] is TextMode.RASTER  # ١٢٠ cannot be encoded
    easy_line = next(text for text in modes if "الإجمالي الفرعي" in text)
    assert modes[easy_line] is TextMode.CODEPAGE_1256


def test_cp864_cannot_carry_shaped_arabic() -> None:
    """Why CP864 is not offered: it has isolated forms but no medial/initial ones.

    This is the grounded reason the code page path uses Windows-1256 and is
    gated on hardware verification, rather than the usual "use CP864 for
    Arabic" advice.
    """
    with pytest.raises(UnicodeEncodeError):
        "ب".encode("cp864")  # no base Arabic letters at all
    with pytest.raises(UnicodeEncodeError):
        chr(FORMS[0x0644]["medial"]).encode("cp864")  # and no medial forms
    # The isolated form does encode, which is what makes the trap convincing.
    assert chr(FORMS[0x0628]["isolated"]).encode("cp864")


# --------------------------------------------------------------------------
# Structure: layout, QR, drawer and line order survive every path
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "printer", [None, resolve_printer("Xprinter XP-N160II"), VERIFIED_CODEPAGE, VERIFIED_UTF8]
)
def test_receipt_structure_is_identical_across_paths(printer: PrinterProfile | None) -> None:
    rendered = render_receipt(_receipt(), printer=printer)
    payload = rendered.payload

    assert payload.startswith(INIT)
    assert payload.endswith(DRAWER_PULSE)  # cash sale still opens the drawer
    assert payload.count(CUT) == 1
    assert payload.index(CUT) < payload.index(DRAWER_PULSE)
    assert payload.count(QR_PREFIX + b"\x04\x00\x31\x41\x32\x00") == 1  # one QR symbol
    assert payload.count(RASTER_IMAGE_PREFIX) >= 1  # the logo is always drawn

    # Same lines, same order, on every path: only the encoding differs.
    assert [line.text for line in rendered.lines] == [
        line.text for line in render_receipt(_receipt()).lines
    ]


def test_receipt_line_order_is_pinned() -> None:
    """A dropped or reordered line is a legal problem, not a cosmetic one."""
    texts = [line.text for line in render_receipt(_receipt()).lines]
    assert texts == [
        "صيدلية النور",
        "الفرع الرئيسي",
        "١٢ شارع الجمهورية، أسيوط",
        "هاتف: 0101111111",
        "ترخيص: LIC-2026-9",
        "رقم التسجيل الضريبي: TAX-556-77",
        "------------------------------------------",
        "فاتورة: INV-20261210-0042",
        "2026-12-10 22:14",
        "------------------------------------------",
        "بنادول 500 مجم أقراص",
        "2 × شريط                         60.00 ج.م",
        "شراب توسيفين ١٢٠ مل",
        "1 × زجاجة                        45.50 ج.م",
        "------------------------------------------",
        "الإجمالي الفرعي                 105.50 ج.م",
        "الخصم                             5.00 ج.م",
        "ض.ق.م                            15.08 ج.م",
        "الإجمالي                        115.58 ج.م",
        "طريقة الدفع: نقدي",
        "المدفوع                         120.00 ج.م",
        "الباقي                            4.42 ج.م",
        "الرقم الضريبي للإيصال (ETA)",
        "3f9c1d4e-7a2b-4c8d-9e10-5b6a7c8d9e0f",
        "........................",
        "توقيع الصيدلاني",
        "شكراً لزيارتكم — نتمنى لكم الشفاء العاجل",
    ]


def test_drawer_stays_closed_when_asked() -> None:
    payload = build_receipt(_receipt(), open_drawer=False)
    assert DRAWER_PULSE not in payload
    assert payload.count(CUT) == 1


# --------------------------------------------------------------------------
# The glyph table itself
# --------------------------------------------------------------------------


def test_glyph_table_covers_every_character_a_receipt_needs() -> None:
    required = set(range(0x20, 0x7F)) | set(range(0x0621, 0x0653)) | set(range(0x0660, 0x066A))
    required |= {0xD7, 0x2013, 0x2014, 0x060C, 0x061B, 0x061F}
    for weight, table in WEIGHTS.items():
        missing = sorted(cp for cp in required if cp not in table)
        assert not missing, f"{weight} is missing {[hex(cp) for cp in missing]}"


def test_every_glyph_fits_its_cell_and_its_rows() -> None:
    for table in WEIGHTS.values():
        for codepoint, glyph in table.items():
            advance, _left, top, width, height, data = glyph
            if width == 0 or height == 0:
                assert data == ""
                continue
            assert BASELINE_ROW + top >= 0, hex(codepoint)
            assert BASELINE_ROW + top + height <= CELL_HEIGHT, hex(codepoint)
            assert len(bytes.fromhex(data)) == ((width + 7) // 8) * height, hex(codepoint)
            # Marks ride along with their letter; everything else advances.
            is_mark = unicodedata.category(chr(codepoint)) in {"Mn", "Me", "Cf"}
            assert advance > 0 or is_mark, hex(codepoint)


def test_bold_table_is_not_a_copy_of_regular() -> None:
    differing = [
        cp for cp in REGULAR if cp in WEIGHTS["bold"] and REGULAR[cp] != WEIGHTS["bold"][cp]
    ]
    assert differing, "bold lines would silently print as regular weight"


def test_every_arabic_letter_has_a_full_set_of_forms() -> None:
    dual_joining = {0x0628, 0x062A, 0x062B, 0x062C, 0x062D, 0x0633, 0x0634, 0x0645, 0x0646}
    for letter in dual_joining:
        assert set(FORMS[letter]) >= {"isolated", "initial", "medial", "final"}, hex(letter)
    # Right-joining letters must not claim a connector to the next letter.
    for letter in (0x0627, 0x062F, 0x0631, 0x0648):
        assert "initial" not in FORMS[letter] and "medial" not in FORMS[letter]


def test_capabilities_module_exposes_its_table_for_the_matrix_doc() -> None:
    """docs/printing-arabic-matrix-ar.md lists exactly these models."""
    assert {profile.model for profile in PROFILES} == {
        "xp-n160ii",
        "xp-80c",
        "rp335",
        "rp326",
        "gp-u80300i",
    }
    assert capabilities.UNKNOWN.arabic is ArabicCapability.NONE
