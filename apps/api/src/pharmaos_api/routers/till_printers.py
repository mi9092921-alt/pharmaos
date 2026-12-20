"""Per-till printer settings (multi-till, docs/multi-till-lan-design-ar.md §7.4).

Reads require ``settings.view`` (super_admin + branch_manager), mutations require
``settings.edit`` (super_admin) and CSRF, and every mutation audits
``settings.changed`` — this is device configuration, so it follows the config
router's rules exactly.

The caller's own address is reported so the settings screen can offer "set THIS
till's printer" without asking the user for an IP they do not know.
"""

from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.audit import AuditAction
from pharmaos_api.config import get_settings
from pharmaos_api.db import get_session
from pharmaos_api.deps import get_current_user, require_permission
from pharmaos_api.errors import ApiError, ErrorCode, success_envelope
from pharmaos_api.models import TillPrinter, User
from pharmaos_api.security import client_identity
from pharmaos_api.security.csrf import enforce_csrf
from pharmaos_api.services import audit_service, printer_test_service, till_printer_service

router = APIRouter(prefix="/api/v1/till-printers", tags=["till-printers"])

_view = Depends(require_permission("settings.view"))
_edit = Depends(require_permission("settings.edit"))


def _row(printer: TillPrinter) -> dict[str, Any]:
    return {
        "client_address": printer.client_address,
        "till_id": str(printer.till_id) if printer.till_id else None,
        "label": printer.label,
        "printer_host": printer.printer_host,
        "printer_port": printer.printer_port,
        "updated_at": printer.updated_at.isoformat() if printer.updated_at else None,
    }


class TillPrinterIn(BaseModel):
    """One till's printer. The port defaults to the ESC/POS network port."""

    printer_host: str = Field(min_length=1, max_length=255)
    printer_port: int = Field(default=till_printer_service.DEFAULT_PRINTER_PORT, ge=1, le=65535)
    label: str | None = Field(default=None, max_length=60)


@router.get("", dependencies=[_view])
async def list_till_printers(session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Every till with its own printer, plus the device default it falls back to."""
    cfg = get_settings()
    printers = await till_printer_service.list_all(session)
    return success_envelope(
        {
            "client_address": client_identity.effective_address(),
            "device_default": {
                "printer_host": cfg.printer_host,
                "printer_port": cfg.printer_port,
            },
            "items": [_row(printer) for printer in printers],
        }
    )


@router.put("/{address}", dependencies=[_edit])
async def set_till_printer(
    address: str,
    body: TillPrinterIn,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """Give one till its own printer. Survives restarts; no print call needs an override."""
    enforce_csrf(request)
    key = till_printer_service.normalise_address(address)
    if till_printer_service.reserved_address(key):
        # "unknown"/loopback-as-hostname is every unidentified caller at once —
        # one row for it would point them all at one printer.
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="That is not a till address.")
    printer = await till_printer_service.set_for(
        session,
        address=key,
        host=body.printer_host,
        port=body.printer_port,
        label=body.label,
        actor=user,
    )
    return success_envelope(_row(printer))


@router.delete("/{address}", dependencies=[_edit])
async def clear_till_printer(
    address: str,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """Drop a till's printer so it prints on the device default again."""
    enforce_csrf(request)
    cleared = await till_printer_service.clear_for(session, address=address, actor=user)
    return success_envelope({"cleared": cleared})


@router.post("/{address}/test")
async def test_till_printer(
    address: str,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
    _: None = _edit,
) -> dict[str, Any]:
    """Print a real Arabic receipt on one till's printer.

    The device's own test print (``POST /printer/test``) can only reach the
    printer of the machine that asks, so an admin setting up the second counter
    had no way to prove it short of walking to that counter. This sends the same
    receipt a sale renders to that till's printer and reports what happened:
    bytes accepted, how Arabic reached the paper, and how many characters had no
    glyph (each of those prints as a visible box, so the paper is not right).

    It is not a reachability ping and it does not claim the paper was readable.
    Only a person holding the receipt can say that, which is why the device's own
    setup flow keeps its separate confirmation step; this endpoint records the
    attempt in the audit log instead of pretending to a verdict it cannot reach.
    """
    enforce_csrf(request)
    key = till_printer_service.normalise_address(address)
    if till_printer_service.reserved_address(key):
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="That is not a till address.")
    printer = await till_printer_service.for_address(session, key)
    if printer is None:
        raise ApiError(
            ErrorCode.PRINTER_NOT_CONFIGURED,
            422,
            message="That till has no printer yet.",
        )
    cfg = get_settings()
    timeout = min(float(cfg.printer_timeout_seconds), printer_test_service.PROBE_TIMEOUT_SECONDS)
    host = printer.printer_host
    port = int(printer.printer_port)
    pharmacy_name, branch_name, symbol = await printer_test_service.branch_template(session)
    rendered = printer_test_service.build_test_receipt(
        pharmacy_name=pharmacy_name,
        branch_name=branch_name,
        currency_symbol=symbol,
        printer_model=cfg.printer_model,
    )
    try:
        sent = await printer_test_service.send(rendered, host=host, port=port, seconds=timeout)
    except OSError as exc:
        await audit_service.record(
            session,
            AuditAction.PRINTER_TEST_PRINTED,
            actor=user,
            entity_type="till_printer",
            entity_id=printer.id,
            metadata={
                "ok": False,
                "client_address": printer.client_address,
                "host": host,
                "port": port,
                "error": str(exc)[:200],
            },
        )
        await session.commit()
        raise ApiError(ErrorCode.PRINTER_UNREACHABLE, 503) from exc

    await audit_service.record(
        session,
        AuditAction.PRINTER_TEST_PRINTED,
        actor=user,
        entity_type="till_printer",
        entity_id=printer.id,
        metadata={
            "ok": True,
            "client_address": printer.client_address,
            "host": host,
            "port": port,
            "bytes": sent["bytes"],
            "arabic_mode": printer_test_service.arabic_mode(rendered),
            "unsupported_chars": len(rendered.unsupported),
        },
    )
    await session.commit()
    return success_envelope(
        {
            "sent": True,
            "client_address": printer.client_address,
            "host": host,
            "port": port,
            "bytes": sent["bytes"],
            "seconds": sent["seconds"],
            "arabic_mode": printer_test_service.arabic_mode(rendered),
            "unsupported_chars": len(rendered.unsupported),
        }
    )
