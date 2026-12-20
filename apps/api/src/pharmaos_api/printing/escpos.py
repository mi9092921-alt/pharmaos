"""ESC/POS receipt builder + raw sender (M12 skeleton, completed in P1-M9).

CLAUDE.md printing architecture: 80mm thermal receipts + cash drawer go over
RAW ESC/POS (never browser printing). In production the Electron main process
owns the transport (USB/network); this module provides the byte stream and a
network (port 9100) sender so the slice is testable end-to-end. Printing never
depends on the internet.

Arabic text: shaped and drawn by us, then sent as a bit image (``GS v 0``).
Earlier revisions sent UTF-8 bytes and left Arabic to the printer's firmware,
which on the 80mm printers sold in Egypt means a coin flip: some models print
boxes, some print mojibake, some print disconnected letters. Nothing here
depends on firmware for Arabic any more:

* ASCII lines are still emitted as plain bytes, byte for byte what this module
  emitted before, so Latin-only receipts (and every fixed-size command) are
  unchanged.
* A line with Arabic is shaped (``printing/arabic.py``), rasterised from the
  committed glyph masks (``printing/raster.py``, ``printing/glyphs.py``) and
  sent as a full-width raster image on the printer's own Font A grid.
* A printer recorded as hardware-verified for Arabic firmware may take
  codepage or UTF-8 bytes instead (``printing/capabilities.py``); no shipped
  model qualifies yet, and an unverified one can never be selected.

The byte protocol below (init/feed/cut/drawer/QR) is model-independent and
unchanged.

Receipt Arabic labels live here by design: the receipt is a printed artifact
for the customer, not an API response (the bilingual-codes rule applies to API
payloads; the M12 skeleton established Arabic labels in this module).
"""

import math
import socket
from dataclasses import dataclass, field
from decimal import Decimal

from pharmaos_api.printing import raster
from pharmaos_api.printing.capabilities import (
    UNKNOWN,
    PrinterProfile,
    TextMode,
    encode_for_printer,
    mode_for_line,
)
from pharmaos_api.printing.raster import RASTER_IMAGE_PREFIX
from pharmaos_api.printing.sanitize import sanitize_text

# Core ESC/POS commands
INIT = b"\x1b@"  # ESC @  — initialize
ALIGN_LEFT = b"\x1ba\x00"
ALIGN_CENTER = b"\x1ba\x01"
ALIGN_RIGHT = b"\x1ba\x02"
BOLD_ON = b"\x1bE\x01"
BOLD_OFF = b"\x1bE\x00"
DOUBLE_SIZE = b"\x1d!\x11"  # GS ! — double width+height
NORMAL_SIZE = b"\x1d!\x00"
FEED = b"\n"
CUT = b"\x1dV\x42\x03"  # GS V B — partial cut with feed
DRAWER_PULSE = b"\x1bp\x00\x19\xfa"  # ESC p — open cash drawer (pin 2)
QR_PREFIX = b"\x1d\x28\x6b"  # GS ( k — QR model/size/EC/store/print family

_LINE_WIDTH = 42  # characters at font A on 80mm paper
_QR_MAX_BYTES = 700  # stay well under model-2 symbol capacity
_LOGO_WIDTH = 96
_LOGO_HEIGHT = 96


def _logo_pixel(x: int, y: int, width: int, height: int, scale: float = 0.76) -> bool:
    """Return whether a printer pixel belongs to the approved mono mark.

    ESC/POS printers cannot consume SVG. The coordinates below are the
    monochrome mark's viewBox geometry (100x100), transformed from the
    committed ``brand/pharmaos-mark-mono.svg``. Keeping this tiny renderer in
    the API avoids a Pillow/native-image dependency in the offline desktop
    runtime while producing the same mark on every supported printer.
    """
    # Undo the SVG's -45 degree rotation to test the unrotated mark geometry.
    centered_x = (x + 0.5 - width / 2) / scale
    centered_y = (y + 0.5 - height / 2) / scale
    cos_45 = math.sqrt(0.5)
    sin_45 = cos_45
    local_x = centered_x * cos_45 - centered_y * sin_45 + 50
    local_y = centered_x * sin_45 + centered_y * cos_45 + 50

    # Left half of the capsule: a rectangle plus the left semicircle.
    if 27 <= local_x <= 50 and 31 <= local_y <= 69:
        return True
    if local_x <= 27 and (local_x - 27) ** 2 + (local_y - 50) ** 2 <= 19**2:
        return True

    dots = (
        (56, 36, 3.0),
        (56, 50, 3.0),
        (56, 57, 3.0),
        (56, 64, 3.0),
        (63, 36, 3.0),
        (63, 43, 3.0),
        (63, 50, 3.0),
        (63, 64, 3.0),
        (70, 43, 2.8),
        (70, 50, 2.8),
        (70, 57, 2.8),
        (77, 36, 2.6),
        (77, 50, 2.6),
        (77, 57, 2.6),
        (77, 64, 2.6),
        (84, 43, 2.3),
        (84, 50, 2.3),
        (84, 57, 2.3),
    )
    return any((local_x - cx) ** 2 + (local_y - cy) ** 2 <= radius**2 for cx, cy, radius in dots)


