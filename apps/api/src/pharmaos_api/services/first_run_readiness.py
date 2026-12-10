"""First-run readiness: can this install sell a prescription-free item today?

The question this answers is the pharmacy owner's, not the installer's:
``readiness.check_readiness`` says "may this build serve at all?" (schema gate),
and ``operational_health`` says "is my system healthy right now?". Neither says
"is this counter ready to ring up a sale", which is what a person who just
installed PharmaOS needs to know before they trust it with a customer.

The rule that shapes this module: **never report ready without verifying**. Every
check is one of

* ``verified`` — the device confirmed it (a licence evaluated active, a till row
  exists, a test receipt was sent AND the owner confirmed the paper);
* ``pending`` — not done yet, and the screen knows which single action fixes it;
* ``failed`` — attempted and refused (a licence in tamper, a printer that did not
  answer);
* ``warning`` — true, honest, and not this device's to fix (ETA credentials the
  vendor supplies).

Nothing here is inferred from a file existing or a step having been reached: the
answer comes from the database, the licence runtime and the recorded test, and a
check that cannot be evaluated is ``pending`` with a reason, never ``verified``.

Bilingual rule (CLAUDE.md): this module returns machine facts and stable keys.
The Arabic lives in the UI dictionary, not here.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.models import Branch, Medication, User
from pharmaos_api.services import (
    backup_service,
    installation_state,
    operational_health,
    printer_test_service,
    till_printer_service,
    till_service,
)

#: Check keys — the UI owns their Arabic titles and the action each one offers.
CHECK_LICENSE = "license"
CHECK_DATABASE = "database"
CHECK_OWNER = "owner_account"
CHECK_BRANCH = "branch"
CHECK_TILL = "till"
CHECK_PRINTER = "printer"
CHECK_PRINTER_TEST = "printer_test"
CHECK_CATALOG = "catalog"
CHECK_BACKUP_KEY = "backup_key"
CHECK_TAX_CREDENTIALS = "tax_credentials"

VERIFIED = "verified"
PENDING = "pending"
FAILED = "failed"
WARNING = "warning"

#: The single action the screen offers for a check that is not verified. The UI
#: turns each into a button that goes to the one place that fixes it.
ACTION_ACTIVATE = "activate_license"
ACTION_REPAIR_DATABASE = "repair_database"
ACTION_CREATE_OWNER = "create_owner"
ACTION_CREATE_BRANCH = "create_branch"
ACTION_CREATE_TILL = "create_till"
ACTION_SET_PRINTER = "set_printer"
ACTION_TEST_PRINT = "test_print"
ACTION_IMPORT_CATALOG = "import_catalog"
ACTION_EXPORT_BACKUP_KEY = "export_backup_key"
ACTION_CONTACT_SUPPLIER = "contact_supplier"


def _check(
    key: str,
    status: str,
    *,
    blocking: bool = True,
    action: str | None = None,
    facts: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "key": key,
        "status": status,
        "blocking": blocking,
        "action": action if status != VERIFIED else None,
        "facts": facts or {},
    }


async def _license_check() -> dict[str, Any]:
    from pharmaos_api.licensing import runtime

    state = runtime.get_state()
    if state is None:
        # Fail-closed: the licence has not been evaluated, which is not the same
        # as "fine". A screen that guesses here is the false green this forbids.
        return _check(CHECK_LICENSE, PENDING, action=ACTION_ACTIVATE)
    facts: dict[str, Any] = {
        "status": state.status,
        "days_left": state.days_left,
        "needs_activation": state.needs_activation,
    }
    if state.status in (runtime.STATUS_ACTIVE, runtime.STATUS_GRACE):
        # Grace is usable but expiring; active-inside-the-renewal-window warns.
        # A warning keeps the install usable and keeps the screen off green,
        # which is the honest pair for "works today, expires soon".
        status = WARNING if (state.warning or state.status == runtime.STATUS_GRACE) else VERIFIED
        return _check(CHECK_LICENSE, status, action=ACTION_ACTIVATE, facts=facts)
    return _check(CHECK_LICENSE, FAILED, action=ACTION_ACTIVATE, facts=facts)


async def _database_check() -> dict[str, Any]:
    from pharmaos_api.services.readiness import check_readiness

    report = await check_readiness()
    if report.get("status") == "ready":
        return _check(CHECK_DATABASE, VERIFIED, facts={"schema": report.get("schema")})
    return _check(
        CHECK_DATABASE,
        FAILED,
        action=ACTION_REPAIR_DATABASE,
        facts={
            "reason": report.get("reason"),
            "schema": report.get("schema"),
            "expected_schema": report.get("expected_schema"),
        },
    )


async def _counts(session: AsyncSession) -> dict[str, int]:
    users = int((await session.execute(select(func.count()).select_from(User))).scalar_one())
    branches = int((await session.execute(select(func.count()).select_from(Branch))).scalar_one())
    medications = int(
        (
            await session.execute(
                select(func.count()).select_from(Medication).where(Medication.is_deleted.is_(False))
            )
        ).scalar_one()
    )
    return {"users": users, "branches": branches, "medications": medications}


async def _till_check(session: AsyncSession) -> dict[str, Any]:
    """At least one counter in service, anywhere in the pharmacy.

    Not per-branch on purpose: readiness answers "can this device sell", and a
    till named in any branch of this device can. A chain that wants a per-branch
    view gets it from the till list, not from the first-run gate.
    """
    active = await till_service.active_count(session)
    facts = {"active_tills": active}
    if active > 0:
        return _check(CHECK_TILL, VERIFIED, facts=facts)
    return _check(CHECK_TILL, PENDING, action=ACTION_CREATE_TILL, facts=facts)


async def _printer_check(session: AsyncSession) -> dict[str, Any]:
    """Is a printer configured for the counter that is asking?"""
    from pharmaos_api.config import get_settings
    from pharmaos_api.security import client_identity

    settings = get_settings()
    address = client_identity.effective_address()
    configured = bool(settings.printer_host)
    source = "device_default" if configured else None
    if address and not till_printer_service.reserved_address(address):
        row = await till_printer_service.get(session, address)
        if row is not None:
            configured, source = True, "this_till"
    facts = {
        "configured": configured,
        "source": source,
        "host": settings.printer_host if configured else None,
        "port": int(settings.printer_port) if configured else None,
    }
    if configured:
        return _check(CHECK_PRINTER, VERIFIED, facts=facts)
    return _check(CHECK_PRINTER, PENDING, action=ACTION_SET_PRINTER, facts=facts)


async def _printer_test_check(session: AsyncSession, printer_configured: bool) -> dict[str, Any]:
    state = await printer_test_service.status(session)
    facts = {
        "verdict": state["verdict"],
        "reason": state["reason"],
        "arabic_mode": state["arabic_mode"],
        "confirmed_at": state["confirmed_at"],
        "unsupported_chars": state["unsupported_chars"],
        "target": state["target"],
    }
    if state["verified"]:
        return _check(CHECK_PRINTER_TEST, VERIFIED, facts=facts)
    if not printer_configured:
        # Nothing to print on yet; the printer check already carries the action.
        return _check(CHECK_PRINTER_TEST, PENDING, action=None, facts=facts)
    if state["reason"] == "send_failed":
        return _check(CHECK_PRINTER_TEST, FAILED, action=ACTION_TEST_PRINT, facts=facts)
    return _check(CHECK_PRINTER_TEST, PENDING, action=ACTION_TEST_PRINT, facts=facts)


async def _tax_check() -> dict[str, Any]:
    """ETA/EDA credentials: legally required, supplied by the vendor, not by us.

    Non-blocking on purpose, and never green on its own: the owner has to know
    that a sale will queue its e-receipt until real credentials are installed.
    """
    services: dict[str, Any] = operational_health.service_state()
    eta: dict[str, Any] = services["eta"]
    eda: dict[str, Any] = services["eda"]
    eta_ready = eta["mode"] == "credentials_configured"
    eda_ready = eda["mode"] == "channel_configured"
    facts = {"eta": eta["mode"], "eda": eda["mode"]}
    if eta_ready and eda_ready:
        return _check(CHECK_TAX_CREDENTIALS, VERIFIED, blocking=False, facts=facts)
    return _check(
        CHECK_TAX_CREDENTIALS, WARNING, blocking=False, action=ACTION_CONTACT_SUPPLIER, facts=facts
    )


async def build(session: AsyncSession) -> dict[str, Any]:
    """The whole first-run picture, plus the one next action to offer."""
    counts = await _counts(session)

    owner = (
        _check(CHECK_OWNER, VERIFIED, facts={"users": counts["users"]})
        if counts["users"] > 0
        else _check(CHECK_OWNER, PENDING, action=ACTION_CREATE_OWNER, facts={"users": 0})
    )
    branch = (
        _check(CHECK_BRANCH, VERIFIED, facts={"branches": counts["branches"]})
        if counts["branches"] > 0
        else _check(CHECK_BRANCH, PENDING, action=ACTION_CREATE_BRANCH, facts={"branches": 0})
    )
    catalog = (
        _check(CHECK_CATALOG, VERIFIED, facts={"medications": counts["medications"]})
        if counts["medications"] > 0
        else _check(CHECK_CATALOG, PENDING, action=ACTION_IMPORT_CATALOG, facts={"medications": 0})
    )
    from pharmaos_api.security import keystore

    key_exported = keystore.backup_key_exported()
    backup_key = (
        _check(CHECK_BACKUP_KEY, VERIFIED)
        if key_exported
        else _check(CHECK_BACKUP_KEY, PENDING, action=ACTION_EXPORT_BACKUP_KEY)
    )

    printer = await _printer_check(session)
    checks = [
        await _database_check(),
        await _license_check(),
        owner,
        branch,
        await _till_check(session),
        printer,
        await _printer_test_check(session, bool(printer["facts"].get("configured"))),
        catalog,
        backup_key,
        await _tax_check(),
    ]

    state = await installation_state.get_all(session)
    blocking_open = [c for c in checks if c["blocking"] and c["status"] in (PENDING, FAILED)]
    warnings = [c for c in checks if c["status"] == WARNING]
    if blocking_open:
        overall = "not_ready"
    elif warnings:
        overall = "ready_with_warnings"
    else:
        overall = "ready"

    # One action at a time, in the order a person would actually do them: the
    # licence first (nothing else is reachable without it), then the counter,
    # then the printer it prints on, then the goods, then the final check.
    next_action = None
    for check in checks:
        if check["blocking"] and check["status"] in (PENDING, FAILED) and check["action"]:
            next_action = check["action"]
            break

    return {
        "overall": overall,
        "ready": overall != "not_ready",
        "setup_complete": state.get("setup_complete") == "1",
        "schema_version": backup_service.SUPPORTED_SCHEMA_VERSION,
        "checks": checks,
        "open_blocking": [c["key"] for c in blocking_open],
        "warnings": [c["key"] for c in warnings],
        "next_action": next_action,
    }


async def blocking_open(session: AsyncSession) -> list[str]:
    """Keys of the blocking checks that are not verified (for the finish gate)."""
    report = await build(session)
    return list(report["open_blocking"])
