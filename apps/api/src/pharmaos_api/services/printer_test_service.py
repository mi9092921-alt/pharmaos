"""The printer test print: proof that Arabic comes out of the paper, not a ping.

Why this is not a reachability probe: ``operational_health.printer_section``
opens a TCP connection and is explicit that it never prints, because a health
badge must not eject paper. A pharmacy owner setting up a till needs the other
thing — a real receipt, with Arabic on it, that they can hold up and read. A
green "printer reachable" badge on an install whose Arabic prints as boxes is
exactly the false green this project forbids.

So the test does three separate things and keeps them separate:

1. It renders a real receipt through the same renderer a sale uses, with Arabic
   lines, and reports how Arabic reached the printer (raster, or firmware
   codepage when the model is hardware-verified) and whether any character had
   no glyph (a box on the paper).
2. It sends those bytes to the configured printer and records that the bytes
   were accepted.
3. It asks the human. "The bytes were accepted" is not "the paper is readable":
   only the person holding the receipt can say that, so the confirmation is a
   separate, recorded step and readiness stays amber until it happens.

What this cannot prove, stated rather than hidden: that the printer was
actually loaded with paper, that the paper is thermal, or that the cut and the
drawer pulse did what they should. Those need eyes on the device, which is why
step 3 exists instead of a claim.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import time
from decimal import Decimal
from typing import Any

from pharmaos_api.printing.capabilities import TextMode, resolve_printer
from pharmaos_api.printing.escpos import (
    ReceiptData,
    ReceiptLine,
    RenderedReceipt,
    render_receipt,
    send_raw,
)

#: installation_state keys this feature owns. They live beside setup_complete
#: because they are device first-run state, not business settings: a restored
#: database brings them back with the rest of the device's state.
KEY_SENT = "printer_test_sent_at"
KEY_TARGET = "printer_test_target"
KEY_BYTES = "printer_test_bytes"
KEY_MODES = "printer_test_modes"
KEY_UNSUPPORTED = "printer_test_unsupported"
KEY_CONFIRMED = "printer_test_confirmed"
KEY_CONFIRMED_AT = "printer_test_confirmed_at"
KEY_ERROR = "printer_test_error"

#: The printer answers within this long or it is not answering at all. Kept
#: short because the owner is standing at the counter waiting for paper.
PROBE_TIMEOUT_SECONDS = 5.0


def build_test_receipt(
    *,
    pharmacy_name: str | None,
    branch_name: str | None,
    currency_symbol: str = "ج.م",
    printer_model: str | None = None,
) -> RenderedReceipt:
    """A receipt that exercises every Arabic path a real one uses.

    Deliberately a real receipt shape, not a "test page": the header block
    (centred, double-size pharmacy name), the body (right-aligned item lines with
    an amount row), the totals block, and the footer. If the pharmacy's actual
    receipts break, this breaks the same way.
    """
    data = ReceiptData(
        pharmacy_name=(pharmacy_name or "").strip() or "صيدلية تجربة",
        branch_name=(branch_name or "").strip() or "فرع تجربة",
        invoice_number="تجربة الطباعة",
        created_at_display="ورقة اختبار — لا تُسلَّم للعميل",
        lines=[
            ReceiptLine(
                name="دواء تجريبي للطباعة",
                quantity=Decimal("1"),
                unit_name="علبة",
                line_total=Decimal("25.00"),
            ),
            ReceiptLine(
                name="فيتامين د ٣ — ٥٠٠٠٠ وحدة",
                quantity=Decimal("2"),
                unit_name="شريط",
                line_total=Decimal("40.00"),
            ),
        ],
        subtotal=Decimal("65.00"),
        discount=Decimal("0"),
        total=Decimal("65.00"),
        currency_symbol=currency_symbol,
        thank_you_message="شكراً لتعاملكم معنا",
        address="شارع تجريبي ١٢",
        phone="01000000000",
        show_signature=False,
        qr_content="PHARMAOS-PRINTER-TEST",
        extra_lines=["إذا قرأت هذه الأسطر بالعربية فالطابعة جاهزة"],
    )
    return render_receipt(
        data,
        # No drawer pulse: a setup test must not kick the cash drawer open.
        open_drawer=False,
        printer=resolve_printer(printer_model),
    )


def arabic_mode(rendered: RenderedReceipt) -> str:
    """How Arabic reached the printer, in one word for the screen.

    ``raster`` is the safe answer (we drew the letters); the firmware modes only
    appear for a model the hardware matrix has verified.
    """
    for mode in (TextMode.RASTER, TextMode.CODEPAGE_1256, TextMode.NATIVE_UTF8):
        if mode in rendered.modes:
            return str(mode)
    return str(TextMode.PLAIN)


#: EGP is the only currency a first install trades in today; the symbol is what
#: the receipt prints next to an amount.
_CURRENCY_SYMBOLS = {"EGP": "ج.م"}


async def branch_template(session: Any) -> tuple[str | None, str | None, str]:
    """The pharmacy name, branch name and currency symbol a receipt shows.

    Shared by this device's own test print and by an admin testing another
    counter's printer: both must render what a real sale renders, or the test
    proves the wrong thing.
    """
    from sqlalchemy import select

    from pharmaos_api.models import Branch, Settings

    branch = (
        await session.execute(
            select(Branch).where(Branch.is_deleted.is_(False)).order_by(Branch.created_at).limit(1)
        )
    ).scalar_one_or_none()
    if branch is None:
        return None, None, "ج.م"
    template = (
        await session.execute(
            select(Settings).where(Settings.branch_id == branch.id, Settings.is_deleted.is_(False))
        )
    ).scalar_one_or_none()
    pharmacy_name = template.pharmacy_name if template is not None else None
    symbol = _CURRENCY_SYMBOLS.get(branch.currency_code, branch.currency_code)
    return pharmacy_name, branch.name, symbol


async def send(
    rendered: RenderedReceipt, *, host: str, port: int, seconds: float
) -> dict[str, Any]:
    """Send the bytes. Raises OSError when the printer does not answer."""
    started = time.monotonic()
    await asyncio.to_thread(send_raw, rendered.payload, host=host, port=port, timeout=seconds)
    return {
        "bytes": len(rendered.payload),
        "seconds": round(time.monotonic() - started, 3),
    }


def _now_iso() -> str:
    return dt.datetime.now(dt.UTC).isoformat()


async def record_sent(
    session: Any,
    *,
    rendered: RenderedReceipt,
    host: str,
    port: int,
    bytes_sent: int,
) -> None:
    """Store the attempt. A new print invalidates the old confirmation.

    That reset is the point: the owner confirmed the PREVIOUS paper. After a new
    test the device is unverified again until they confirm again.
    """
    from pharmaos_api.services import installation_state

    await installation_state.set_values(
        session,
        {
            KEY_SENT: _now_iso(),
            KEY_TARGET: f"{host}:{port}",
            KEY_BYTES: str(bytes_sent),
            KEY_MODES: arabic_mode(rendered),
            KEY_UNSUPPORTED: str(len(rendered.unsupported)),
            # "" means "sent, nobody has been asked yet" — distinct from "0",
            # which is the owner saying the paper was wrong.
            KEY_CONFIRMED: "",
            KEY_CONFIRMED_AT: "",
            KEY_ERROR: "",
        },
    )


async def record_failure(session: Any, *, host: str, port: int, detail: str) -> None:
    from pharmaos_api.services import installation_state

    await installation_state.set_values(
        session,
        {
            KEY_SENT: "",
            KEY_TARGET: f"{host}:{port}",
            KEY_BYTES: "0",
            KEY_CONFIRMED: "",
            KEY_CONFIRMED_AT: "",
            # The owner-facing screen never shows this string: it is the
            # technical detail kept for support. The screen shows the Arabic
            # guidance for the error code.
            KEY_ERROR: detail[:500],
        },
    )


async def record_confirmation(session: Any, *, printed_ok: bool) -> None:
    from pharmaos_api.services import installation_state

    await installation_state.set_values(
        session,
        {
            KEY_CONFIRMED: "1" if printed_ok else "0",
            KEY_CONFIRMED_AT: _now_iso() if printed_ok else "",
        },
    )


async def status(session: Any) -> dict[str, Any]:
    """What the device knows about its printer test, honestly labelled.

    ``verified`` is true only for a sent test that the owner then confirmed.
    Everything else — never tested, sent but unconfirmed, sent and confirmed
    "no", send failed — is unverified, with the reason the screen needs.
    """
    from pharmaos_api.services import installation_state

    state = await installation_state.get_all(session)
    sent_at = state.get(KEY_SENT) or None
    confirmed = state.get(KEY_CONFIRMED) or ""
    error = state.get(KEY_ERROR) or None
    unsupported = state.get(KEY_UNSUPPORTED)

    if sent_at and confirmed == "1":
        verdict, reason = "verified", None
    elif sent_at and confirmed == "0":
        verdict, reason = "unverified", "owner_said_no"
    elif sent_at:
        verdict, reason = "unverified", "not_confirmed"
    elif error:
        verdict, reason = "unverified", "send_failed"
    else:
        verdict, reason = "unverified", "never_tested"

    return {
        "verified": verdict == "verified",
        "verdict": verdict,
        "reason": reason,
        "sent_at": sent_at,
        "target": state.get(KEY_TARGET) or None,
        "bytes": int(state.get(KEY_BYTES) or 0),
        "arabic_mode": state.get(KEY_MODES) or None,
        "unsupported_chars": int(unsupported) if unsupported else 0,
        "confirmed": None if not sent_at else confirmed == "1",
        "confirmed_at": state.get(KEY_CONFIRMED_AT) or None,
        "last_error": error,
    }
