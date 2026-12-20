"""The first-run readiness screen: ready means verified, not "we got here".

The gap: the only "is it done?" answer on a device was ``setup-status`` — a CLI
JSON blob that counts users and branches. It said nothing about a licence, a
till, a printer that actually prints, or a catalog to sell from, and it could
report success on an install nobody could sell on.

These tests pin the rule that makes the screen trustworthy: every check reports
``verified`` only from evidence the device holds, and the finish gate refuses
while anything blocking is open. The last test walks the whole first run and
proves the green state is reachable only after all of it.

Windows/physical limits are not simulated here: no test claims a real printer
printed paper — that is the owner's confirmation, recorded as such.
"""

from collections.abc import AsyncIterator

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.config import get_settings
from pharmaos_api.db import get_session_factory
from pharmaos_api.security import keystore
from pharmaos_api.services import installation_state, printer_test_service
from tests.test_catalog_import_jobs import _workbook_bytes
from tests.test_printer_test import RASTER_PREFIX  # noqa: F401  (documented above)
from tests.test_printing_m9 import _full_settings, branch
from tests.test_till_printers import FakePrinter, _admin_login

# pytest resolves fixtures by name, so a test signature may take `branch` as a
# parameter; naming it here keeps that from reading as a redefinition.
REEXPORTED_FIXTURES = (branch,)

TILL_ONE = "127.0.0.1"


@pytest.fixture(autouse=True)
async def _clean_device_state() -> AsyncIterator[None]:
    """First-run state is device state on a shared database: reset it around each test."""

    async def _clear() -> None:
        async with get_session_factory()() as session:
            await session.execute(text("UPDATE till_printers SET till_id = NULL"))
            await session.execute(text("DELETE FROM till_printers"))
            await session.execute(text("DELETE FROM tills"))
            await session.execute(text("DELETE FROM catalog_import_jobs"))
            await installation_state.set_values(
                session,
                {
                    "setup_complete": "0",
                    "last_completed_step": "none",
                    **{
                        printer_test_service.KEY_SENT: "",
                        printer_test_service.KEY_TARGET: "",
                        printer_test_service.KEY_BYTES: "0",
                        printer_test_service.KEY_MODES: "",
                        printer_test_service.KEY_UNSUPPORTED: "0",
                        printer_test_service.KEY_CONFIRMED: "",
                        printer_test_service.KEY_CONFIRMED_AT: "",
                        printer_test_service.KEY_ERROR: "",
                    },
                },
            )
            await session.commit()

    await _clear()
    yield
    await _clear()


@pytest.fixture(autouse=True)
def _settings_cache() -> AsyncIterator[None]:
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _check(report: dict, key: str) -> dict:
    return next(c for c in report["checks"] if c["key"] == key)


async def test_a_bare_device_is_not_ready_and_says_what_is_missing(
    client: httpx.AsyncClient, seeded_user: dict[str, str]
) -> None:
    await _admin_login(client, seeded_user)
    r = await client.get("/api/v1/setup/readiness")
    assert r.status_code == 200, r.text
    report = r.json()["data"]

    assert report["overall"] == "not_ready"
    assert report["ready"] is False
    # The schema and the licence are the two things this test device does have.
    assert _check(report, "database")["status"] == "verified"
    assert _check(report, "license")["status"] == "verified"
    # Everything a person still has to do, with ONE next action offered.
    assert _check(report, "till")["status"] == "pending"
    assert _check(report, "printer")["status"] == "pending"
    assert _check(report, "printer_test")["status"] == "pending"
    # The catalog may already hold products on this shared database; either way
    # the check must be one of the two honest answers, never a guess.
    assert _check(report, "catalog")["status"] in ("verified", "pending")
    assert report["next_action"] == "create_till"
    assert "till" in report["open_blocking"]


async def test_finishing_is_refused_while_something_blocking_is_open(
    client: httpx.AsyncClient, seeded_user: dict[str, str]
) -> None:
    csrf = await _admin_login(client, seeded_user)
    r = await client.post("/api/v1/setup/finish", headers={"X-CSRF-Token": csrf})
    assert r.status_code == 409
    body = r.json()["error"]
    assert body["code"] == "E-SET-002"
    assert "till" in body["details"]["open"]

    async with get_session_factory()() as session:
        assert await installation_state.is_setup_complete(session) is False


