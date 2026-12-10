"""The printer test print: Arabic on paper, not a ping.

The gap: the only thing that ever checked a printer was a TCP probe on the
health dashboard, and that probe deliberately never prints. So an install could
show "printer reachable" while every Arabic receipt came out as boxes, and the
first person to find out was a customer at the counter.

These tests drive the real endpoint against a fake network printer (the M9
pattern) and pin the honesty rules:

  * the test sends a REAL receipt rendered by the sale renderer, with Arabic on
    it, as a raster image (we draw the letters, we do not trust the firmware);
  * a sent test is not a verified printer — the owner's confirmation is what
    turns it green, and a new test resets that confirmation;
  * "no printer configured" and "printer did not answer" are failures with a
    reason, never a silent success;
  * the second counter prints on its own printer.

What these tests cannot show: that a physical printer fed paper and cut it. That
needs the device, which is exactly why the owner's confirmation exists.
"""

import asyncio
from collections.abc import AsyncIterator, Iterator

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.config import get_settings
from pharmaos_api.db import get_session_factory
from pharmaos_api.printing.capabilities import TextMode
from pharmaos_api.services import installation_state, printer_test_service
from tests.test_printing_m9 import _full_settings, branch
from tests.test_till_printers import TILL_TWO, FakePrinter, _admin_login, _till_two_headers

# pytest resolves fixtures by name, so a test signature may take `branch` as a
# parameter; naming it here keeps that from reading as a redefinition.
REEXPORTED_FIXTURES = (branch,)

TILL_ONE = "127.0.0.1"
#: GS v 0 — the raster bit-image command. Arabic on this receipt is pixels.
RASTER_PREFIX = b"\x1dv0"


@pytest.fixture(autouse=True)
def _settings_cache() -> Iterator[None]:
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
async def _clean_state() -> AsyncIterator[None]:
    """Printer rows and the recorded test are device state on a shared database."""

    async def _clear() -> None:
        async with get_session_factory()() as session:
            await session.execute(text("UPDATE till_printers SET till_id = NULL"))
            await session.execute(text("DELETE FROM till_printers"))
            await session.execute(text("DELETE FROM tills"))
            await installation_state.set_values(
                session,
                {
                    printer_test_service.KEY_SENT: "",
                    printer_test_service.KEY_TARGET: "",
                    printer_test_service.KEY_BYTES: "0",
                    printer_test_service.KEY_MODES: "",
                    printer_test_service.KEY_UNSUPPORTED: "0",
                    printer_test_service.KEY_CONFIRMED: "",
                    printer_test_service.KEY_CONFIRMED_AT: "",
                    printer_test_service.KEY_ERROR: "",
                },
            )
            await session.commit()

    await _clear()
    yield
    await _clear()


@pytest.fixture
async def printer() -> AsyncIterator[FakePrinter]:
    fake = await FakePrinter().start()
    try:
        yield fake
    finally:
        await fake.stop()


async def _configure(client: httpx.AsyncClient, csrf: str, port: int) -> None:
    r = await client.post(
        "/api/v1/printer/configure",
        headers={"X-CSRF-Token": csrf},
        json={"printer_host": "127.0.0.1", "printer_port": port, "label": "كاشير 1"},
    )
    assert r.status_code == 200, r.text


async def test_test_print_sends_a_real_arabic_receipt(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch,
    seeded_user: dict[str, str],
    printer: FakePrinter,
) -> None:
    db_session.add(_full_settings(branch.id))
    await db_session.commit()
    csrf = await _admin_login(client, seeded_user)
    await _configure(client, csrf, printer.port)

    r = await client.post("/api/v1/printer/test", headers={"X-CSRF-Token": csrf})
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["sent"] is True
    assert data["bytes"] > 1000  # a real receipt, not a probe string
    assert data["arabic_mode"] == str(TextMode.RASTER)
    assert data["unsupported_chars"] == 0
    # Not verified yet: the paper has not been read by a human.
    assert data["test"]["verified"] is False
    assert data["test"]["reason"] == "not_confirmed"

    await asyncio.wait_for(printer.got_payload.wait(), timeout=5)
    payload = bytes(printer.received)
    assert RASTER_PREFIX in payload, "Arabic must be sent as a bit image, not raw UTF-8"
    assert payload.startswith(b"\x1b@")  # ESC @ init


