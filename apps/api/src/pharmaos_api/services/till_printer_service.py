"""Which printer each till prints on (multi-till, docs/multi-till-lan-design-ar.md §7.4).

The gap this closes: ``printer_host`` was a device-wide .env value with a
per-request override, so a second counter printed on the first till's printer
unless every single print call carried an override — and nothing a till set
survived a restart. A till in this product is a browser on the pharmacy LAN, and
the identity it has today is the address the till gateway vouches for
(``security/client_identity.py``), so the setting is a row keyed by that address:
it belongs to the till, it survives restarts, and it needs no override.

Read path: ``TillPrinterMiddleware`` resolves the caller's till once for the two
endpoints that print and binds a ``PrinterTarget`` in ``printer_context``;
``config.get_settings()`` folds it into the settings the endpoint sees. Write
path: this module (``PUT``/``DELETE /api/v1/till-printers/{address}``), audited
as ``settings.changed`` because that is what it is.

Known limit, written down rather than hidden: the key is an address, so a till
whose address changes needs its row re-pointed (a DHCP reservation on the
pharmacy router is the operational answer, same as the till gateway's allowlist).
"""

import re
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.audit import AuditAction
from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import TillPrinter, User
from pharmaos_api.printer_context import PrinterTarget
from pharmaos_api.services import audit_service

DEFAULT_PRINTER_PORT = 9100
# An address, not a hostname: the loopback peers the API actually sees plus any
# IPv4/IPv6 literal (the gateway stamps the address it saw).
_ADDRESS_RE = re.compile(r"^[0-9A-Za-z:.\-]{1,64}$")
_RESERVED_ADDRESSES = frozenset({"unknown", "localhost", "testclient"})


def normalise_address(address: str) -> str:
    """The till key, validated. Never a URL, a hostname or a path fragment."""
    candidate = (address or "").strip()
    if not _ADDRESS_RE.match(candidate):
        raise ApiError(
            ErrorCode.VALIDATION_FAILED, 422, message="Till address is not a valid address."
        )
    return candidate.lower()


def _validate_target(host: str, port: int) -> tuple[str, int]:
    candidate = (host or "").strip()
    if not candidate:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Printer host is required.")
    if not (1 <= int(port) <= 65535):
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Printer port must be 1-65535.")
    return candidate, int(port)


def target(printer: TillPrinter | None) -> PrinterTarget | None:
    """The request-scoped target for a till row, or None to keep the device default."""
    if printer is None:
        return None
    return PrinterTarget(
        host=printer.printer_host, port=printer.printer_port, till_address=printer.client_address
    )


async def get_by_till(session: AsyncSession, till_id: uuid.UUID) -> TillPrinter | None:
    """The printer of one registered counter, whatever address it has today."""
    return (
        await session.execute(
            select(TillPrinter).where(
                TillPrinter.till_id == till_id, TillPrinter.is_deleted.is_(False)
            )
        )
    ).scalar_one_or_none()


async def _registered_till(session: AsyncSession, address: str) -> Any:
    """The counter registered at this address, if any (a local import: the
    registry service imports this module for its address rules)."""
    from pharmaos_api.services import till_service

    return await till_service.get_by_address(session, address)


async def for_address(session: AsyncSession, address: str) -> TillPrinter | None:
    """The printer for the counter at this address — the registry link first.

    The address is the part that moves: a counter the router renumbers keeps its
    printer, and the address it left behind stops pointing at it. Without the
    link, a renumbered counter prints on whatever printer the old address now
    belongs to, which is the wrong-counter failure this milestone closes.
    """
    key = normalise_address(address)
    till = await _registered_till(session, key)
    if till is not None:
        row = await get_by_till(session, till.id)
        if row is not None:
            return row
    return await get(session, key)


async def get(session: AsyncSession, address: str) -> TillPrinter | None:
    key = normalise_address(address)
    return (
        await session.execute(
            select(TillPrinter).where(
                TillPrinter.client_address == key, TillPrinter.is_deleted.is_(False)
            )
        )
    ).scalar_one_or_none()


async def list_all(session: AsyncSession) -> list[TillPrinter]:
    return list(
        (
            await session.execute(
                select(TillPrinter)
                .where(TillPrinter.is_deleted.is_(False))
                .order_by(TillPrinter.client_address)
            )
        )
        .scalars()
        .all()
    )


async def set_for(
    session: AsyncSession,
    *,
    address: str,
    host: str,
    port: int = DEFAULT_PRINTER_PORT,
    label: str | None = None,
    actor: User,
) -> TillPrinter:
    """Create or replace one till's printer. Idempotent — the row is the setting.

    The counter is looked up first: a till that already has a printer row keeps
    that row (and its address follows the counter), so renumbering a till moves
    its setting with it instead of leaving a row behind on the old address.
    """
    key = normalise_address(address)
    printer_host, printer_port = _validate_target(host, port)
    till = await _registered_till(session, key)
    row = await get_by_till(session, till.id) if till is not None else None
    if row is None:
        row = await get(session, key)
    if row is None:
        row = TillPrinter(
            client_address=key,
            label=(label or "").strip() or None,
            printer_host=printer_host,
            printer_port=printer_port,
        )
        row.created_by = actor.id
        row.updated_by = actor.id
        session.add(row)
    else:
        row.printer_host = printer_host
        row.printer_port = printer_port
        if label is not None:
            row.label = label.strip() or None
        row.updated_by = actor.id
    if till is not None:
        # One live printer per address and one per counter: a row still sitting
        # on this address for a different counter can only misroute, so it is
        # released (recorded, not erased).
        stale = await get(session, key)
        if stale is not None and stale.id != row.id:
            stale.is_deleted = True
            stale.updated_by = actor.id
            await session.flush()
        row.till_id = till.id
        row.client_address = key
    await session.flush()
    await audit_service.record(
        session,
        AuditAction.SETTINGS_CHANGED,
        actor=actor,
        entity_type="till_printer",
        entity_id=row.id,
        metadata={
            "action": "till_printer_set",
            "client_address": key,
            "printer_host": printer_host,
            "printer_port": printer_port,
        },
    )
    await session.commit()
    await session.refresh(row)
    return row


async def clear_for(session: AsyncSession, *, address: str, actor: User) -> bool:
    """Drop a till's printer so it falls back to the device default."""
    key = normalise_address(address)
    row = await for_address(session, key)
    if row is None:
        return False
    row.is_deleted = True
    row.updated_by = actor.id
    await audit_service.record(
        session,
        AuditAction.SETTINGS_CHANGED,
        actor=actor,
        entity_type="till_printer",
        entity_id=row.id,
        metadata={"action": "till_printer_cleared", "client_address": key},
    )
    await session.commit()
    return True


def reserved_address(address: str) -> bool:
    """True for the values that are not real till addresses (a client that is not
    behind the gateway, an unidentified peer) — settings may not create rows for
    them because every such caller would share one printer."""
    return address.strip().lower() in _RESERVED_ADDRESSES
