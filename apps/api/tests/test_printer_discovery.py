"""Printer discovery: the counter's printer found by name, not typed from a label.

The gap these close: the printer step was completable only by someone who could
read an IP address off the printer's label and type it without a mistake, and who
could work out what a failed connection meant. The screen now looks for printers
on the till's own network and offers them by name.

What is proven here, and how:

* A real listening socket on this machine, on 9100, is found. Not a mock of the
  scan — an actual TCP listener that the scanner has to connect to.
* A printer with a web page is named from that page, so the list reads like
  something a pharmacist recognises instead of four numbers.
* A printer that only speaks IPP/LPD is reported as found but not printable,
  because this app sends raw bytes and would fail at the counter otherwise.
* Nothing found is an ordinary result: no exception, a reason, and enough for the
  screen to say what to do next.
* The endpoint requires the settings permission and never claims a printer works.
"""

from __future__ import annotations

import asyncio
import contextlib
import socket
from collections.abc import AsyncIterator

import httpx
import pytest

from pharmaos_api.services import printer_discovery


@contextlib.asynccontextmanager
async def _listener(port: int, host: str = "127.0.0.1") -> AsyncIterator[int]:
    """A real TCP listener that accepts and immediately closes.

    The scanner only needs the handshake: it must not write bytes to a printer,
    so a listener that reads nothing is the honest stand-in for one.
    """

    async def _handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        del reader
        writer.close()
        with contextlib.suppress(OSError):
            await writer.wait_closed()

    server = await asyncio.start_server(_handle, host, port)
    try:
        yield port
    finally:
        server.close()
        await server.wait_closed()


@contextlib.asynccontextmanager
async def _web_page(port: int, body: bytes) -> AsyncIterator[int]:
    """A printer's own web page, which is where its recognisable name comes from."""

    async def _handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        with contextlib.suppress(OSError):
            await reader.read(1024)
            writer.write(body)
            await writer.drain()
        writer.close()
        with contextlib.suppress(OSError):
            await writer.wait_closed()

    server = await asyncio.start_server(_handle, "127.0.0.1", port)
    try:
        yield port
    finally:
        server.close()
        await server.wait_closed()


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    return port


def _can_bind(port: int) -> bool:
    # SO_REUSEADDR because a port that just closed sits in TIME_WAIT for a
    # minute; that is not the same as something else holding the port.
    sock = socket.socket()
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("127.0.0.1", port))
    except OSError:
        return False
    finally:
        sock.close()
    return True


@pytest.mark.skipif(not _can_bind(9100), reason="port 9100 is already in use here")
async def test_a_listening_printer_on_9100_is_found() -> None:
    """The real thing: a socket on 9100 that the scanner connects to and reports."""

    async with _listener(9100):
        result = await printer_discovery.discover(
            hosts=["127.0.0.1"], name_lookup=False, seconds=0.5
        )

    assert result.reason is None
    assert [p.host for p in result.printers] == ["127.0.0.1"]
    printer = result.printers[0]
    assert printer.raw_port == 9100
    assert printer.state == "ready"
    assert printer.is_configured is False


async def test_the_configured_printer_is_marked_and_listed_first() -> None:
    """The screen has to know which row is already this counter's printer."""

    port = _free_port()
    async with _listener(port):
        result = await printer_discovery.discover(
            hosts=["127.0.0.1"],
            ports=(port,),
            name_lookup=False,
            seconds=0.5,
            configured_host="127.0.0.1",
            configured_port=port,
        )

    assert len(result.printers) == 1
    assert result.printers[0].is_configured is True


async def test_a_printer_with_a_web_page_is_named_from_it() -> None:
    """A name the owner recognises beats an address he has to match by eye."""

    raw_port = _free_port()
    web_port = _free_port()
    page = (
        b"HTTP/1.0 200 OK\r\nContent-Type: text/html\r\n\r\n"
        b"<html><head><title>EPSON L3250 Series</title></head><body></body></html>"
    )
    async with _listener(raw_port), _web_page(web_port, page):
        result = await printer_discovery.discover(
            hosts=["127.0.0.1"],
            ports=(raw_port,),
            name_lookup=True,
            name_ports=(web_port,),
            seconds=0.5,
        )

    assert result.printers[0].name == "EPSON L3250 Series"


