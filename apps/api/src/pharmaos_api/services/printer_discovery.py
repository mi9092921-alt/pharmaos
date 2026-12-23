"""Finding the counter's printer on the pharmacy's own network.

Why this exists: the honest verdict on the old printer step was that a
pharmacist could not finish it alone. He had to read an IP address off the
printer's label and type it correctly, and a wrong digit produced a failure he
had no way to diagnose. That is a developer's step wearing a screen.

So the screen now looks for the printer itself and offers what it found by name.
The rules that keep this honest:

* It only scans the machine's own local networks, on the three ports a receipt
  printer uses. It is not a general port scanner and cannot be pointed at a
  network this till is not on.
* Port 9100 is a raw printer: bytes sent to it go straight to the paper, which is
  what this app needs. Ports 515 (LPD) and 631 (IPP) mean "a printer is here" but
  not "this app can print to it" — they are reported as found, with that said
  plainly, instead of being offered as if they would work.
* A name comes from the printer's own web page when it has one. When it does not,
  the screen says where the printer is instead of inventing a model name.
* Nothing here is a claim that the printer prints Arabic. That is still the test
  print and the owner's own eyes (printer_test_service).

The empty result is a first-class outcome, not an error: no printer found is the
most common thing to happen when the printer is off, on another network, or
cabled to nothing. The caller turns that into "what to do next".
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import socket
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

#: The ports a receipt printer answers on, in the order that matters to us.
#: 9100 first because it is the only one this app can print to directly.
RAW_PORT = 9100
IPP_PORT = 631
LPD_PORT = 515
DEFAULT_PORTS: tuple[int, ...] = (RAW_PORT, LPD_PORT, IPP_PORT)

#: Long enough for a printer on the same switch to accept a connection, short
#: enough that a /24 of empty addresses finishes while the owner is looking at
#: the screen. 0.75s x 254 hosts / 64 at a time is ~3 seconds worst case, while
#: keeping concurrent socket count low enough not to starve the event loop.
DEFAULT_CONNECT_TIMEOUT = 0.75
DEFAULT_CONCURRENCY = 64

#: The printer's web page, when it has one, is the only source of a name the
#: owner will recognise ("EPSON L3250 Series"). Same budget as the probe.
NAME_TIMEOUT = 0.6
NAME_PORTS: tuple[int, ...] = (80, IPP_PORT)

#: A /24 is the shape of every pharmacy LAN we have seen. Larger masks would scan
#: for minutes and are not worth the wait at the counter.
MAX_HOSTS = 512

_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_SERVER = re.compile(r"^server:\s*(.+)$", re.IGNORECASE | re.MULTILINE)


@dataclass(frozen=True)
class FoundPrinter:
    """One printer, as far as this till can tell without printing to it."""

    host: str
    ports: tuple[int, ...]
    name: str | None = None
    #: The port to configure, or None when nothing answered on 9100. A printer
    #: reachable only over IPP/LPD still needs a driver or a different setup, and
    #: saying so beats offering it and failing at the counter.
    raw_port: int | None = None
    is_configured: bool = False

    @property
    def state(self) -> str:
        """``ready`` prints raw today; ``needs_driver`` is found but not usable."""

        return "ready" if self.raw_port is not None else "needs_driver"

    def as_dict(self) -> dict[str, object]:
        return {
            "host": self.host,
            "name": self.name,
            "ports": list(self.ports),
            "raw_port": self.raw_port,
            "state": self.state,
            "is_configured": self.is_configured,
        }


@dataclass(frozen=True)
class DiscoveryResult:
    """What the scan found, plus enough for the screen to explain itself."""

    printers: tuple[FoundPrinter, ...] = ()
    subnets: tuple[str, ...] = ()
    scanned: int = 0
    duration_ms: int = 0
    truncated: bool = False
    #: Set when there was nothing to scan at all (no LAN address), so the screen
    #: can tell the owner that this is about the network, not the printer.
    reason: str | None = None
    notes: tuple[str, ...] = field(default=())

    def as_dict(self) -> dict[str, object]:
        return {
            "printers": [p.as_dict() for p in self.printers],
            "subnets": list(self.subnets),
            "scanned": self.scanned,
            "duration_ms": self.duration_ms,
            "truncated": self.truncated,
            "reason": self.reason,
            "notes": list(self.notes),
        }


def local_ipv4_addresses() -> list[str]:
    """This machine's own LAN addresses, without asking the network anything.

    ``getaddrinfo`` of the hostname catches the normal case; the UDP socket
    catches hosts whose own name does not resolve (which is most Windows tills).
    Connecting a UDP socket sends no packet, it only asks the kernel which
    interface would be used.
    """

    addresses: set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            addresses.add(str(info[4][0]))
    except OSError:
        pass
    for probe in ("192.0.2.1", "198.51.100.1"):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect((probe, 9))
            addresses.add(str(sock.getsockname()[0]))
        except OSError:
            pass
        finally:
            sock.close()
    usable = [
        ip
        for ip in addresses
        if not ip.startswith(("127.", "0.", "169.254.")) and ip.count(".") == 3
    ]
    return sorted(set(usable))


def subnet_hosts(address: str) -> list[str]:
    """Every usable address on the /24 that ``address`` sits in, itself included."""

    octets = address.split(".")
    if len(octets) != 4:
        return []
    prefix = ".".join(octets[:3])
    return [f"{prefix}.{last}" for last in range(1, 255)]


def subnets_of(addresses: Iterable[str]) -> list[str]:
    """The /24s behind these addresses, as ``a.b.c.0/24`` labels for the screen."""

    seen: list[str] = []
    for address in addresses:
        octets = address.split(".")
        if len(octets) != 4:
            continue
        label = ".".join(octets[:3]) + ".0/24"
        if label not in seen:
            seen.append(label)
    return seen


async def _port_answers(host: str, port: int, seconds: float) -> bool:
    """A TCP handshake, nothing more. No bytes are written to the printer."""

    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port), timeout=seconds
        )
    except (TimeoutError, OSError):
        return False
    writer.close()
    with contextlib.suppress(OSError):
        await writer.wait_closed()
    del reader
    return True


def parse_printer_name(page: str) -> str | None:
    """A printable name out of a printer's own page, or None.

    Printers name themselves in the page title ("EPSON L3250 Series") or, when
    they serve no real page, in the ``Server`` header. Anything else is not a
    name and must not become one: the screen says where the printer is instead.
    """

    match = _TITLE.search(page)
    if match:
        title = " ".join(match.group(1).split())
        if title:
            return title[:80]
    match = _SERVER.search(page)
    if match:
        server = " ".join(match.group(1).split())
        if server:
            return server[:80]
    return None


async def _http_name(host: str, seconds: float, ports: Sequence[int] = NAME_PORTS) -> str | None:
    """The printer's own page title, which is the name its owner recognises.

    Best effort by design: many printers serve nothing on 80, and a printer with
    no page is still a printer. Silence here is not a failure.
    """

    for port in ports:
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port), timeout=seconds
            )
        except (TimeoutError, OSError):
            continue
        try:
            writer.write(b"GET / HTTP/1.0\r\nHost: " + host.encode() + b"\r\n\r\n")
            await writer.drain()
            chunk = await asyncio.wait_for(reader.read(4096), timeout=seconds)
        except (TimeoutError, OSError):
            chunk = b""
        finally:
            writer.close()
            with contextlib.suppress(OSError):
                await writer.wait_closed()
        if not chunk:
            continue
        name = parse_printer_name(chunk.decode("latin-1", "replace"))
        if name:
            return name
    return None


async def _probe_host(
    host: str,
    ports: Sequence[int],
    seconds: float,
    semaphore: asyncio.Semaphore,
    name_lookup: bool,
    name_ports: Sequence[int],
) -> FoundPrinter | None:
    async with semaphore:
        answered = [
            port
            for port, ok in zip(
                ports,
                await asyncio.gather(*(_port_answers(host, p, seconds) for p in ports)),
                strict=True,
            )
            if ok
        ]
        if not answered:
            return None
        name = await _http_name(host, NAME_TIMEOUT, name_ports) if name_lookup else None
    return FoundPrinter(
        host=host,
        ports=tuple(answered),
        name=name,
        raw_port=RAW_PORT if RAW_PORT in answered else None,
    )


async def discover(
    *,
    hosts: Sequence[str] | None = None,
    ports: Sequence[int] = DEFAULT_PORTS,
    seconds: float = DEFAULT_CONNECT_TIMEOUT,
    concurrency: int = DEFAULT_CONCURRENCY,
    name_lookup: bool = True,
    name_ports: Sequence[int] = NAME_PORTS,
    configured_host: str | None = None,
    configured_port: int | None = None,
) -> DiscoveryResult:
    """Scan the till's own network for printers.

    ``hosts`` is for tests and for rescanning one address; production passes
    nothing and gets the machine's own /24s. Nothing outside those is reachable
    from here by construction — there is no parameter that takes a network the
    till is not already on.
    """

    started = time.monotonic()
    addresses = local_ipv4_addresses()
    # With explicit hosts (tests, a rescan of one address) the subnets reported
    # are the ones being scanned, not the machine's — otherwise the screen would
    # name a network that was never looked at.
    subnets = subnets_of(addresses) if hosts is None else subnets_of(hosts)

    if hosts is None:
        if not addresses:
            return DiscoveryResult(
                duration_ms=int((time.monotonic() - started) * 1000),
                reason="no_local_network",
            )
        candidates: list[str] = []
        for address in addresses:
            for host in subnet_hosts(address):
                if host not in candidates:
                    candidates.append(host)
    else:
        candidates = [h for h in dict.fromkeys(hosts) if h]

    truncated = len(candidates) > MAX_HOSTS
    candidates = candidates[:MAX_HOSTS]

    semaphore = asyncio.Semaphore(concurrency)
    results = await asyncio.gather(
        *(
            _probe_host(host, ports, seconds, semaphore, name_lookup, name_ports)
            for host in candidates
        )
    )

    found: list[FoundPrinter] = []
    for printer in results:
        if printer is None:
            continue
        found.append(
            FoundPrinter(
                host=printer.host,
                ports=printer.ports,
                name=printer.name,
                raw_port=printer.raw_port,
                is_configured=(
                    configured_host is not None
                    and printer.host == configured_host
                    and (configured_port is None or configured_port in printer.ports)
                ),
            )
        )

    # The counter's own printer first, then printers this app can print to, then
    # the ones that only speak IPP/LPD.
    found.sort(
        key=lambda p: (
            not p.is_configured,
            p.state != "ready",
            p.host,
        )
    )

    notes: list[str] = []
    if any(p.state == "needs_driver" for p in found):
        notes.append("needs_driver_found")
    if truncated:
        notes.append("scan_limited")

    return DiscoveryResult(
        printers=tuple(found),
        subnets=tuple(subnets),
        scanned=len(candidates),
        duration_ms=int((time.monotonic() - started) * 1000),
        truncated=truncated,
        notes=tuple(notes),
    )
