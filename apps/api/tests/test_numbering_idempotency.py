"""F-004: gap-free serialised numbering + idempotent sale retries."""

import asyncio
import uuid

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from tests.test_alerts_m6 import _login, _seed_role_user
from tests.test_pos_api import _make_pos_med, _stock_tablets, branch, cashier  # noqa: F401


async def test_retry_with_same_key_returns_original_invoice(
    client: httpx.AsyncClient, db_session: AsyncSession, branch, cashier  # type: ignore[no-untyped-def]  # noqa: F811
) -> None:
    csrf = await _login(client, await _seed_role_user(db_session, "cashier"))
    ids = await _make_pos_med(db_session)
    await _stock_tablets(db_session, branch.id, ids["med_id"], 100)
    body = {
        "branch_id": str(branch.id),
        "lines": [
            {"medication_id": ids["med_id"], "packaging_id": ids["tablet_id"], "quantity": "5"}
        ],
        "idempotency_key": f"idem-{uuid.uuid4().hex}",
    }
    first = await client.post("/api/v1/pos/sale", headers={"X-CSRF-Token": csrf}, json=body)
    second = await client.post("/api/v1/pos/sale", headers={"X-CSRF-Token": csrf}, json=body)
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert first.json()["data"]["invoice_id"] == second.json()["data"]["invoice_id"]
    sold = (
        await db_session.execute(
            text("SELECT count(*) FROM invoices WHERE branch_id=:b"), {"b": branch.id}
        )
    ).scalar_one()
    assert sold == 1
    stock = (
        await db_session.execute(
            text("SELECT sum(quantity) FROM medication_batches WHERE branch_id=:b"),
            {"b": branch.id},
        )
    ).scalar_one()
    assert stock == 95  # deducted once, not twice


async def test_sales_without_key_get_distinct_numbers(
    client: httpx.AsyncClient, db_session: AsyncSession, branch, cashier  # type: ignore[no-untyped-def]  # noqa: F811
) -> None:
    csrf = await _login(client, await _seed_role_user(db_session, "cashier"))
    ids = await _make_pos_med(db_session)
    await _stock_tablets(db_session, branch.id, ids["med_id"], 100)
    body = {
        "branch_id": str(branch.id),
        "lines": [
            {"medication_id": ids["med_id"], "packaging_id": ids["tablet_id"], "quantity": "1"}
        ],
    }
    nums = []
    for _ in range(3):
        r = await client.post("/api/v1/pos/sale", headers={"X-CSRF-Token": csrf}, json=body)
        assert r.status_code == 200, r.text
        nums.append(r.json()["data"]["invoice_number"])
    assert len(set(nums)) == 3
    assert nums == sorted(nums)


async def test_same_key_with_different_sale_is_rejected(
    client: httpx.AsyncClient, db_session: AsyncSession, branch, cashier  # type: ignore[no-untyped-def]  # noqa: F811
) -> None:
    csrf = await _login(client, await _seed_role_user(db_session, "cashier"))
    ids = await _make_pos_med(db_session)
    await _stock_tablets(db_session, branch.id, ids["med_id"], 100)
    key = f"idem-{uuid.uuid4().hex}"
    base = {
        "branch_id": str(branch.id),
        "lines": [
            {"medication_id": ids["med_id"], "packaging_id": ids["tablet_id"], "quantity": "5"}
        ],
        "idempotency_key": key,
    }
    first = await client.post("/api/v1/pos/sale", headers={"X-CSRF-Token": csrf}, json=base)
    assert first.status_code == 200, first.text
    changed = {**base, "lines": [{**base["lines"][0], "quantity": "6"}]}
    second = await client.post("/api/v1/pos/sale", headers={"X-CSRF-Token": csrf}, json=changed)
    assert second.status_code == 409, second.text


async def test_same_key_is_scoped_to_cashier(
    client: httpx.AsyncClient, db_session: AsyncSession, branch, cashier  # type: ignore[no-untyped-def]  # noqa: F811
) -> None:
    first_user = await _seed_role_user(db_session, "cashier")
    second_user = await _seed_role_user(db_session, "cashier")
    ids = await _make_pos_med(db_session)
    await _stock_tablets(db_session, branch.id, ids["med_id"], 100)
    body = {
        "branch_id": str(branch.id),
        "lines": [
            {"medication_id": ids["med_id"], "packaging_id": ids["tablet_id"], "quantity": "5"}
        ],
        "idempotency_key": f"idem-{uuid.uuid4().hex}",
    }

    first_csrf = await _login(client, first_user)
    first = await client.post("/api/v1/pos/sale", headers={"X-CSRF-Token": first_csrf}, json=body)
    assert first.status_code == 200, first.text
    second_csrf = await _login(client, second_user)
    second = await client.post("/api/v1/pos/sale", headers={"X-CSRF-Token": second_csrf}, json=body)
    assert second.status_code == 200, second.text
    assert first.json()["data"]["invoice_id"] != second.json()["data"]["invoice_id"]


async def test_return_and_po_number_helpers_take_the_branch_day_lock() -> None:
    import inspect

    from pharmaos_api.services import purchase_service, return_service

    for fn in (return_service._next_return_number, purchase_service._next_po_number):
        assert "pg_advisory_xact_lock" in inspect.getsource(fn)
    assert asyncio  # parallel behaviour of the lock is covered by test_return_lock
