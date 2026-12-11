"""Printer capability table and text-mode resolution.

The old behaviour was one line of code — ``value.encode("utf-8")`` — and a
comment admitting Arabic support "varies by printer firmware". That is a coin
flip on a cheap 80mm printer, so this module replaces the bet with a decision:

* **raster** (default, universal): shape and draw the line ourselves, send
  ``GS v 0``. Works on every ESC/POS printer because it needs nothing from the
  firmware but bit-image support, which the logo already depends on.
* **native_utf8**: the printer's firmware shapes Arabic itself from UTF-8.
  Only ever selected for a model recorded as *verified on real hardware*.
* **codepage_1256**: the printer's firmware shapes Arabic from the legacy
  Windows-1256 code page. Also gated on hardware verification.

Two facts drive the gating:

1. No model in this market publishes an Arabic-shaping claim we can test, and
   nothing in the repo records a hardware Arabic pass, so **no shipped profile
   is verified** and every shipped model resolves to raster today.
2. CP864 — the code page usually named for Arabic ESC/POS — cannot even carry
   the text: it has the isolated presentation forms but none of the medial or
   initial ones, and no base Arabic letters at all. A shaped Arabic line is
   impossible to express in it. ``tests/test_printing_arabic.py`` pins that so
   nobody "fixes" the fallback by reaching for CP864.

A profile that is unverified can never make the printer guess: the resolution
function returns raster, and raster either draws the line or draws a visible box
for a character it does not have. There is no path that emits raw Arabic bytes
to an unverified printer.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from pharmaos_api.printing.sanitize import sanitize_text


class TextMode(StrEnum):
    """How one line of receipt text reaches the printer."""

    PLAIN = "plain"  # ASCII bytes, exactly the pre-raster output
    RASTER = "raster"  # GS v 0 bit image of the shaped line
    CODEPAGE_1256 = "codepage_1256"  # firmware shapes Windows-1256
    NATIVE_UTF8 = "native_utf8"  # firmware shapes UTF-8


class ArabicCapability(StrEnum):
    """What a printer model claims about Arabic, independent of verification."""

    NONE = "none"  # no Arabic: raster only
    FIRMWARE_CODEPAGE = "firmware_codepage"  # shapes Windows-1256 itself
    FIRMWARE_UTF8 = "firmware_utf8"  # shapes UTF-8 itself


@dataclass(frozen=True)
class PrinterProfile:
    model: str
    family: str
    arabic: ArabicCapability
    arabic_verified: bool
    notes: str
    codepage_page: int = 48  # ESC t page number for Windows-1256 on this model


#: Device default when nothing is configured. Raster for Arabic, always.
UNKNOWN = PrinterProfile(
    model="unknown",
    family="generic-escpos",
    arabic=ArabicCapability.NONE,
    arabic_verified=False,
    notes="Unidentified 80mm ESC/POS printer: Arabic is drawn as a raster image.",
)

#: Models actually sold for pharmacy/POS counters in Egypt. Sources and the
#: hardware-verification state are recorded in docs/printing-arabic-matrix-ar.md.
#: Every entry is deliberately unverified: none of these vendors documents
#: Arabic shaping in a way we have been able to test on a device.
PROFILES: tuple[PrinterProfile, ...] = (
    PrinterProfile(
        model="xp-n160ii",
        family="xprinter",
        arabic=ArabicCapability.NONE,
        arabic_verified=False,
        notes="Xprinter XP-N160II (USB/LAN). No documented Arabic shaping.",
    ),
    PrinterProfile(
        model="xp-80c",
        family="xprinter",
        arabic=ArabicCapability.NONE,
        arabic_verified=False,
        notes="Xprinter XP-80C family. No documented Arabic shaping.",
    ),
    PrinterProfile(
        model="rp335",
        family="rongta",
        arabic=ArabicCapability.NONE,
        arabic_verified=False,
        notes="Rongta RP335 / RP335A. No documented Arabic shaping.",
    ),
    PrinterProfile(
        model="rp326",
        family="rongta",
        arabic=ArabicCapability.NONE,
        arabic_verified=False,
        notes="Rongta RP326. No documented Arabic shaping.",
    ),
    PrinterProfile(
        model="gp-u80300i",
        family="gprinter",
        arabic=ArabicCapability.NONE,
        arabic_verified=False,
        notes="Gprinter GP-U80300I. ESC/POS + STAR emulation, no Arabic claim.",
    ),
)

_ALIASES: dict[str, str] = {
    "xpn160": "xp-n160ii",
    "xpn160ii": "xp-n160ii",
    "n160ii": "xp-n160ii",
    "xp80c": "xp-80c",
    "xp80": "xp-80c",
    "rp335a": "rp335",
    "rp335": "rp335",
    "rp326": "rp326",
    "gpu80300i": "gp-u80300i",
    "u80300i": "gp-u80300i",
}


def _normalise(model: str) -> str:
    return "".join(ch for ch in model.lower() if ch.isalnum())


def resolve_printer(model: str | None) -> PrinterProfile:
    """Look up a printer by model string; unknown or blank means :data:`UNKNOWN`."""
    if not model:
        return UNKNOWN
    key = _normalise(model)
    if not key:
        return UNKNOWN
    if key in _ALIASES:
        target = _ALIASES[key]
        for profile in PROFILES:
            if profile.model == target:
                return profile
    for profile in PROFILES:
        if _normalise(profile.model) in key or key in _normalise(profile.model):
            return profile
    return UNKNOWN


def effective_arabic_mode(profile: PrinterProfile) -> TextMode:
    """The mode Arabic text actually uses for this printer.

    Hardware verification is the gate: an unverified profile renders raster no
    matter what the vendor claims, because a wrong guess prints garbage at the
    counter and nobody notices until the customer is gone.
    """
    if profile.arabic_verified:
        if profile.arabic is ArabicCapability.FIRMWARE_UTF8:
            return TextMode.NATIVE_UTF8
        if profile.arabic is ArabicCapability.FIRMWARE_CODEPAGE:
            return TextMode.CODEPAGE_1256
    return TextMode.RASTER


def mode_for_line(profile: PrinterProfile, text: str) -> TextMode:
    """Mode for one line: plain ASCII stays plain, whatever the profile."""
    if text.isascii():
        return TextMode.PLAIN
    return effective_arabic_mode(profile)


def encode_for_printer(text: str, mode: TextMode, *, page: int = 48) -> bytes | None:
    """Encode a line for a firmware-shaping printer, or None to render raster.

    Returning None is the fallback contract: the caller must draw the line as a
    bit image instead of sending bytes the printer cannot represent.

    Text is sanitized here as well as in the renderer: this function is the last
    place a string becomes printer bytes, so it is the last place a control
    character could become a command.
    """
    text = sanitize_text(text)
    if mode is TextMode.NATIVE_UTF8:
        return text.encode("utf-8")
    if mode is TextMode.CODEPAGE_1256:
        try:
            payload = text.encode("cp1256")
        except UnicodeEncodeError:
            return None
        return b"\x1bt" + bytes([page]) + payload + b"\x1bt\x00"
    return None