async def test_confirmation_is_what_makes_it_verified(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch,
    seeded_user: dict[str, str],
    printer: FakePrinter,
) -> None:
    db_session.add(_full_settings(branch.id))
    await db_session.commit()
    csrf = await _admin_login(client, seeded_user)
    await _configure(client, csrf, printer.port)
    await client.post("/api/v1/printer/test", headers={"X-CSRF-Token": csrf})

    ok = await client.post(
        "/api/v1/printer/test/confirm",
        headers={"X-CSRF-Token": csrf},
        json={"printed_ok": True},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["data"]["test"]["verified"] is True

    # A NEW test invalidates the old confirmation: the owner confirmed the
    # previous paper, not this one.
    again = await client.post("/api/v1/printer/test", headers={"X-CSRF-Token": csrf})
    assert again.status_code == 200, again.text
    assert again.json()["data"]["test"]["verified"] is False


async def test_owner_saying_no_keeps_the_install_unverified(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch,
    seeded_user: dict[str, str],
    printer: FakePrinter,
) -> None:
    db_session.add(_full_settings(branch.id))
    await db_session.commit()
    csrf = await _admin_login(client, seeded_user)
    await _configure(client, csrf, printer.port)
    await client.post("/api/v1/printer/test", headers={"X-CSRF-Token": csrf})

    denied = await client.post(
        "/api/v1/printer/test/confirm",
        headers={"X-CSRF-Token": csrf},
        json={"printed_ok": False},
    )
    assert denied.status_code == 200, denied.text
    assert denied.json()["data"]["test"]["verified"] is False
    assert denied.json()["data"]["test"]["reason"] == "owner_said_no"


async def test_confirming_without_printing_is_refused(
    client: httpx.AsyncClient, seeded_user: dict[str, str]
) -> None:
    csrf = await _admin_login(client, seeded_user)
    r = await client.post(
        "/api/v1/printer/test/confirm",
        headers={"X-CSRF-Token": csrf},
        json={"printed_ok": True},
    )
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "E-VAL-001"


async def test_no_printer_configured_is_a_failure_not_a_success(
    client: httpx.AsyncClient, seeded_user: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("PRINTER_HOST", raising=False)
    get_settings.cache_clear()
    csrf = await _admin_login(client, seeded_user)
    r = await client.post("/api/v1/printer/test", headers={"X-CSRF-Token": csrf})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "E-PRN-001"


async def test_unreachable_printer_records_the_failure(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    seeded_user: dict[str, str],
) -> None:
    """A port nobody listens on: the endpoint fails AND the device remembers why."""
    csrf = await _admin_login(client, seeded_user)
    # Port 1 is closed for this test's purposes; nothing listens there.
    await _configure(client, csrf, 1)
    r = await client.post("/api/v1/printer/test", headers={"X-CSRF-Token": csrf})
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "E-PRN-002"

    state = await client.get("/api/v1/printer")
    assert state.status_code == 200, state.text
    assert state.json()["data"]["test"]["verified"] is False
    assert state.json()["data"]["test"]["reason"] == "send_failed"


async def test_the_second_counter_tests_its_own_printer(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch,
    seeded_user: dict[str, str],
    printer: FakePrinter,
) -> None:
    """A setup screen on till 2 must not send paper out of till 1's printer."""
    db_session.add(_full_settings(branch.id))
    await db_session.commit()
    csrf = await _admin_login(client, seeded_user)
    # Till 2 gets the fake printer; the device default stays unset.
    r = await client.post(
        "/api/v1/printer/configure",
        headers={"X-CSRF-Token": csrf, **_till_two_headers()},
        json={"printer_host": "127.0.0.1", "printer_port": printer.port, "label": "كاشير 2"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["client_address"] == TILL_TWO

    state = await client.get("/api/v1/printer", headers=_till_two_headers())
    assert state.json()["data"]["target"]["source"] == "this_till"
    assert state.json()["data"]["target"]["port"] == printer.port

    sent = await client.post(
        "/api/v1/printer/test", headers={"X-CSRF-Token": csrf, **_till_two_headers()}
    )
    assert sent.status_code == 200, sent.text
    await asyncio.wait_for(printer.got_payload.wait(), timeout=5)
    assert printer.received


def test_the_rendered_test_receipt_carries_arabic_as_pixels() -> None:
    """Unit-level: the renderer, not the printer, decides how Arabic travels."""
    rendered = printer_test_service.build_test_receipt(
        pharmacy_name="صيدلية النور", branch_name="فرع المركز", currency_symbol="ج.م"
    )
    assert TextMode.RASTER in rendered.modes
    assert rendered.unsupported == frozenset()
    texts = [line.text for line in rendered.lines]
    assert any("دواء تجريبي" in line for line in texts)
    assert any("شكراً" in line for line in texts)
    assert printer_test_service.arabic_mode(rendered) == str(TextMode.RASTER)
