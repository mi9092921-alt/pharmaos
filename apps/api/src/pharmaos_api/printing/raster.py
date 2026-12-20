"""Bitmap text rendering for the receipt raster path (GS v 0, pure stdlib).

An 80mm ESC/POS printer has no font engine worth trusting for Arabic: it either
has no Arabic firmware at all, or it shapes badly, or it silently prints the
UTF-8 bytes as Latin-1 mojibake. The one thing every ESC/POS printer in this
class does correctly is a raster image — the PharmaOS logo already relies on it.
So the fallback that cannot fail is: shape and order the text ourselves, look up
committed glyph masks, and hand the printer a picture of the line.

Geometry is deliberately the printer's own Font A grid, so a raster line lands
where the text line it replaces would have landed:

    paper          576 dots (80mm at 203dpi)
    grid           42 columns x 12 dots = 504 dots, flush right (72-dot margin)
    line height    24 dots, baseline on row 16

Glyphs advance on their own widths (digits are tabular in the source font, so
amount columns still line up), and every raster line is emitted full paper
width. That makes justification irrelevant: the printer cannot shift the line,
so the columns sit where the text path put them.
"""

from __future__ import annotations

from dataclasses import dataclass

from pharmaos_api.printing import arabic
from pharmaos_api.printing.glyphs import BASELINE_ROW, CELL_HEIGHT, WEIGHTS, Glyph
from pharmaos_api.printing.sanitize import sanitize_text

RASTER_IMAGE_PREFIX = b"\x1d\x76\x30"  # GS v 0 — raster bit-image

PAPER_DOTS = 576
GRID_COLUMNS = 42
CELL_WIDTH = 12
GRID_WIDTH = GRID_COLUMNS * CELL_WIDTH  # 504
GRID_LEFT = PAPER_DOTS - GRID_WIDTH  # 72

LEFT = "left"
CENTER = "center"
RIGHT = "right"

#: Drawn when a character has no committed glyph. Visible on purpose: a receipt
#: must never quietly drop a character, and a box is an honest "I cannot print
#: this" that the cashier can see and report.
_BOX_WIDTH = 10
_BOX_HEIGHT = 13


@dataclass(frozen=True)
class _Op:
    """One glyph to blit, positioned relative to the run origin and baseline."""

    dx: int
    top: int
    width: int
    height: int
    rows: bytes


def _box_op(dx: int) -> _Op:
    width, height = _BOX_WIDTH, _BOX_HEIGHT
    stride = (width + 7) // 8
    rows = bytearray(stride * height)
    for y in range(height):
        for x in range(width):
            edge = y in (0, height - 1) or x in (0, width - 1)
            if edge:
                rows[y * stride + x // 8] |= 0x80 >> (x % 8)
    return _Op(dx, -height + 1, width, height, bytes(rows))


def _glyph_op(glyph: Glyph, dx: int) -> _Op:
    _advance, left, top, width, height, data = glyph
    return _Op(dx + left, top, width, height, bytes.fromhex(data))


def _run(text: str, *, bold: bool) -> tuple[list[_Op], int, frozenset[int]]:
    """Lay out one shaped+reordered run; returns ops, advance width, missing.

    Text is sanitized here, the one place raster drawing starts, so every raster
    entry point (``render_line``, ``render_columns``) is covered and a control
    character cannot reach the glyph shaper or the byte stream.
    """
    table = WEIGHTS["bold" if bold else "regular"]
    ops: list[_Op] = []
    missing: set[int] = set()
    pen = 0

    for cluster in arabic.reorder(arabic.shape(sanitize_text(text))):
        base = ord(cluster.text[0])
        glyph = table.get(base)
        start = pen
        if glyph is None:
            missing.add(base)
            ops.append(_box_op(pen))
            advance = CELL_WIDTH
        else:
            ops.append(_glyph_op(glyph, pen))
            advance = glyph[0]
        pen += advance

        # Harakat: zero-width, centred over the letter they belong to.
        for mark in cluster.text[1:]:
            mark_glyph = table.get(ord(mark))
            if mark_glyph is None:
                missing.add(ord(mark))
                continue
            ops.append(_glyph_op(mark_glyph, start + (advance - mark_glyph[3]) // 2))

    return ops, pen, frozenset(missing)


class _Canvas:
    """1-bit canvas that packs itself into a GS v 0 command."""

    def __init__(self, width: int, height: int) -> None:
        self.width = width
        self.height = height
        self.stride = (width + 7) // 8
        self.bits = bytearray(self.stride * height)

    def plot(self, x: int, y: int) -> None:
        if 0 <= x < self.width and 0 <= y < self.height:
            self.bits[y * self.stride + x // 8] |= 0x80 >> (x % 8)

    def blit(self, op: _Op, x0: int, baseline: int, scale: int) -> None:
        stride = (op.width + 7) // 8
        for y in range(op.height):
            row = y * stride
            for x in range(op.width):
                if not op.rows[row + x // 8] & (0x80 >> (x % 8)):
                    continue
                px = x0 + (op.dx + x) * scale
                py = baseline + (op.top + y) * scale
                for dy in range(scale):
                    for dx in range(scale):
                        self.plot(px + dx, py + dy)

    def to_escpos(self) -> bytes:
        header = bytes(
            (
                0,  # m: normal density
                self.stride & 0xFF,
                (self.stride >> 8) & 0xFF,
                self.height & 0xFF,
                (self.height >> 8) & 0xFF,
            )
        )
        return RASTER_IMAGE_PREFIX + header + bytes(self.bits)


def render_line(
    text: str, *, bold: bool = False, scale: int = 1, align: str = RIGHT
) -> tuple[bytes, frozenset[int]]:
    """Render one line to a full-width GS v 0 block.

    Returns the ESC/POS bytes and the codepoints that had no glyph (drawn as
    boxes). The caller appends the line feed, exactly as it does for text.
    """
    ops, width, missing = _run(text, bold=bold)
    canvas = _Canvas(PAPER_DOTS, CELL_HEIGHT * scale)

    if align == LEFT:
        x0 = GRID_LEFT
    elif align == CENTER:
        x0 = GRID_LEFT + max(0, (GRID_WIDTH - width * scale) // 2)
    else:
        x0 = GRID_LEFT + max(0, GRID_WIDTH - width * scale)

    for op in ops:
        canvas.blit(op, x0, BASELINE_ROW * scale, scale)
    return canvas.to_escpos(), missing


def render_columns(
    amount_text: str,
    label: str,
    *,
    bold: bool = False,
    scale: int = 1,
) -> tuple[bytes, frozenset[int]]:
    """Render an amount row: label flush right, amount flush left.

    This is the raster equivalent of ``label + spaces + amount`` printed on a
    right-to-left line: same two columns, same edges, without depending on the
    printer agreeing about character widths.
    """
    label_ops, label_width, label_missing = _run(label, bold=bold)
    amount_ops, _amount_width, amount_missing = _run(amount_text, bold=bold)
    canvas = _Canvas(PAPER_DOTS, CELL_HEIGHT * scale)
    baseline = BASELINE_ROW * scale
    label_x0 = GRID_LEFT + max(0, GRID_WIDTH - label_width * scale)

    for op in label_ops:
        canvas.blit(op, label_x0, baseline, scale)
    for op in amount_ops:
        canvas.blit(op, GRID_LEFT, baseline, scale)
    return canvas.to_escpos(), label_missing | amount_missing


def text_width(text: str, *, bold: bool = False) -> int:
    """Advance width in dots of a rendered run (used by layout and tests)."""
    return _run(text, bold=bold)[1]
