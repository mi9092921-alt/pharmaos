"""Printer per till (multi-till, docs/multi-till-lan-design-ar.md §7.4).

The gap: printer_host was device-wide with a per-request override, so a second
counter printed on the first till's printer unless every print call carried an
override, and nothing a till set survived a restart. These tests drive the real
print endpoint with NO override in the body, from two different till identities,
against two fake network printers — so they prove the routing, not the plumbing.

Till identity here is what it is in production: the loopback peer for the
machine's own till, and the gateway-stamped address (plus the gateway secret from
the keystore) for a LAN till. See security/client_identity.py.
"""

import asyncio
from collections.abc import AsyncIterator, Iterator

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.config import get_settings
from pharmaos_api.db import get_session_factory
from pharmaos_api.errors import ApiError
from pharmaos_api.main import create_app
from pharmaos_api.models import Branch, Invoice, User
from pharmaos_api.printing.escpos import INIT
from pharmaos_api.security import client_identity, keystore
from pharmaos_api.services import till_printer_service, till_service
from tests.test_printing_m9 import (  # noqa: F401  (fixtures used by name)
    _full_settings,
    _login,
    _make_med_with_stock,
    _sale,
    _seed_role_user,
    branch,
    cashier,
)

# pytest resolves these by name, so a test signature may take `branch` or
# `cashier` as a parameter; naming them here keeps that from reading as a
# redefinition of the import.
REEXPORTED_FIXTURES = (branch, cashier)

TILL_TWO = "192.168.1.50"


@pytest.fixture(autouse=True)
def _settings_cache() -> Iterator[None]:
    """Settings are cached for the process; these tests change the environment."""
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
async def _clean_till_printers() -> AsyncIterator[None]:
    """The table is device configuration on a SHARED test database: a row left
    behind would silently give every later printing test a printer."""

    async def _clear() -> None:
        async with get_session_factory()() as session:
            await session.execute(text("DELETE FROM till_printers"))
            await session.commit()

    await _clear()
    yield
    await _clear()


def _point_device_printer(monkeypatch: pytest.MonkeyPatch, host: str, port: int) -> None:
    """The device .env printer, which is what an unconfigured till falls back to."""
    monkeypatch.setenv("PRINTER_HOST", host)
    monkeypatch.setenv("PRINTER_PORT", str(port))
    get_settings.cache_clear()


