"""Receipt text hygiene: no control characters may reach the printer.

The renderer emits ESC/POS commands (initialise, align, bold, cut, drawer pulse)
as raw bytes next to the text it prints. Any control character that survives
inside a text field is therefore not a character to the printer, it is a
command. A pharmacy name, a branch label, an item name or a note is data a user
can type (or import from a supplier workbook), so it must never be able to spell
one: a name carrying ``ESC @`` or ``GS V`` would reset the printer or cut the
paper in the middle of a receipt.

The rule is the same everywhere text enters the byte stream: keep tab and
newline (they are layout), drop every other C0 control and DEL. C1 controls
(0x80-0x9F) cannot collide with a single-byte ESC/POS command, because they
arrive as multi-byte UTF-8 and take the raster path, so they are left alone.
"""

from __future__ import annotations

#: C0 controls that are layout, not commands.
_KEPT_CONTROLS = frozenset({"\t", "\n"})

#: Everything the printer would otherwise interpret: C0 (except tab/newline) + DEL.
_STRIPPED = (frozenset(chr(code) for code in range(0x20)) - _KEPT_CONTROLS) | {"\x7f"}


def sanitize_text(value: str) -> str:
    """Return ``value`` with every ESC/POS-capable control character removed.

    Fast path: a string that carries none of them is returned unchanged, so the
    common case costs one scan and no allocation.
    """
    if not _STRIPPED.intersection(value):
        return value
    return "".join(char for char in value if char not in _STRIPPED)
