"""Build the committed bitmap glyph table used by the raster receipt path.

Why a bitmap table instead of a runtime font engine
---------------------------------------------------
The desktop runtime must stay offline, dependency-pinned and free of native
image libraries (see ``printing/escpos.py``: the logo is drawn by hand for the
same reason). Rasterising Arabic needs a font engine, so we pay that cost once
here, at build time, and commit the resulting 1-bit glyph masks. The runtime
then does nothing but dictionary lookups and bit blits, and stays pure stdlib.

Sources (both SIL Open Font License 1.1 — redistributable inside a commercial
product; notice committed at ``printing/fonts/OFL.txt``):

  * Noto Sans Arabic Regular/Bold — Arabic letters, harakat and the
    U+FE70..U+FEFC presentation forms. The font maps that block directly, so a
    shaped line can be rasterised from presentation-form codepoints without a
    shaper at runtime.
  * Noto Sans Regular/Bold — Latin letters, digits, punctuation. Noto Sans
    Arabic deliberately carries no Latin glyphs.

Usage (dev machine only — Pillow is NOT a runtime dependency):

    python apps/api/tools/build_arabic_glyphs.py            # verify committed table
    python apps/api/tools/build_arabic_glyphs.py --write     # rewrite glyphs.py

The generated module is checked in and exercised by
``tests/test_printing_arabic.py``, so a corrupted table fails CI instead of
printing a blank receipt.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

from fontTools.ttLib import TTFont
from PIL import ImageFont

# Cell geometry: one character cell of the printer's Font A is 12x24 dots. The
# raster path keeps that cell so a line lands exactly where the text line it
# replaces would have landed: same 12-dot pitch for Latin/digits, same 24-dot
# line height, same baseline.
CELL_HEIGHT = 24
BASELINE_ROW = 16
# Latin at 18px gives a 14-dot cap height, i.e. Font A proportions. Arabic is
# set smaller: at the same em size its ascender-to-descender span (26 dots at
# 18px) overflows a 24-dot cell, and a pharmacy receipt cannot grow taller.
LATIN_EM = 18
ARABIC_EM = 15

FONT_DIR = Path("/usr/share/fonts/truetype/noto")
FONTS = {
    "regular": (FONT_DIR / "NotoSansArabic-Regular.ttf", FONT_DIR / "NotoSans-Regular.ttf"),
    "bold": (FONT_DIR / "NotoSansArabic-Bold.ttf", FONT_DIR / "NotoSans-Bold.ttf"),
}

OUT_PATH = Path(__file__).resolve().parents[1] / "src" / "pharmaos_api" / "printing" / "glyphs.py"

# Characters the receipt can legitimately contain: Latin text, Egyptian money
# and punctuation, the Arabic block, and the presentation forms that shaping
# produces. Anything else renders as a visible box at runtime.
EXTRA_CODEPOINTS = (
    0x2013,  # – en dash
    0x2014,  # — em dash (default thank-you message)
    0x2018,
    0x2019,
    0x201C,
    0x201D,
    0x2022,  # •
    0x2026,  # …
    0x20AC,  # €
)


def wanted_codepoints() -> list[int]:
    cps: set[int] = set(range(0x20, 0x7F))
    cps |= set(range(0xA0, 0x100))
    cps |= set(EXTRA_CODEPOINTS)
    cps |= set(range(0x0600, 0x0700))  # Arabic
    cps |= set(range(0xFE70, 0xFF00))  # Arabic presentation forms A+B
    return sorted(cps)


def required_codepoints() -> set[int]:
    """Codepoints a receipt cannot do without; a gap here must fail the build."""
    required = set(range(0x20, 0x7F))
    required |= {0xA0, 0xD7, 0x2013, 0x2014, 0x2026}  # space, ×, dashes, ellipsis
    required |= set(range(0x0621, 0x0653))  # Arabic letters + harakat
    required |= {0x0670}  # superscript alef (quranic mark, still a letter mark)
    required |= set(range(0x0660, 0x066A))  # Arabic-Indic digits
    required |= {0x060C, 0x061B, 0x061F, 0x066A}  # ، ؛ ؟ ٪
    return required


def font_cmap(path: Path) -> set[int]:
    return set(TTFont(str(path), fontNumber=0).getBestCmap())


def pack_rows(mask_bytes: bytes, width: int, height: int) -> bytes:
    """Pack an 8-bit alpha mask into 1-bit rows (1 = black), MSB first."""
    stride = (width + 7) // 8
    out = bytearray(stride * height)
    for y in range(height):
        row = mask_bytes[y * width : (y + 1) * width]
        for x, value in enumerate(row):
            if value >= 128:
                out[y * stride + x // 8] |= 0x80 >> (x % 8)
    return bytes(out)


Glyph = tuple[int, int, int, int, int, str]


def build_weight(
    arabic_path: Path, latin_path: Path, arabic_cmap: set[int], latin_cmap: set[int]
) -> tuple[dict[int, Glyph], list[int], list[int]]:
    arabic = ImageFont.truetype(str(arabic_path), ARABIC_EM, layout_engine=ImageFont.Layout.BASIC)
    latin = ImageFont.truetype(str(latin_path), LATIN_EM, layout_engine=ImageFont.Layout.BASIC)

    table: dict[int, Glyph] = {}
    missing: list[int] = []
    overflow: list[int] = []
    for cp in wanted_codepoints():
        ch = chr(cp)
        is_arabic = 0x0600 <= cp <= 0x06FF or 0xFE70 <= cp <= 0xFEFF
        if is_arabic and cp in arabic_cmap:
            font = arabic
        elif cp in latin_cmap:
            font = latin
        elif cp in arabic_cmap:
            font = arabic
        else:
            missing.append(cp)
            continue

        ascent, _descent = font.getmetrics()
        mask = font.getmask(ch, mode="L")
        width, height = mask.size
        if width == 0 or height == 0:
            # Space and other blank glyphs: advance only.
            table[cp] = (round(font.getlength(ch)), 0, 0, 0, 0, "")
            continue
        x0, y0, _x1, y1 = font.getbbox(ch)
        top = int(y0) - ascent  # relative to the baseline (negative = above)
        bottom = int(y1) - ascent
        if BASELINE_ROW + top < 0 or BASELINE_ROW + bottom > CELL_HEIGHT:
            # Tall decorative signs (e.g. U+060F) do not belong on a receipt
            # line: leaving them out makes the renderer show its visible box
            # instead of clipping a glyph.
            overflow.append(cp)
            continue
        table[cp] = (
            round(font.getlength(ch)),
            int(x0),
            top,
            width,
            height,
            pack_rows(bytes(mask), width, height).hex(),
        )
    return table, missing, overflow


def render_module(regular: dict[int, Glyph], bold: dict[int, Glyph]) -> str:
    def dump(name: str, table: dict[int, Glyph]) -> str:
        lines = [f"{name}: dict[int, Glyph] = {{"]
        for cp in sorted(table):
            advance, left, top, width, height, data = table[cp]
            lines.append(
                f'    0x{cp:04X}: ({advance}, {left}, {top}, {width}, {height}, "{data}"),'
            )
        lines.append("}")
        return "\n".join(lines)

    digest = hashlib.sha256(
        repr((sorted(regular.items()), sorted(bold.items()))).encode()
    ).hexdigest()
    return f'''"""Bitmap glyphs for the raster receipt path — GENERATED, do not hand-edit.