def pharmaos_logo_raster(*, width: int = _LOGO_WIDTH, height: int = _LOGO_HEIGHT) -> bytes:
    """Encode the approved PharmaOS mono mark as an ESC/POS raster image."""
    if width < 8 or height < 1:
        raise ValueError("logo raster must be at least 8x1 pixels")
    bytes_per_row = (width + 7) // 8
    bitmap = bytearray(bytes_per_row * height)
    for y in range(height):
        for x in range(width):
            if _logo_pixel(x, y, width, height):
                bitmap[y * bytes_per_row + x // 8] |= 0x80 >> (x % 8)

    header = bytes(
        (
            0,  # m: normal density
            bytes_per_row & 0xFF,
            (bytes_per_row >> 8) & 0xFF,
            height & 0xFF,
            (height >> 8) & 0xFF,
        )
    )
    return RASTER_IMAGE_PREFIX + header + bytes(bitmap)


def qr_code(content: str, *, module_size: int = 6) -> bytes:
    """ESC/POS QR sequence (GS ( k): model 2, size, EC level M, store, print.

    Content is UTF-8. Used for the invoice QR (settings.show_qr_code); when the
    Egyptian e-receipt integration lands (Phase 2), the ETA receipt UUID becomes
    the content — the byte protocol here stays the same.
    """
    data = content.encode("utf-8")[:_QR_MAX_BYTES]
    size = max(1, min(module_size, 16))
    store_len = len(data) + 3
    out = bytearray()
    out += QR_PREFIX + b"\x04\x00\x31\x41\x32\x00"  # model 2
    out += QR_PREFIX + b"\x03\x00\x31\x43" + bytes([size])  # module size
    out += QR_PREFIX + b"\x03\x00\x31\x45\x31"  # error correction M
    out += QR_PREFIX + bytes([store_len % 256, store_len // 256]) + b"\x31\x50\x30" + data
    out += QR_PREFIX + b"\x03\x00\x31\x51\x30"  # print symbol
    return bytes(out)


@dataclass(frozen=True)
class ReceiptLine:
    name: str
    quantity: Decimal
    unit_name: str
    line_total: Decimal


@dataclass(frozen=True)
class ReceiptData:
    """Everything the printed receipt shows. The M9 fields are optional with
    neutral defaults so the M12 walking-skeleton call sites stay valid."""

    pharmacy_name: str
    branch_name: str
    invoice_number: str
    created_at_display: str
    lines: list[ReceiptLine]
    subtotal: Decimal
    discount: Decimal
    total: Decimal
    currency_symbol: str
    thank_you_message: str
    # P2-M6 — VAT total (0 when exempt / no profile); rendered only when > 0.
    tax: Decimal = Decimal("0")
    # P1-M9 — branch-settings driven header/footer
    address: str | None = None
    phone: str | None = None
    license_number: str | None = None
    tax_registration_no: str | None = None
    payment_method_display: str | None = None
    # WAVE 2: per-method tender lines, printed only for a split payment.
    payment_lines: list[tuple[str, Decimal]] = field(default_factory=list)
    tendered: Decimal | None = None  # cash received from the customer (M10/M11)
    change_due: Decimal | None = None
    qr_content: str | None = None
    # Slice A: the ETA receipt's UUID once the authority accepted the document,
    # and a plain line when it has not been sent yet (never a fake QR).
    eta_uuid: str | None = None
    ereceipt_note: str | None = None
    show_signature: bool = False
    extra_lines: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class RenderedLine:
    """One printed line: the text it carries and how it reached the printer."""

    text: str
    mode: TextMode


@dataclass(frozen=True)
class RenderedReceipt:
    """The byte stream plus what the renderer could not represent."""

    payload: bytes
    #: Every line in print order — the receipt's content, independent of how
    #: each line was encoded. Tests assert on this rather than on raw bytes,
    #: because Arabic lines are pixels now.
    lines: tuple[RenderedLine, ...] = ()
    #: Codepoints that had no glyph mask and were printed as a visible box.
    unsupported: frozenset[int] = frozenset()
    #: Text modes used, in first-use order — handy for the printer matrix tests.
    modes: tuple[TextMode, ...] = ()


class _LineRenderer:
    """Turns one line of receipt text into printer bytes.

    ASCII stays plain bytes (identical to the pre-raster output). Anything else
    is decided by the printer profile: raster unless the model is verified for
    Arabic firmware.
    """

    def __init__(self, profile: PrinterProfile) -> None:
        self.profile = profile
        self.unsupported: set[int] = set()
        self.modes: list[TextMode] = []
        self.lines: list[RenderedLine] = []
        #: Current justification, tracked so raster lines land in the same
        #: place the text line would have: the header block is centred, the
        #: body is right-aligned, the footer is centred again.
        self.align = raster.RIGHT

    def set_align(self, command: bytes) -> bytes:
        if command == ALIGN_CENTER:
            self.align = raster.CENTER
        elif command == ALIGN_LEFT:
            self.align = raster.LEFT
        else:
            self.align = raster.RIGHT
        return command

    def _record(self, mode: TextMode) -> None:
        if mode not in self.modes:
            self.modes.append(mode)

    def text(self, value: str, *, bold: bool = False, double: bool = False) -> bytes:
        # A text field is data, never a command: strip anything the printer would
        # read as one, since a name carrying ESC @ or GS V would reset it or cut paper.
        value = sanitize_text(value)
        mode = mode_for_line(self.profile, value)
        if mode is TextMode.PLAIN:
            self._record(mode)
            self.lines.append(RenderedLine(value, mode))
            return value.encode("utf-8")

        encoded = encode_for_printer(value, mode, page=self.profile.codepage_page)
        if encoded is not None:
            self._record(mode)
            self.lines.append(RenderedLine(value, mode))
            return encoded

        # Fallback that cannot fail: draw the line. Reached for every Arabic
        # line on an unverified printer, and for any character the target code
        # page cannot carry (Arabic-Indic digits, for instance).
        self._record(TextMode.RASTER)
        self.lines.append(RenderedLine(value, TextMode.RASTER))
        payload, missing = raster.render_line(
            value,
            bold=bold,
            scale=2 if double else 1,
            align=self.align,
        )
        self.unsupported |= missing
        return payload

    def amount_row(
        self,
        label: str,
        amount_text: str,
        *,
        bold: bool = False,
        double: bool = False,
    ) -> bytes:
        padding = max(1, _LINE_WIDTH - len(label) - len(amount_text))
        plain = label + " " * padding + amount_text
        mode = mode_for_line(self.profile, plain)
        if mode is TextMode.PLAIN:
            return self.text(plain, bold=bold, double=double)

        encoded = encode_for_printer(plain, mode, page=self.profile.codepage_page)
        if encoded is not None:
            self._record(mode)
            self.lines.append(RenderedLine(plain, mode))
            return encoded

        self._record(TextMode.RASTER)
        self.lines.append(RenderedLine(plain, TextMode.RASTER))
        payload, missing = raster.render_columns(
            amount_text, label, bold=bold, scale=2 if double else 1
        )
        self.unsupported |= missing
        return payload


def _amount_text(amount: Decimal, symbol: str) -> str:
    return f"{amount:.2f} {symbol}"


def render_receipt(
    receipt: ReceiptData,
    *,
    open_drawer: bool = True,
    printer: PrinterProfile | None = None,
) -> RenderedReceipt:
    """Render the full ESC/POS byte stream, reporting anything unprintable."""
    renderer = _LineRenderer(printer or UNKNOWN)
    out = bytearray()

    def line(value: str, *, bold: bool = False, double: bool = False) -> None:
        out.extend(renderer.text(value, bold=bold, double=double))
        out.extend(FEED)

    def amount(label: str, value: Decimal, *, bold: bool = False, double: bool = False) -> None:
        out.extend(
            renderer.amount_row(
                label, _amount_text(value, receipt.currency_symbol), bold=bold, double=double
            )
        )
        out.extend(FEED)

    out += INIT

    out += renderer.set_align(ALIGN_CENTER) + pharmaos_logo_raster() + FEED
    out += ALIGN_CENTER + DOUBLE_SIZE + BOLD_ON
    line(receipt.pharmacy_name, bold=True, double=True)
    out += NORMAL_SIZE + BOLD_OFF
    line(receipt.branch_name)
    if receipt.address:
        line(receipt.address)
    if receipt.phone:
        line(f"هاتف: {receipt.phone}")
    if receipt.license_number:
        line(f"ترخيص: {receipt.license_number}")
    if receipt.tax_registration_no:
        line(f"رقم التسجيل الضريبي: {receipt.tax_registration_no}")
    line("-" * _LINE_WIDTH)

    out += renderer.set_align(ALIGN_RIGHT)
    line(f"فاتورة: {receipt.invoice_number}")
    line(receipt.created_at_display)
    line("-" * _LINE_WIDTH)

    out += renderer.set_align(ALIGN_RIGHT)
    for item in receipt.lines:
        line(item.name)
        amount(f"{item.quantity.normalize()} × {item.unit_name}", item.line_total)
    line("-" * _LINE_WIDTH)

    amount("الإجمالي الفرعي", receipt.subtotal)
    if receipt.discount:
        amount("الخصم", receipt.discount)
    if receipt.tax:
        amount("ض.ق.م", receipt.tax)
    out += BOLD_ON + DOUBLE_SIZE
    amount("الإجمالي", receipt.total, bold=True, double=True)
    out += NORMAL_SIZE + BOLD_OFF
    if receipt.payment_method_display:
        line(f"طريقة الدفع: {receipt.payment_method_display}")
    for label, paid in receipt.payment_lines:
        amount(f"  {label}", paid)
    if receipt.tendered is not None:
        amount("المدفوع", receipt.tendered)
    if receipt.change_due is not None:
        amount("الباقي", receipt.change_due)

    if receipt.qr_content:
        out += renderer.set_align(ALIGN_CENTER) + FEED
        out += qr_code(receipt.qr_content)
        out += FEED

    if receipt.eta_uuid:
        out += renderer.set_align(ALIGN_CENTER)
        line("الرقم الضريبي للإيصال (ETA)")
        line(receipt.eta_uuid)

    if receipt.ereceipt_note:
        out += renderer.set_align(ALIGN_CENTER)
        line(receipt.ereceipt_note)

    if receipt.show_signature:
        out += renderer.set_align(ALIGN_CENTER) + FEED * 2
        line("." * 24)
        line("توقيع الصيدلاني")

    out += renderer.set_align(ALIGN_CENTER) + FEED
    line(receipt.thank_you_message)
    for extra in receipt.extra_lines:
        line(extra)
    out += FEED * 3
    out += CUT
    if open_drawer:
        out += DRAWER_PULSE
    return RenderedReceipt(
        payload=bytes(out),
        lines=tuple(renderer.lines),
        unsupported=frozenset(renderer.unsupported),
        modes=tuple(renderer.modes),
    )


def build_receipt(
    receipt: ReceiptData,
    *,
    open_drawer: bool = True,
    printer: PrinterProfile | None = None,
) -> bytes:
    """Render the full ESC/POS byte stream for an 80mm receipt.

    open_drawer appends the drawer pulse AFTER the cut — pass False for card
    payments/reprints so the drawer only opens when cash actually changes hands.
    printer selects the Arabic strategy; None means "unknown model", which
    always renders Arabic as a raster image.
    """
    return render_receipt(receipt, open_drawer=open_drawer, printer=printer).payload


def send_raw(payload: bytes, *, host: str, port: int = 9100, timeout: float = 5.0) -> None:
    """Send raw bytes to a network ESC/POS printer (JetDirect port 9100).

    USB transport is owned by the Electron main process in production
    (Phase 1); network printing works from any process.
    """
    with socket.create_connection((host, port), timeout=timeout) as conn:
        conn.sendall(payload)
