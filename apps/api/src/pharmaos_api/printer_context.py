"""Request-scoped printer target for the till that is calling.

The device .env holds ONE printer (``printer_host``): the printer wired to the
pharmacy's machine. A pharmacy that adds a counter adds a browser, not a second
stack (docs/multi-till-lan-design-ar.md), so without this the new till would
print on the first till's printer unless every print call carried an override.

The setting belongs to the till and lives in the database (``till_printers``).
This module is how one request picks it up: ``TillPrinterMiddleware`` resolves
the caller's till once, binds the target here, and ``config.get_settings()``
folds it into the settings that endpoint sees. No router has to know that tills
exist, and the endpoints that print stay unchanged.

Deliberately dependency-free — ``config`` imports it, so it must import nothing.
"""

import contextlib
from collections.abc import Iterator
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PrinterTarget:
    """Where this request prints: the calling till's printer."""

    host: str
    port: int
    till_address: str | None = None


_current: ContextVar[PrinterTarget | None] = ContextVar("pharmaos_till_printer", default=None)


def current() -> PrinterTarget | None:
    """The calling till's printer, or None when this request has no till context
    (any non-printing path, a CLI command, a background task)."""
    return _current.get()


@contextlib.contextmanager
def bind(target: PrinterTarget) -> Iterator[None]:
    token = _current.set(target)
    try:
        yield
    finally:
        _current.reset(token)