async def test_a_sent_but_unconfirmed_print_keeps_the_install_amber(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch,
    seeded_user: dict[str, str],
) -> None:
    """Bytes accepted is not paper verified: the owner's answer is required."""
    db_session.add(_full_settings(branch.id))
    await db_session.commit()
    printer = await FakePrinter().start()
    try:
        csrf = await _admin_login(client, seeded_user)
        await client.post(
            "/api/v1/printer/configure",
            headers={"X-CSRF-Token": csrf},
            json={"printer_host": "127.0.0.1", "printer_port": printer.port},
        )
        await client.post("/api/v1/printer/test", headers={"X-CSRF-Token": csrf})

        report = (await client.get("/api/v1/setup/readiness")).json()["data"]
        assert _check(report, "printer")["status"] == "verified"
        test_check = _check(report, "printer_test")
        assert test_check["status"] == "pending"
        assert test_check["facts"]["reason"] == "not_confirmed"

        await client.post(
            "/api/v1/printer/test/confirm",
            headers={"X-CSRF-Token": csrf},
            json={"printed_ok": True},
        )
        report = (await client.get("/api/v1/setup/readiness")).json()["data"]
        assert _check(report, "printer_test")["status"] == "verified"
    finally:
        await printer.stop()


async def test_the_whole_first_run_ends_on_a_verified_ready_state(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch,
    seeded_user: dict[str, str],
) -> None:
    """Activate → name the counter → printer + confirmed print → catalog → finish."""
    db_session.add(_full_settings(branch.id))
    await db_session.commit()
    printer = await FakePrinter().start()
    try:
        csrf = await _admin_login(client, seeded_user)

        # 1. the counter
        created = await client.post(
            "/api/v1/tills",
            headers={"X-CSRF-Token": csrf},
            json={"label": "كاشير 1", "branch_id": str(branch.id)},
        )
        assert created.status_code == 200, created.text

        # 2. its printer, and a test the owner confirms
        configured = await client.post(
            "/api/v1/printer/configure",
            headers={"X-CSRF-Token": csrf},
            json={"printer_host": "127.0.0.1", "printer_port": printer.port},
        )
        assert configured.status_code == 200, configured.text
        printed = await client.post("/api/v1/printer/test", headers={"X-CSRF-Token": csrf})
        assert printed.status_code == 200, printed.text
        confirmed = await client.post(
            "/api/v1/printer/test/confirm",
            headers={"X-CSRF-Token": csrf},
            json={"printed_ok": True},
        )
        assert confirmed.status_code == 200, confirmed.text

        # 3. the catalog, imported the way the screen imports it
        upload = await client.post(
            "/api/v1/catalog/workbook-imports",
            headers={"X-CSRF-Token": csrf},
            files={"file": ("أصناف.xlsx", _workbook_bytes(), "application/octet-stream")},
        )
        assert upload.status_code == 202, upload.text

        # 4. the offline backup key, stored away from the device
        keystore.ensure_backup_key()
        keystore.mark_backup_key_exported()

        # The catalog import runs in the background; poll like the screen does.
        import asyncio

        job_id = upload.json()["data"]["id"]
        for _ in range(150):
            job = (await client.get(f"/api/v1/catalog/workbook-imports/{job_id}")).json()["data"]
            if job["status"] in ("succeeded", "already_imported", "failed"):
                break
            await asyncio.sleep(0.2)
        assert job["status"] == "succeeded", job

        report = (await client.get("/api/v1/setup/readiness")).json()["data"]
        assert report["open_blocking"] == [], report
        assert report["overall"] in ("ready", "ready_with_warnings")

        finished = await client.post("/api/v1/setup/finish", headers={"X-CSRF-Token": csrf})
        assert finished.status_code == 200, finished.text
        assert finished.json()["data"]["status"] == "complete"

        async with get_session_factory()() as session:
            assert await installation_state.is_setup_complete(session) is True
    finally:
        await printer.stop()