@pytest.mark.skipif(not _can_bind(9100), reason="port 9100 is already in use here")
async def test_a_printer_without_a_web_page_gets_no_invented_name() -> None:
    """Silence on port 80 must not turn into a made-up model name."""

    async with _listener(9100):
        result = await printer_discovery.discover(
            hosts=["127.0.0.1"],
            name_lookup=True,
            name_ports=(_free_port(),),
            seconds=0.5,
        )

    assert result.printers[0].name is None
    assert result.printers[0].state == "ready"


async def test_a_printer_that_only_speaks_ipp_is_found_but_not_offered_as_ready() -> None:
    """Found is not printable. Saying so here is cheaper than failing at the counter."""

    ipp_port = _free_port()
    async with _listener(ipp_port):
        result = await printer_discovery.discover(
            hosts=["127.0.0.1"],
            ports=(ipp_port,),
            name_lookup=False,
            seconds=0.5,
        )

    printer = result.printers[0]
    assert printer.raw_port is None
    assert printer.state == "needs_driver"
    assert "needs_driver_found" in result.notes


async def test_nothing_found_is_an_answer_not_an_error() -> None:
    """The printer being off is the common case; the screen needs a reason, not a crash."""

    closed = _free_port()
    result = await printer_discovery.discover(
        hosts=["127.0.0.1"], ports=(closed,), name_lookup=False, seconds=0.3
    )

    assert result.printers == ()
    assert result.scanned == 1
    assert result.reason is None
    assert result.subnets == ("127.0.0.0/24",)


async def test_a_till_with_no_network_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(printer_discovery, "local_ipv4_addresses", lambda: [])
    result = await printer_discovery.discover(name_lookup=False)

    assert result.reason == "no_local_network"
    assert result.printers == ()
    assert result.scanned == 0


async def test_the_scan_is_capped_so_it_never_runs_away() -> None:
    """A machine with several addresses must not turn the counter into a wait."""

    hosts = [f"10.0.{i // 254}.{i % 254 + 1}" for i in range(printer_discovery.MAX_HOSTS + 5)]
    result = await printer_discovery.discover(
        hosts=hosts, ports=(_free_port(),), name_lookup=False, seconds=0.05
    )

    assert result.scanned == printer_discovery.MAX_HOSTS
    assert result.truncated is True
    assert "scan_limited" in result.notes


async def test_the_endpoint_needs_settings_view(
    client: httpx.AsyncClient,
) -> None:
    """Discovery is read-only, but it still is not anonymous."""

    r = await client.get("/api/v1/printer/discover")
    assert r.status_code in {401, 403}, r.text


@pytest.mark.skipif(not _can_bind(9100), reason="port 9100 is already in use here")
async def test_the_endpoint_reports_what_it_found(
    client: httpx.AsyncClient,
    seeded_user: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """End to end: log in, ask, get the printer that is actually listening here."""

    monkeypatch.setattr(printer_discovery, "local_ipv4_addresses", lambda: ["127.0.0.1"])

    async with _listener(9100):
        login = await client.post(
            "/api/v1/auth/login",
            json={"username": seeded_user["username"], "password": seeded_user["password"]},
        )
        assert login.status_code == 200, login.text
        csrf = login.json()["data"]["csrf_token"]
        r = await client.get(
            "/api/v1/printer/discover",
            headers={"X-CSRF-Token": csrf},
        )

    assert r.status_code == 200, r.text
    data = r.json()["data"]
    found = [p for p in data["printers"] if p["host"] == "127.0.0.1"]
    assert found, data
    # A real listener on 9100, found by the real scanner behind the real endpoint.
    assert found[0]["state"] == "ready"
    assert found[0]["raw_port"] == 9100
    assert data["subnets"] == ["127.0.0.0/24"]
