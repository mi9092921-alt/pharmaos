"""Wave 1 §1 acceptance — the two crashes a pharmacy actually lives through.

  - power loss during a sale (the process is killed -9 while the sale's
    transaction is open, after the invoice and its lines are written but
    before COMMIT);
  - PostgreSQL dying mid-operation (the backend is terminated under a running
    sale).

Both must leave NO partial invoice, no stock movement and a working system
afterwards. The power-loss case runs in a real child process so the kill is a
real SIGKILL, not a simulated exception.
"""

import asyncio
import os
import signal
import subprocess
import sys
import textwrap
import uuid
from decimal import Decimal

import asyncpg
import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.services import sales_service
from tests.test_alerts_m6 import _login, _seed_role_user
from tests.test_pos_api import _make_pos_med, _stock_tablets, branch, cashier  # noqa: F401

_POWER_LOSS_CHILD = textwrap.dedent("""
    import asyncio, os, sys
    import asyncpg

    DSN = os.environ["CHILD_DATABASE_URL"]
    INVOICE = os.environ["CHILD_INVOICE_ID"]

    async def main() -> None:
        conn = await asyncpg.connect(DSN)
        tx = conn.transaction()
        await tx.start()
        # Clone the committed invoice and its lines inside ONE open transaction:
        # at this point the sale is fully written but NOT committed - exactly the
        # state a power cut interrupts.
        row = await conn.fetchrow(
            "INSERT INTO invoices "
            "SELECT (jsonb_populate_record(NULL::invoices, to_jsonb(i) || jsonb_build_object("
            "'id', gen_random_uuid(), 'invoice_number', i.invoice_number || '-POWERLOSS', "
            "'idempotency_key', NULL::text, 'idempotency_fingerprint', NULL::text, "
            "'created_at', now()))).* "
            "FROM invoices i WHERE i.id = $1 RETURNING id",
            INVOICE,
        )
        await conn.execute(
            "INSERT INTO invoice_items "
            "SELECT (jsonb_populate_record(NULL::invoice_items, to_jsonb(ii) || jsonb_build_object("
            "'id', gen_random_uuid(), 'invoice_id', $2::uuid))).* "
            "FROM invoice_items ii WHERE ii.invoice_id = $1",
            INVOICE,
            row["id"],
        )
        print("READY", flush=True)
        await asyncio.sleep(300)  # the power never comes back

    asyncio.run(main())
    """)


async def _sale(client: httpx.AsyncClient, csrf: str, branch_id: uuid.UUID, ids: dict) -> dict:
    body = {
        "branch_id": str(branch_id),
        "lines": [
            {"medication_id": ids["med_id"], "packaging_id": ids["tablet_id"], "quantity": "4"}
        ],
        "idempotency_key": f"crash-{uuid.uuid4().hex}",
    }
    response = await client.post("/api/v1/pos/sale", headers={"X-CSRF-Token": csrf}, json=body)
    assert response.status_code == 200, response.text
    return response.json()["data"]


async def _counts(db_session: AsyncSession, branch_id: uuid.UUID) -> tuple[int, int, Decimal]:
    invoices = (
        await db_session.execute(
            text("SELECT count(*) FROM invoices WHERE branch_id=:b"), {"b": branch_id}
        )
    ).scalar_one()
    movements = (
        await db_session.execute(
            text("SELECT count(*) FROM stock_movements WHERE branch_id=:b"), {"b": branch_id}
        )
    ).scalar_one()
    stock = (
        await db_session.execute(
            text("SELECT COALESCE(sum(quantity),0) FROM medication_batches WHERE branch_id=:b"),
            {"b": branch_id},
        )
    ).scalar_one()
    return int(invoices), int(movements), stock


