"""Render a receipt to PNG so a human can look at the Arabic before shipping it.

Dev-only helper (needs Pillow, which is not a runtime dependency). The tests
assert bytes; this is how you check that the bytes are *right* rather than
merely stable — shaping, letter joins, number order and column edges are visual
facts.

    python apps/api/tools/preview_receipt.py receipt.png

It renders the same sample receipt the golden tests use, with an unknown
printer profile (the raster path), and draws every GS v 0 image plus a marker
line for text-mode bytes.
"""

from __future__ import annotations

import sys
from decimal import Decimal
from pathlib import Path

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pharmaos_api.printing.escpos import ReceiptData, ReceiptLine, render_receipt  # noqa: E402
from pharmaos_api.printing.raster import PAPER_DOTS, RASTER_IMAGE_PREFIX  # noqa: E402


def sample_receipt() -> ReceiptData:
    return ReceiptData(
        pharmacy_name="صيدلية النور",
        branch_name="الفرع الرئيسي",
        invoice_number="INV-20261210-0042",
        created_at_display="2026-12-10 22:14",
        lines=[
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
            ReceiptLine(
                name="Augmentin 1g أقراص",
                quantity=Decimal(3),
                unit_name="علبة",
                line_total=Decimal("210.00"),
            ),
        ],
        subtotal=Decimal("315.50"),
        discount=Decimal("5.00"),
        tax=Decimal("15.52"),
        total=Decimal("326.02"),
        currency_symbol="ج.م",
        thank_you_message="شكراً لزيارتكم — نتمنى لكم الشفاء العاجل",
        address="١٢ شارع الجمهورية، أسيوط",
        phone="0101111111",
        license_number="LIC-2026-9",
        tax_registration_no="TAX-556-77",
        payment_method_display="نقدي",
        tendered=Decimal("350.00"),
        change_due=Decimal("23.98"),
        qr_content="PHARMAOS|INV-20261210-0042|326.02",
        eta_uuid="3f9c1d4e-7a2b-4c8d-9e10-5b6a7c8d9e0f",
        show_signature=True,
    )


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: preview_receipt.py <out.png>", file=sys.stderr)
        return 2
    out_path = Path(sys.argv[1])
    rendered = render_receipt(sample_receipt())
    payload = rendered.payload

    # Rebuild the paper as the printer would: raster images are stacked top to
    # bottom, text lines get a hatched marker so they are visible in the preview.
    blocks: list[tuple[str, object]] = []
    index = 0
    line_pitch = 24
    justify = "center"
    while index < len(payload):
        if payload.startswith(RASTER_IMAGE_PREFIX, index):
            header = payload[index + 3 : index + 8]
            stride = header[1] | (header[2] << 8)
            height = header[3] | (header[4] << 8)
            data = payload[index + 8 : index + 8 + stride * height]
            blocks.append(("image", (stride * 8, height, data)))
            index += 8 + stride * height
            continue
        if payload.startswith(b"\x1ba", index):  # ESC a n — justification
            justify = {0: "left", 1: "center", 2: "right"}.get(payload[index + 2], "center")
        if payload[index] == 0x0A:  # LF
            blocks.append(("feed", justify))
        index += 1

    height = sum(
        block[1][1] if block[0] == "image" else line_pitch  # type: ignore[index]
        for block in blocks
    )
    image = Image.new("L", (PAPER_DOTS, max(height, line_pitch)), 255)
    draw = ImageDraw.Draw(image)
    y = 0
    for kind, payload_block in blocks:
        if kind == "image":
            width, block_height, data = payload_block  # type: ignore[misc]
            stride = (width + 7) // 8
            offset = 0 if width >= PAPER_DOTS else (PAPER_DOTS - width) // 2
            for row in range(block_height):
                for col in range(min(width, PAPER_DOTS - offset)):
                    byte = data[row * stride + col // 8]
                    if byte & (0x80 >> (col % 8)):
                        image.putpixel((offset + col, y + row), 0)
            y += block_height
        else:
            draw.line((0, y + line_pitch - 2, PAPER_DOTS, y + line_pitch - 2), fill=200)
            y += line_pitch
    image.save(out_path)
    print(
        f"{out_path} — {image.width}x{image.height}px, unsupported={sorted(rendered.unsupported)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
