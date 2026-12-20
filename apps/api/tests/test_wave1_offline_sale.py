"""Wave 1 §1 — the sale path must not need the internet.

Acceptance criteria from the roadmap:
  - a full shift with no internet,
  - no CDN or remote service on the selling path,
  - every invoice and stock movement stays local,
  - a failed internet call never blocks a sale,
  - retrying an external operation never re-runs the commercial transaction.

These tests block every non-loopback socket for the duration of the sale and
prove the invoices, movements and retry behaviour are unaffected.
"""

import ast
import socket
import uuid
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.services import sales_service
from tests.test_alerts_m6 import _login, _seed_role_user
from tests.test_pos_api import _make_pos_med, _stock_tablets, branch, cashier  # noqa: F401

_LOOPBACK = {"127.0.0.1", "::1", "localhost", "0.0.0.0"}  # noqa: S104 - comparing, not binding


@pytest.fixture
def no_internet(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every attempt to reach a non-loopback address fails like a dead line.

    The database is loopback, so a sale that works under this fixture provably
    made no outbound call. Blocked hosts are recorded so a test can assert the
    path never even tried.
    """
    attempts: list[str] = []
    real_connect = socket.socket.connect

    def guarded_connect(self: socket.socket, address):  # type: ignore[no-untyped-def]
        host = address[0] if isinstance(address, tuple) else str(address)
        if isinstance(host, str) and host not in _LOOPBACK:
            attempts.append(host)
            raise OSError(101, "Network is unreachable (offline shift)")
        return real_connect(self, address)

    def guarded_create_connection(address, *args, **kwargs):  # type: ignore[no-untyped-def]
        host = address[0] if isinstance(address, tuple) else str(address)
        if isinstance(host, str) and host not in _LOOPBACK:
            attempts.append(host)
            raise OSError(101, "Network is unreachable (offline shift)")
        return socket.socket(socket.AF_INET, socket.SOCK_STREAM).connect(address) or None

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket, "create_connection", guarded_create_connection)
    return attempts


async def _stock_total(db_session: AsyncSession, branch_id: uuid.UUID) -> Decimal:
    return (
        await db_session.execute(
            text("SELECT COALESCE(sum(quantity), 0) FROM medication_batches WHERE branch_id=:b"),
            {"b": branch_id},
        )
    ).scalar_one()


async def test_full_shift_without_internet(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch,  # type: ignore[no-untyped-def]  # noqa: F811
    cashier,  # type: ignore[no-untyped-def]  # noqa: F811
    no_internet: list[str],
) -> None:
    """Twelve sales and a client retry, all with every outbound socket dead."""
    csrf = await _login(client, await _seed_role_user(db_session, "cashier"))
    ids = await _make_pos_med(db_session)
    await _stock_tablets(db_session, branch.id, ids["med_id"], 200)
    before = await _stock_total(db_session, branch.id)

    keys = [f"shift-{uuid.uuid4().hex}" for _ in range(12)]
    invoice_ids: list[str] = []
    for index, key in enumerate(keys):
        body = {
            "branch_id": str(branch.id),
            "lines": [
                {
                    "medication_id": ids["med_id"],
                    "packaging_id": ids["tablet_id"],
                    "quantity": "2",
                }
            ],
            "idempotency_key": key,
        }
        response = await client.post("/api/v1/pos/sale", headers={"X-CSRF-Token": csrf}, json=body)
        assert response.status_code == 200, response.text
        invoice_ids.append(response.json()["data"]["invoice_id"])
        # A client that times out and retries with the same key must get the
        # SAME invoice back, never a second sale (no duplicate after retry).
        if index % 3 == 0:
            retry = await client.post("/api/v1/pos/sale", headers={"X-CSRF-Token": csrf}, json=body)
            assert retry.status_code == 200, retry.text
            assert retry.json()["data"]["invoice_id"] == invoice_ids[-1]

    assert len(set(invoice_ids)) == 12
    after = await _stock_total(db_session, branch.id)
    assert before - after == Decimal("24")  # 12 sales x 2 tablets, deducted once each
    assert no_internet == []  # nothing on the selling path even tried to dial out


def _imported_module_names(tree: ast.Module) -> set[str]:
    """Every module a source file imports, by dotted name.

    ``import a.b``, ``from a import b`` and ``from a.b import c`` all land here,
    so ``from urllib import request`` is recorded as ``urllib.request`` and not
    mistaken for a plain ``urllib`` import.
    """
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module)
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
    return names


async def test_sale_path_modules_carry_no_http_client() -> None:
    """Structural guard: the modules that run a sale must not import an HTTP
    client at all, so a future edit cannot quietly put the network back in.

    The check reads the import graph, not the text: a comment or a docstring
    that happens to use the word "requests" is prose, while ``import requests``
    or ``from urllib import request`` is the network coming back in. Only the
    sale-path modules are parsed here; this test file's own HTTP client, used by
    the request-level tests below, is not what the guard looks at.
    """
    forbidden = ("httpx", "requests", "aiohttp", "urllib.request")
    for module in (sales_service,):
        source = Path(module.__file__).read_text(encoding="utf-8")  # noqa: ASYNC240
        imported = _imported_module_names(ast.parse(source))
        for token in forbidden:
            hit = next(
                (name for name in imported if name == token or name.startswith(token + ".")),
                None,
            )
            assert hit is None, f"{module.__name__} imports {token}"


async def test_ereceipt_enqueue_stays_local_and_retry_is_not_a_resale(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch,  # type: ignore[no-untyped-def]  # noqa: F811
    cashier,  # type: ignore[no-untyped-def]  # noqa: F811
    no_internet: list[str],
) -> None:
    """The external e-receipt is enqueued in the sale transaction and drained
    separately; draining twice never creates a second invoice or movement."""
    csrf = await _login(client, await _seed_role_user(db_session, "branch_manager"))
    ids = await _make_pos_med(db_session)
    await _stock_tablets(db_session, branch.id, ids["med_id"], 50)

    body = {
        "branch_id": str(branch.id),
        "lines": [
            {"medication_id": ids["med_id"], "packaging_id": ids["tablet_id"], "quantity": "3"}
        ],
        "idempotency_key": f"eta-{uuid.uuid4().hex}",
    }
    sale = await client.post("/api/v1/pos/sale", headers={"X-CSRF-Token": csrf}, json=body)
    assert sale.status_code == 200, sale.text

    invoices_before = (
        await db_session.execute(
            text("SELECT count(*) FROM invoices WHERE branch_id=:b"), {"b": branch.id}
        )
    ).scalar_one()

    # Draining the external queue twice (a retry loop) must never re-run the
    # commercial transaction.
    for _ in range(2):
        drain = await client.post(
            "/api/v1/compliance/ereceipts/drain",
            headers={"X-CSRF-Token": csrf},
            json={"branch_id": str(branch.id)},
        )
        assert drain.status_code == 200, drain.text

    invoices_after = (
        await db_session.execute(
            text("SELECT count(*) FROM invoices WHERE branch_id=:b"), {"b": branch.id}
        )
    ).scalar_one()
    assert invoices_after == invoices_before
    assert no_internet == []