async def test_power_loss_mid_sale_leaves_no_partial_invoice(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch,  # type: ignore[no-untyped-def]  # noqa: F811
    cashier,  # type: ignore[no-untyped-def]  # noqa: F811
) -> None:
    csrf = await _login(client, await _seed_role_user(db_session, "cashier"))
    ids = await _make_pos_med(db_session)
    await _stock_tablets(db_session, branch.id, ids["med_id"], 100)
    sale = await _sale(client, csrf, branch.id, ids)
    invoices_before, movements_before, stock_before = await _counts(db_session, branch.id)

    env = {
        **os.environ,
        "CHILD_DATABASE_URL": os.environ["DATABASE_URL"],
        "CHILD_INVOICE_ID": sale["invoice_id"],
    }
    child = subprocess.Popen(  # noqa: S603, ASYNC220 - a real process is the point
        [sys.executable, "-c", _POWER_LOSS_CHILD],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        text=True,
    )
    try:
        line = child.stdout.readline().strip() if child.stdout is not None else ""
        assert line == "READY", (
            f"child did not reach the open-transaction state: {line!r} "
            f"{child.stderr.read() if child.stderr is not None else ''}"
        )
        # The power cut: SIGKILL, no cleanup, no graceful rollback.
        child.send_signal(signal.SIGKILL)
        child.wait(timeout=30)
    finally:
        if child.poll() is None:  # pragma: no cover - defensive
            child.kill()

    invoices_after, movements_after, stock_after = await _counts(db_session, branch.id)
    assert invoices_after == invoices_before  # no partial invoice
    assert movements_after == movements_before  # no orphan stock movement
    assert stock_after == stock_before
    ghost = (
        await db_session.execute(
            text("SELECT count(*) FROM invoices WHERE invoice_number LIKE '%-POWERLOSS'")
        )
    ).scalar_one()
    assert ghost == 0


async def test_postgres_dying_mid_sale_is_atomic_and_recovers(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch,  # type: ignore[no-untyped-def]  # noqa: F811
    cashier,  # type: ignore[no-untyped-def]  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Terminate the sale's own backend while the transaction is open.

    The sale must fail cleanly with nothing written, and the very next sale on
    the same API process must succeed (the pool recovers, the pharmacy keeps
    selling).
    """
    csrf = await _login(client, await _seed_role_user(db_session, "cashier"))
    ids = await _make_pos_med(db_session)
    await _stock_tablets(db_session, branch.id, ids["med_id"], 100)
    invoices_before, movements_before, stock_before = await _counts(db_session, branch.id)

    backend_pid: dict[str, int] = {}
    reached = asyncio.Event()
    proceed = asyncio.Event()
    original = sales_service._next_invoice_number

    async def spy(session: AsyncSession, branch_id: uuid.UUID) -> str:
        # Inside the open sale transaction: record WHICH backend it is, hold the
        # sale still, and let the test kill that backend underneath it.
        pid = (await session.execute(text("SELECT pg_backend_pid()"))).scalar_one()
        backend_pid["pid"] = int(pid)
        reached.set()
        await proceed.wait()
        return await original(session, branch_id)

    monkeypatch.setattr(sales_service, "_next_invoice_number", spy)

    body = {
        "branch_id": str(branch.id),
        "lines": [
            {"medication_id": ids["med_id"], "packaging_id": ids["tablet_id"], "quantity": "4"}
        ],
        "idempotency_key": f"pgdeath-{uuid.uuid4().hex}",
    }
    sale_task = asyncio.create_task(
        client.post("/api/v1/pos/sale", headers={"X-CSRF-Token": csrf}, json=body)
    )
    await asyncio.wait_for(reached.wait(), timeout=10)
    assert backend_pid, "the sale never reached its numbering step"

    killer = await asyncpg.connect(os.environ["DATABASE_URL"])
    try:
        await killer.execute("SELECT pg_terminate_backend($1)", backend_pid["pid"])
    finally:
        await killer.close()
    # The database is gone; the sale resumes and must fail as a unit.
    proceed.set()

    response = await sale_task
    assert response.status_code >= 500, response.text  # a clean failure, not a fake success

    invoices_after, movements_after, stock_after = await _counts(db_session, branch.id)
    assert invoices_after == invoices_before
    assert movements_after == movements_before
    assert stock_after == stock_before

    # Recovery: the same process sells again.
    monkeypatch.setattr(sales_service, "_next_invoice_number", original)
    recovered = await _sale(client, csrf, branch.id, ids)
    assert recovered["invoice_id"]
    invoices_final, movements_final, stock_final = await _counts(db_session, branch.id)
    assert invoices_final == invoices_before + 1
    assert movements_final > movements_before
    assert stock_final == stock_before - Decimal("4")
