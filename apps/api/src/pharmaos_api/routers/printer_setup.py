"""Printer setup: configure the counter's printer and prove Arabic prints.

Three endpoints, in the order a person uses them:

* ``GET  /printer``          — where this counter prints, and what the last test
                               showed. Never claims a printer works.
* ``GET  /printer/discover`` — the printers this till can see on its own network,
                               by name, so nobody types an IP address off a label.
* ``POST /printer/test``     — render a real Arabic receipt and send it.
* ``POST /printer/test/confirm`` — the owner says what came out of the paper.

The confirmation is a separate endpoint on purpose. Bytes accepted by a socket
is not the same fact as readable Arabic on a receipt, and only the person
holding the receipt can tell us which one happened. Readiness stays amber until
both exist, which is the whole point of the split.
"""

from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.audit import AuditAction
from pharmaos_api.config import get_settings
from pharmaos_api.db import get_session
from pharmaos_api.deps import get_current_user, require_permission
from pharmaos_api.errors import ApiError, ErrorCode, success_envelope
from pharmaos_api.models import Branch, Settings, User
from pharmaos_api.security import client_identity
from pharmaos_api.security.csrf import enforce_csrf
from pharmaos_api.services import (
    audit_service,
    printer_discovery,
    printer_test_service,
    till_printer_service,
)

router = APIRouter(prefix="/api/v1/printer", tags=["printer-setup"])

_view = Depends(require_permission("settings.view"))
_edit = Depends(require_permission("settings.edit"))

#: EGP is the only currency a first install trades in today; the symbol is what
#: the receipt prints next to an amount.
_CURRENCY_SYMBOLS = {"EGP": "ج.م"}


class PrinterIn(BaseModel):
    """The printer this counter prints on. The port is optional (9100 default)."""

    printer_host: str = Field(min_length=1, max_length=255)
    printer_port: int = Field(default=9100, ge=1, le=65535)
    label: str | None = Field(default=None, max_length=60)
    #: Optional: configure another counter's printer from the main till.
    client_address: str | None = Field(default=None, max_length=64)


class ConfirmationIn(BaseModel):
    """What the owner saw on the paper. Required — no default, no guessing."""

    printed_ok: bool


async def _target(session: AsyncSession) -> dict[str, Any]:
    """Where THIS counter prints: its own printer, else the device default.

    Resolved here rather than through ``printer_context`` because that middleware
    only binds the two POS print paths (a sale must not pay for a lookup on every
    request). A setup screen on the second counter must still print on the second
    counter's printer, so the lookup happens where it is needed.
    """
    cfg = get_settings()
    address = client_identity.effective_address()
    if address and not till_printer_service.reserved_address(address):
        row = await till_printer_service.get(session, address)
        if row is not None:
            return {
                "configured": True,
                "host": row.printer_host,
                "port": int(row.printer_port),
                "source": "this_till",
                "client_address": address,
            }
    return {
        "configured": bool(cfg.printer_host),
        "host": cfg.printer_host,
        "port": int(cfg.printer_port),
        "source": "device_default" if cfg.printer_host else None,
        "client_address": address,
    }


async def _branch_template(session: AsyncSession) -> tuple[str | None, str | None, str]:
    """The pharmacy name, branch name and currency symbol the receipt shows."""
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