Produced by ``apps/api/tools/build_arabic_glyphs.py`` from Noto Sans Arabic
Regular/Bold {ARABIC_EM}px (Arabic letters, harakat, U+FE70..U+FEFC) and Noto
Sans Regular/Bold {LATIN_EM}px (Latin, digits, punctuation).

Both fonts are SIL Open Font License 1.1; the notice is committed at
``printing/fonts/OFL.txt``. This module carries only 1-bit glyph masks, so the
runtime needs no font engine, no native library and no network.

Cell geometry: {CELL_HEIGHT} dots tall, baseline on row {BASELINE_ROW}, Latin on
a 12-dot pitch, Arabic on its own proportional advances.

Table digest: {digest}
"""

from __future__ import annotations

# (advance_dots, left_bearing, top_from_baseline, width, height, packed_rows_hex)
Glyph = tuple[int, int, int, int, int, str]

# fmt: off
{ dump("REGULAR", regular) }

{ dump("BOLD", bold) }
# fmt: on

CELL_HEIGHT = {CELL_HEIGHT}
BASELINE_ROW = {BASELINE_ROW}
LATIN_EM = {LATIN_EM}
ARABIC_EM = {ARABIC_EM}
DIGEST = "{digest}"

WEIGHTS: dict[str, dict[int, Glyph]] = {{"regular": REGULAR, "bold": BOLD}}
'''


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true", help="rewrite glyphs.py")
    args = parser.parse_args()

    arabic_cmap = font_cmap(FONTS["regular"][0])
    latin_cmap = font_cmap(FONTS["regular"][1])
    required = required_codepoints()

    tables: dict[str, dict[int, Glyph]] = {}
    for weight, (arabic_path, latin_path) in FONTS.items():
        table, missing, overflow = build_weight(arabic_path, latin_path, arabic_cmap, latin_cmap)
        tables[weight] = table
        print(
            f"{weight}: {len(table)} glyphs; absent from the fonts "
            f"{[hex(c) for c in missing]}; too tall for the cell "
            f"{[hex(c) for c in overflow]}"
        )
        gaps = sorted((required & set(missing)) | (required & set(overflow)))
        if gaps:
            print(f"ERROR: required codepoints missing from the table: {gaps}")
            return 2

    source = render_module(tables["regular"], tables["bold"])
    if args.write:
        OUT_PATH.write_text(source, encoding="utf-8")
        print(f"wrote {OUT_PATH} ({len(source)} bytes)")
    else:
        current = OUT_PATH.read_text(encoding="utf-8") if OUT_PATH.exists() else ""
        print("up to date" if current == source else "DIFFERS — rerun with --write")
        return 0 if current == source else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