class FakePrinter:
    """A TCP printer that records whatever arrives (the M9 pattern)."""

    def __init__(self) -> None:
        self.received = bytearray()
        self.got_payload = asyncio.Event()
        self._server: asyncio.AbstractServer | None = None
        self.port = 0

    async def start(self) -> "FakePrinter":
        async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            self.received.extend(await reader.read(-1))
            self.got_payload.set()
            writer.close()

        self._server = await asyncio.start_server(handle, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()


@pytest.fixture
async def two_printers() -> AsyncIterator[tuple[FakePrinter, FakePrinter]]:
    first, second = await FakePrinter().start(), await FakePrinter().start()
    try:
        yield first, second
    finally:
        await first.stop()
        await second.stop()


def _till_two_headers() -> dict[str, str]:
    """What Caddy stamps for a LAN till, with this device's real gateway secret."""
    token = keystore.ensure_till_gateway_token()
    return {
        client_identity.GATEWAY_TOKEN_HEADER: token,
        client_identity.TILL_CLIENT_HEADER: TILL_TWO,
    }


async def _admin_login(client: httpx.AsyncClient, seeded_user: dict[str, str]) -> str:
    r = await client.post(
        "/api/v1/auth/login",
        json={"username": seeded_user["username"], "password": seeded_user["password"]},
    )
    assert r.status_code == 200, r.text
    return r.json()["data"]["csrf_token"]


async def _ready_invoice(db_session: AsyncSession, branch: Branch, cashier: User) -> Invoice:
    db_session.add(_full_settings(branch.id))
    await db_session.commit()
    barcode = await _make_med_with_stock(db_session, branch.id, batches=[(100, 365)])
    return await _sale(db_session, branch.id, barcode, cashier)


# ---------------------------------------------------------------------------
# the setting belongs to the till
# ---------------------------------------------------------------------------


async def test_each_till_prints_on_its_own_printer(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    cashier: User,
    seeded_user: dict[str, str],
    two_printers: tuple[FakePrinter, FakePrinter],
) -> None:
    """Two tills, two printers, NO per-request override anywhere."""
    first, second = two_printers
    invoice = await _ready_invoice(db_session, branch, cashier)
    csrf = await _admin_login(client, seeded_user)

    for address, port, label in (
        ("127.0.0.1", first.port, "كاشير 1"),
        (TILL_TWO, second.port, "كاشير 2"),
    ):
        r = await client.put(
            f"/api/v1/till-printers/{address}",
            headers={"X-CSRF-Token": csrf},
            json={"printer_host": "127.0.0.1", "printer_port": port, "label": label},
        )
        assert r.status_code == 200, r.text
        assert r.json()["data"]["printer_port"] == port

    # Till 1 — the machine's own till, nothing in front of it.
    sale_csrf = await _login(client, await _seed_role_user(db_session, "cashier"))
    r1 = await client.post(
        f"/api/v1/pos/invoices/{invoice.id}/print",
        headers={"X-CSRF-Token": sale_csrf},
        json={},
    )
    assert r1.status_code == 200, r1.text
    await asyncio.wait_for(first.got_payload.wait(), timeout=5)
    assert invoice.invoice_number.encode() in first.received
    assert second.received == b""

    # Till 2 — a LAN browser the gateway vouched for.
    first.received.clear()
    first.got_payload.clear()
    r2 = await client.post(
        f"/api/v1/pos/invoices/{invoice.id}/print",
        headers={"X-CSRF-Token": sale_csrf, **_till_two_headers()},
        json={},
    )
    assert r2.status_code == 200, r2.text
    await asyncio.wait_for(second.got_payload.wait(), timeout=5)
    assert invoice.invoice_number.encode() in second.received
    assert first.received == b""
    assert bytes(second.received).startswith(INIT)


async def test_till_printer_survives_a_restart(
    db_session: AsyncSession,
    branch: Branch,
    cashier: User,
    two_printers: tuple[FakePrinter, FakePrinter],
) -> None:
    """A restart is a new process: new app, new sessions, same database."""
    first, second = two_printers
    invoice = await _ready_invoice(db_session, branch, cashier)
    await till_printer_service.set_for(
        db_session,
        address=TILL_TWO,
        host="127.0.0.1",
        port=second.port,
        label="كاشير 2",
        actor=cashier,
    )

    # A brand-new application instance, as a reboot would build.
    app = create_app(license_scheduler=False)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as fresh:
        csrf = await _login(fresh, await _seed_role_user(db_session, "cashier"))
        r = await fresh.post(
            f"/api/v1/pos/invoices/{invoice.id}/print",
            headers={"X-CSRF-Token": csrf, **_till_two_headers()},
            json={},
        )
        assert r.status_code == 200, r.text
    await asyncio.wait_for(second.got_payload.wait(), timeout=5)
    assert invoice.invoice_number.encode() in second.received
    assert first.received == b""


async def test_unconfigured_till_prints_on_the_device_printer(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    cashier: User,
    monkeypatch: pytest.MonkeyPatch,
    two_printers: tuple[FakePrinter, FakePrinter],
) -> None:
    """One-till pharmacies keep working exactly as before: .env is the fallback."""
    first, second = two_printers
    invoice = await _ready_invoice(db_session, branch, cashier)
    _point_device_printer(monkeypatch, "127.0.0.1", first.port)
    csrf = await _login(client, await _seed_role_user(db_session, "cashier"))

    r = await client.post(
        f"/api/v1/pos/invoices/{invoice.id}/print",
        headers={"X-CSRF-Token": csrf},
        json={},
    )
    assert r.status_code == 200, r.text
    await asyncio.wait_for(first.got_payload.wait(), timeout=5)
    assert invoice.invoice_number.encode() in first.received
    assert second.received == b""


async def test_receipt_preview_reports_thermal_ready_for_a_configured_till(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    cashier: User,
    seeded_user: dict[str, str],
) -> None:
    """A till with its own printer can print thermally even when the device has no
    .env printer — the readiness flag follows the same resolution as the print."""
    invoice = await _ready_invoice(db_session, branch, cashier)
    csrf = await _admin_login(client, seeded_user)
    r = await client.put(
        f"/api/v1/till-printers/{TILL_TWO}",
        headers={"X-CSRF-Token": csrf},
        json={"printer_host": "10.0.0.20", "printer_port": 9100},
    )
    assert r.status_code == 200, r.text

    await _login(client, await _seed_role_user(db_session, "viewer"))
    plain = await client.get(f"/api/v1/pos/invoices/{invoice.id}/receipt")
    assert plain.json()["data"]["thermal_ready"] is False  # device default: none

    on_till_two = await client.get(
        f"/api/v1/pos/invoices/{invoice.id}/receipt", headers=_till_two_headers()
    )
    assert on_till_two.json()["data"]["thermal_ready"] is True


# ---------------------------------------------------------------------------
# the settings surface
# ---------------------------------------------------------------------------


async def test_list_reports_the_calling_till_and_the_device_default(
    client: httpx.AsyncClient,
    seeded_user: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _point_device_printer(monkeypatch, "127.0.0.1", 9100)
    csrf = await _admin_login(client, seeded_user)
    r = await client.put(
        f"/api/v1/till-printers/{TILL_TWO}",
        headers={"X-CSRF-Token": csrf},
        json={"printer_host": "10.0.0.20", "printer_port": 9100, "label": "كاشير 2"},
    )
    assert r.status_code == 200, r.text

    listing = await client.get("/api/v1/till-printers")
    assert listing.status_code == 200, listing.text
    data = listing.json()["data"]
    assert data["client_address"] == "127.0.0.1"
    assert data["device_default"] == {"printer_host": "127.0.0.1", "printer_port": 9100}
    assert [(i["client_address"], i["printer_port"]) for i in data["items"]] == [(TILL_TWO, 9100)]


async def test_clearing_a_till_falls_back_to_the_device_printer(
    client: httpx.AsyncClient, seeded_user: dict[str, str]
) -> None:
    csrf = await _admin_login(client, seeded_user)
    await client.put(
        f"/api/v1/till-printers/{TILL_TWO}",
        headers={"X-CSRF-Token": csrf},
        json={"printer_host": "10.0.0.20"},
    )
    cleared = await client.delete(
        f"/api/v1/till-printers/{TILL_TWO}", headers={"X-CSRF-Token": csrf}
    )
    assert cleared.status_code == 200 and cleared.json()["data"]["cleared"] is True
    assert (await client.get("/api/v1/till-printers")).json()["data"]["items"] == []
    again = await client.delete(f"/api/v1/till-printers/{TILL_TWO}", headers={"X-CSRF-Token": csrf})
    assert again.json()["data"]["cleared"] is False


async def test_setting_a_till_printer_needs_settings_edit_and_csrf(
    client: httpx.AsyncClient, db_session: AsyncSession
) -> None:
    cashier_csrf = await _login(client, await _seed_role_user(db_session, "cashier"))
    refused = await client.put(
        f"/api/v1/till-printers/{TILL_TWO}",
        headers={"X-CSRF-Token": cashier_csrf},
        json={"printer_host": "10.0.0.20"},
    )
    assert refused.status_code == 403

    await _login(client, await _seed_role_user(db_session, "super_admin"))
    no_csrf = await client.put(
        f"/api/v1/till-printers/{TILL_TWO}", json={"printer_host": "10.0.0.20"}
    )
    assert no_csrf.status_code == 403


async def test_a_till_address_is_validated(
    client: httpx.AsyncClient, db_session: AsyncSession
) -> None:
    csrf = await _login(client, await _seed_role_user(db_session, "super_admin"))
    for bad in ("not a host", "../../etc/passwd", "unknown"):
        r = await client.put(
            f"/api/v1/till-printers/{bad}",
            headers={"X-CSRF-Token": csrf},
            json={"printer_host": "10.0.0.20"},
        )
        assert r.status_code in (404, 422), (bad, r.status_code, r.text)
    port_refused = await client.put(
        f"/api/v1/till-printers/{TILL_TWO}",
        headers={"X-CSRF-Token": csrf},
        json={"printer_host": "10.0.0.20", "printer_port": 70000},
    )
    assert port_refused.status_code == 422


async def test_a_till_row_is_keyed_by_address_and_labelled(
    db_session: AsyncSession, cashier: User
) -> None:
    """The service is the contract the router uses; the address is the key."""
    row = await till_printer_service.set_for(
        db_session,
        address="192.168.1.50",
        host=" 10.0.0.20 ",
        port=9101,
        label="ك2",
        actor=cashier,
    )
    assert row.client_address == TILL_TWO and row.printer_host == "10.0.0.20"
    again = await till_printer_service.set_for(
        db_session, address=TILL_TWO, host="10.0.0.21", port=9102, actor=cashier
    )
    assert again.id == row.id  # one row per till, updated in place
    rows = await till_printer_service.list_all(db_session)
    assert [(r.client_address, r.printer_host) for r in rows] == [(TILL_TWO, "10.0.0.21")]


async def test_a_bad_port_is_refused_by_the_service(
    db_session: AsyncSession, cashier: User
) -> None:
    with pytest.raises(ApiError):
        await till_printer_service.set_for(
            db_session, address=TILL_TWO, host="10.0.0.20", port=0, actor=cashier
        )


async def test_no_till_context_means_the_device_default() -> None:
    """The seam is per request: no context ⇒ the plain .env settings."""
    assert till_printer_service.target(None) is None
    assert get_settings().printer_host is None


# ---------------------------------------------------------------------------
# the setting follows the counter, not the address
# ---------------------------------------------------------------------------


async def test_a_repointed_till_keeps_its_printer_and_the_old_address_lets_go(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    cashier: User,
    seeded_user: dict[str, str],
    two_printers: tuple[FakePrinter, FakePrinter],
) -> None:
    """The router renumbers the second counter; nothing has to be retyped.

    Before this the counter lost its printer and the address it left behind kept
    a row pointing at a printer nobody was standing at, so the next till given
    that address printed on the wrong paper.
    """
    first, second = two_printers
    invoice = await _ready_invoice(db_session, branch, cashier)
    csrf = await _admin_login(client, seeded_user)
    till, _created = await till_service.create(
        session=db_session, actor=cashier, branch_id=branch.id, address=TILL_TWO, label="كاشير 2"
    )
    saved = await client.put(
        f"/api/v1/till-printers/{TILL_TWO}",
        headers={"X-CSRF-Token": csrf},
        json={"printer_host": "127.0.0.1", "printer_port": second.port},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["data"]["till_id"] == str(till.id)

    moved = "192.168.1.77"
    repointed = await client.patch(
        f"/api/v1/tills/{till.id}",
        headers={"X-CSRF-Token": csrf},
        json={"client_address": moved},
    )
    assert repointed.status_code == 200, repointed.text
    assert repointed.json()["data"]["client_address"] == moved
    # The row moved with the counter, and the address it left behind resolves to
    # nothing at all.
    row = await till_printer_service.for_address(db_session, moved)
    assert row is not None and row.printer_port == second.port
    assert row.client_address == moved
    assert await till_printer_service.for_address(db_session, TILL_TWO) is None

    # And a sale from the counter's new address prints on its own printer.
    sale_csrf = await _login(client, await _seed_role_user(db_session, "cashier"))
    token = keystore.ensure_till_gateway_token()
    r = await client.post(
        f"/api/v1/pos/invoices/{invoice.id}/print",
        headers={
            "X-CSRF-Token": sale_csrf,
            client_identity.GATEWAY_TOKEN_HEADER: token,
            client_identity.TILL_CLIENT_HEADER: moved,
        },
        json={},
    )
    assert r.status_code == 200, r.text
    await asyncio.wait_for(second.got_payload.wait(), timeout=5)
    assert invoice.invoice_number.encode() in second.received
    assert first.received == b""


async def test_repointing_a_till_onto_a_taken_address_is_refused(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    cashier: User,
    seeded_user: dict[str, str],
) -> None:
    csrf = await _admin_login(client, seeded_user)
    first, _ = await till_service.create(
        session=db_session, actor=cashier, branch_id=branch.id, address="192.168.1.50"
    )
    await till_service.create(
        session=db_session, actor=cashier, branch_id=branch.id, address="192.168.1.51"
    )
    refused = await client.patch(
        f"/api/v1/tills/{first.id}",
        headers={"X-CSRF-Token": csrf},
        json={"client_address": "192.168.1.51"},
    )
    assert refused.status_code == 409, refused.text


# ---------------------------------------------------------------------------
# proving a printer an admin is not standing next to
# ---------------------------------------------------------------------------


async def test_an_admin_can_print_a_test_on_a_chosen_tills_printer(
    client: httpx.AsyncClient,
    seeded_user: dict[str, str],
    two_printers: tuple[FakePrinter, FakePrinter],
) -> None:
    first, second = two_printers
    csrf = await _admin_login(client, seeded_user)
    await client.put(
        f"/api/v1/till-printers/{TILL_TWO}",
        headers={"X-CSRF-Token": csrf},
        json={"printer_host": "127.0.0.1", "printer_port": second.port},
    )
    r = await client.post(f"/api/v1/till-printers/{TILL_TWO}/test", headers={"X-CSRF-Token": csrf})
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["sent"] is True and data["bytes"] > 0
    # A real receipt: no character may have been dropped for want of a glyph.
    assert data["unsupported_chars"] == 0
    assert data["arabic_mode"] in {"raster", "codepage_1256", "native_utf8", "plain"}
    await asyncio.wait_for(second.got_payload.wait(), timeout=5)
    assert bytes(second.received).startswith(INIT)
    assert first.received == b""


async def test_a_printer_that_does_not_answer_is_not_green(
    client: httpx.AsyncClient, seeded_user: dict[str, str]
) -> None:
    csrf = await _admin_login(client, seeded_user)
    await client.put(
        f"/api/v1/till-printers/{TILL_TWO}",
        headers={"X-CSRF-Token": csrf},
        json={"printer_host": "127.0.0.1", "printer_port": 1},
    )
    r = await client.post(f"/api/v1/till-printers/{TILL_TWO}/test", headers={"X-CSRF-Token": csrf})
    assert r.status_code == 503, r.text


async def test_testing_a_till_with_no_printer_says_so(
    client: httpx.AsyncClient, db_session: AsyncSession
) -> None:
    csrf = await _login(client, await _seed_role_user(db_session, "super_admin"))
    r = await client.post(f"/api/v1/till-printers/{TILL_TWO}/test", headers={"X-CSRF-Token": csrf})
    assert r.status_code == 422, r.text


async def test_testing_a_till_printer_needs_settings_edit_and_csrf(
    client: httpx.AsyncClient, db_session: AsyncSession
) -> None:
    cashier_csrf = await _login(client, await _seed_role_user(db_session, "cashier"))
    refused = await client.post(
        f"/api/v1/till-printers/{TILL_TWO}/test", headers={"X-CSRF-Token": cashier_csrf}
    )
    assert refused.status_code == 403

    await _login(client, await _seed_role_user(db_session, "super_admin"))
    no_csrf = await client.post(f"/api/v1/till-printers/{TILL_TWO}/test")
    assert no_csrf.status_code == 403