@router.get("", dependencies=[_view])
async def printer_state(session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """The target plus the last test, with ``verified`` meaning verified."""
    target = await _target(session)
    status = await printer_test_service.status(session)
    return success_envelope({"target": target, "test": status})


@router.get("/discover", dependencies=[_view])
async def discover_printers(session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Printers on this till's own network, so the owner picks one by name.

    Read-only and harmless to repeat: a TCP handshake on the three printer ports
    of the machine's own /24, plus the printer's web page for a name. It writes
    nothing to any printer and changes nothing here — picking one is what saves
    the setting, and only the test print and the owner's confirmation claim that
    paper came out.

    No result is a normal answer, not an error: the printer being off, on another
    network, or cabled to nothing all look like this, and the screen says so.
    """
    target = await _target(session)
    host = target.get("host")
    port = target.get("port")
    result = await printer_discovery.discover(
        configured_host=str(host) if host else None,
        configured_port=int(port) if port else None,
    )
    return success_envelope(result.as_dict())


@router.post("/configure")
async def configure_printer(
    body: PrinterIn,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
    _: None = _edit,
) -> dict[str, Any]:
    """Save this counter's printer. No address to type: it is the caller's own.

    The address is what the gateway vouched for, so the counter that sets a
    printer is the counter that gets it — the setting survives a restart and no
    print call needs an override (multi-till design §7.4).
    """
    enforce_csrf(request)
    address = (body.client_address or client_identity.effective_address() or "").strip()
    if till_printer_service.reserved_address(address):
        raise ApiError(
            ErrorCode.VALIDATION_FAILED,
            422,
            message="The app could not tell which counter this is, so it cannot save a printer.",
        )
    row = await till_printer_service.set_for(
        session,
        address=address,
        host=body.printer_host,
        port=body.printer_port,
        label=body.label,
        actor=user,
    )
    # Link the printer to the named counter when one exists for this address.
    from pharmaos_api.services import till_service

    till = await till_service.get_by_address(session, address)
    if till is not None:
        await till_service.link_printer(session, till)
        await session.commit()
    return success_envelope(
        {
            "printer_host": row.printer_host,
            "printer_port": row.printer_port,
            "label": row.label,
            "client_address": row.client_address,
        }
    )


@router.post("/test")
async def run_test(
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
    _: None = _edit,
) -> dict[str, Any]:
    """Print a real Arabic receipt on this counter's printer."""
    enforce_csrf(request)
    cfg = get_settings()
    target = await _target(session)
    host = target["host"]
    if not host:
        # Nothing to print on. Saying so is the useful answer; a reachability
        # probe against nothing would be a fake green.
        raise ApiError(ErrorCode.PRINTER_NOT_CONFIGURED, 422)
    port = int(target["port"])
    timeout = min(float(cfg.printer_timeout_seconds), printer_test_service.PROBE_TIMEOUT_SECONDS)

    pharmacy_name, branch_name, symbol = await _branch_template(session)
    rendered = printer_test_service.build_test_receipt(
        pharmacy_name=pharmacy_name,
        branch_name=branch_name,
        currency_symbol=symbol,
        printer_model=cfg.printer_model,
    )
    try:
        sent = await printer_test_service.send(rendered, host=host, port=port, seconds=timeout)
    except OSError as exc:
        await printer_test_service.record_failure(
            session, host=host, port=port, detail=str(exc)[:300]
        )
        await audit_service.record(
            session,
            AuditAction.PRINTER_TEST_PRINTED,
            actor=user,
            entity_type="printer",
            entity_id=None,
            metadata={"ok": False, "host": host, "port": port, "error": str(exc)[:200]},
        )
        raise ApiError(ErrorCode.PRINTER_UNREACHABLE, 503) from exc

    await printer_test_service.record_sent(
        session, rendered=rendered, host=host, port=port, bytes_sent=sent["bytes"]
    )
    await audit_service.record(
        session,
        AuditAction.PRINTER_TEST_PRINTED,
        actor=user,
        entity_type="printer",
        entity_id=None,
        metadata={
            "ok": True,
            "host": host,
            "port": port,
            "bytes": sent["bytes"],
            "arabic_mode": printer_test_service.arabic_mode(rendered),
            "unsupported_chars": len(rendered.unsupported),
        },
    )
    status = await printer_test_service.status(session)
    return success_envelope(
        {
            "sent": True,
            "bytes": sent["bytes"],
            "seconds": sent["seconds"],
            # How Arabic reached the printer and whether any character had no
            # glyph (which prints as a visible box, so the paper is not right).
            "arabic_mode": printer_test_service.arabic_mode(rendered),
            "unsupported_chars": len(rendered.unsupported),
            "test": status,
        }
    )


@router.post("/test/confirm")
async def confirm_test(
    body: ConfirmationIn,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
    _: None = _edit,
) -> dict[str, Any]:
    """Record what the owner saw. ``printed_ok=false`` keeps the install unverified."""
    enforce_csrf(request)
    status = await printer_test_service.status(session)
    if not status["sent_at"]:
        # Nothing has been printed on this device, so there is nothing to confirm.
        raise ApiError(
            ErrorCode.VALIDATION_FAILED,
            409,
            message="Print a test receipt before confirming it.",
        )
    await printer_test_service.record_confirmation(session, printed_ok=body.printed_ok)
    await audit_service.record(
        session,
        AuditAction.PRINTER_TEST_CONFIRMED,
        actor=user,
        entity_type="printer",
        entity_id=None,
        metadata={"printed_ok": body.printed_ok, "target": status["target"]},
    )
    return success_envelope({"test": await printer_test_service.status(session)})


@router.get("/till-printer", dependencies=[_view])
async def current_till_printer(session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """This counter's own printer row, if it has one (settings shows it as such)."""
    address = client_identity.effective_address()
    if not address or till_printer_service.reserved_address(address):
        return success_envelope({"printer": None, "client_address": address})
    row = await till_printer_service.get(session, address)
    if row is None:
        return success_envelope({"printer": None, "client_address": address})
    return success_envelope(
        {
            "printer": {
                "client_address": row.client_address,
                "label": row.label,
                "printer_host": row.printer_host,
                "printer_port": row.printer_port,
            },
            "client_address": address,
        }
    )
