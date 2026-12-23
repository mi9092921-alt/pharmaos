"""P2-M2 — purchase-order lifecycle HTTP tests (request -> approve -> receive).

Exercises the state machine, the permission tiers (create/approve/receive),
CSRF, server-side totals, and that receiving flows through the inventory ledger
(a batch + purchase_in movement + derived-cache delta, drift-free).
"""

import datetime as dt
import uuid
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.models import Branch, Medication, MedicationPackaging, Role, User
from pharmaos_api.security.passwords import hash_password
from pharmaos_api.timeutil import pharmacy_today

FUTURE = (pharmacy_today() + dt.timedelta(days=365)).isoformat()


async def _seed_user(db_session: AsyncSession, role_code: str) -> str:
    role = (await db_session.execute(select(Role).where(Role.code == role_code))).scalar_one()
    username = f"{role_code}_{uuid.uuid4().hex[:8]}"
    db_session.add(
        User(
            username=username,
            full_name=f"م {role_code}",
            password_hash=hash_password("T3st@user!"),
            role_id=role.id,
        )
    )
    await db_session.commit()
    return username


async def _login(client: httpx.AsyncClient, username: str) -> str:
    r = await client.post(
        "/api/v1/auth/login", json={"username": username, "password": "T3st@user!"}
    )
    assert r.status_code == 200, r.text
    return r.json()["data"]["csrf_token"]


@pytest.fixture
async def admin(client: httpx.AsyncClient, db_session: AsyncSession):  # type: ignore[no-untyped-def]
    csrf = await _login(client, await _seed_user(db_session, "super_admin"))
    return client, csrf


@pytest.fixture
async def branch(db_session: AsyncSession) -> Branch:
    b = Branch(name=f"فرع {uuid.uuid4().hex[:6]}", country_code="EG", currency_code="EGP")
    db_session.add(b)
    await db_session.commit()
    return b


async def _unit_id(db_session: AsyncSession) -> uuid.UUID:
    uid = (
        await db_session.execute(text("SELECT id FROM units WHERE NOT is_deleted LIMIT 1"))
    ).scalar_one_or_none()
    if uid is None:
        uid = (
            await db_session.execute(
                text("INSERT INTO units (name_ar) VALUES (:n) RETURNING id").bindparams(
                    n=f"وحدة {uuid.uuid4().hex[:6]}"
                )
            )
        ).scalar_one()
        await db_session.commit()
    return uid


async def _make_med(db_session: AsyncSession) -> tuple[str, str]:
    """A medication with one packaging level; returns (medication_id, packaging_id)."""
    unit_id = await _unit_id(db_session)
    med = Medication(trade_name=f"PO {uuid.uuid4().hex[:6]}", trade_name_ar="دواء شراء")
    db_session.add(med)
    await db_session.flush()
    pkg = MedicationPackaging(
        medication_id=med.id,
        level=1,
        unit_id=unit_id,
        name_ar="علبة",
        selling_price=Decimal("10.00"),
        is_default_sale=True,
    )
    db_session.add(pkg)
    await db_session.commit()
    return str(med.id), str(pkg.id)


async def _make_med_chain(db_session: AsyncSession) -> tuple[str, str]:
    """علبة(1) → شريط(2، 3/علبة) → قرص(3، 10/شريط) — factor(علبة) = 30 قرصاً;
    returns (medication_id, box_packaging_id)."""
    unit_id = await _unit_id(db_session)
    med = Medication(trade_name=f"CHAIN {uuid.uuid4().hex[:6]}", trade_name_ar="دواء متسلسل")
    db_session.add(med)
    await db_session.flush()
    box = MedicationPackaging(
        medication_id=med.id,
        level=1,
        unit_id=unit_id,
        name_ar="علبة",
        selling_price=Decimal("130.00"),
        is_default_sale=True,
    )
    strip = MedicationPackaging(
        medication_id=med.id,
        level=2,
        unit_id=unit_id,
        name_ar="شريط",
        qty_in_parent=Decimal("3"),
        selling_price=Decimal("45.00"),
    )
    tablet = MedicationPackaging(
        medication_id=med.id,
        level=3,
        unit_id=unit_id,
        name_ar="قرص",
        qty_in_parent=Decimal("10"),
        selling_price=Decimal("5.00"),
    )
    db_session.add_all([box, strip, tablet])
    await db_session.commit()
    return str(med.id), str(box.id)


async def _make_supplier(client: httpx.AsyncClient, csrf: str) -> str:
    r = await client.post(
        "/api/v1/purchases/suppliers",
        headers={"X-CSRF-Token": csrf},
        json={"name": f"مورّد {uuid.uuid4().hex[:6]}"},
    )
    assert r.status_code == 200, r.text
    return r.json()["data"]["id"]


async def _create_po(client, csrf, *, branch_id, supplier_id, lines):  # type: ignore[no-untyped-def]
    return await client.post(
        "/api/v1/purchases/orders",
        headers={"X-CSRF-Token": csrf},
        json={"branch_id": branch_id, "supplier_id": supplier_id, "lines": lines},
    )


async def _post(client, csrf, path):  # type: ignore[no-untyped-def]
    return await client.post(path, headers={"X-CSRF-Token": csrf})


# ------------------------------ create / totals ------------------------------


async def test_create_draft_computes_totals(admin, branch, db_session: AsyncSession):  # type: ignore[no-untyped-def]
    client, csrf = admin
    supplier_id = await _make_supplier(client, csrf)
    med1, pkg1 = await _make_med(db_session)
    med2, pkg2 = await _make_med(db_session)
    r = await _create_po(
        client,
        csrf,
        branch_id=str(branch.id),
        supplier_id=supplier_id,
        lines=[
            {
                "medication_id": med1,
                "packaging_id": pkg1,
                "qty_ordered": "100",
                "unit_cost": "2.50",
            },
            {"medication_id": med2, "packaging_id": pkg2, "qty_ordered": "50", "unit_cost": "4.00"},
        ],
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["status"] == "draft"
    assert data["po_number"].startswith("PO-")
    assert data["subtotal"] == "450.00" and data["total"] == "450.00"
    assert data["currency_code"] == "EGP"
    assert len(data["items"]) == 2


async def test_create_rejects_unknown_supplier(admin, branch, db_session: AsyncSession):  # type: ignore[no-untyped-def]
    client, csrf = admin
    med, pkg = await _make_med(db_session)
    r = await _create_po(
        client,
        csrf,
        branch_id=str(branch.id),
        supplier_id=str(uuid.uuid4()),
        lines=[{"medication_id": med, "packaging_id": pkg, "qty_ordered": "5", "unit_cost": "1"}],
    )
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "E-VAL-001"


async def test_create_needs_csrf(admin, branch, db_session: AsyncSession):  # type: ignore[no-untyped-def]
    client, csrf = admin
    supplier_id = await _make_supplier(client, csrf)
    med, pkg = await _make_med(db_session)
    r = await client.post(
        "/api/v1/purchases/orders",
        json={
            "branch_id": str(branch.id),
            "supplier_id": supplier_id,
            "lines": [
                {"medication_id": med, "packaging_id": pkg, "qty_ordered": "5", "unit_cost": "1"}
            ],
        },
    )
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "E-AUTH-004"


# ------------------------------ lifecycle + receiving ------------------------------


async def test_full_lifecycle_receive_updates_inventory(admin, branch, db_session: AsyncSession):  # type: ignore[no-untyped-def]
    client, csrf = admin
    supplier_id = await _make_supplier(client, csrf)
    med, pkg = await _make_med(db_session)
    po = (
        await _create_po(
            client,
            csrf,
            branch_id=str(branch.id),
            supplier_id=supplier_id,
            lines=[
                {"medication_id": med, "packaging_id": pkg, "qty_ordered": "100", "unit_cost": "2"}
            ],
        )
    ).json()["data"]
    po_id, item_id = po["id"], po["items"][0]["id"]

    # draft -> submit -> approve
    assert (await _post(client, csrf, f"/api/v1/purchases/orders/{po_id}/submit")).json()["data"][
        "status"
    ] == "pending_approval"
    assert (await _post(client, csrf, f"/api/v1/purchases/orders/{po_id}/approve")).json()["data"][
        "status"
    ] == "approved"

    # partial receipt (40 of 100) -> partially_received, inventory reflects 40
    r = await client.post(
        f"/api/v1/purchases/orders/{po_id}/receive",
        headers={"X-CSRF-Token": csrf},
        json={
            "idempotency_key": f"life-40-{uuid.uuid4().hex[:10]}",
            "receipts": [
                {
                    "purchase_item_id": item_id,
                    "batch_number": "B-1",
                    "expiry_date": FUTURE,
                    "quantity": "40",
                }
            ],
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "partially_received"
    assert r.json()["data"]["items"][0]["qty_received"] == "40.000"

    inv = await client.get("/api/v1/inventory", params={"branch_id": str(branch.id)})
    mine = next(x for x in inv.json()["data"] if x["medication_id"] == med)
    assert mine["cached_quantity"] in ("40.000", "40")

    # receive the remaining 60 -> received
    r2 = await client.post(
        f"/api/v1/purchases/orders/{po_id}/receive",
        headers={"X-CSRF-Token": csrf},
        json={
            "idempotency_key": f"life-60-{uuid.uuid4().hex[:10]}",
            "receipts": [
                {
                    "purchase_item_id": item_id,
                    "batch_number": "B-2",
                    "expiry_date": FUTURE,
                    "quantity": "60",
                }
            ],
        },
    )
    assert r2.json()["data"]["status"] == "received"
    assert r2.json()["data"]["items"][0]["qty_received"] == "100.000"

    # two batches created, linked to the PO supplier; cache is drift-free
    batches = await client.get(
        "/api/v1/inventory/batches", params={"branch_id": str(branch.id), "medication_id": med}
    )
    rows = batches.json()["data"]
    assert len(rows) == 2 and all(b["supplier_id"] == supplier_id for b in rows)
    drift = await client.get("/api/v1/inventory/drift", params={"branch_id": str(branch.id)})
    assert drift.json()["data"]["ok"] is True


async def test_receive_converts_packaging_level_to_smallest_units(
    admin, branch, db_session: AsyncSession
):  # type: ignore[no-untyped-def]
    """PO lines are at the ORDERED packaging level; the batch ledger is in the
    smallest unit: 1 علبة (3 شرائط x 10 أقراص = 30 قرصاً) received at 120/علبة
    books a 30-tablet batch at 4.00/tablet."""
    client, csrf = admin
    supplier_id = await _make_supplier(client, csrf)
    med, pkg = await _make_med_chain(db_session)
    po = (
        await _create_po(
            client,
            csrf,
            branch_id=str(branch.id),
            supplier_id=supplier_id,
            lines=[
                {"medication_id": med, "packaging_id": pkg, "qty_ordered": "2", "unit_cost": "120"}
            ],
        )
    ).json()["data"]
    po_id, item_id = po["id"], po["items"][0]["id"]
    assert po["subtotal"] == "240.00" and po["items"][0]["packaging_name_ar"] == "علبة"
    await _post(client, csrf, f"/api/v1/purchases/orders/{po_id}/submit")
    await _post(client, csrf, f"/api/v1/purchases/orders/{po_id}/approve")

    # receive ONE box -> a 30-tablet batch priced per tablet
    r = await client.post(
        f"/api/v1/purchases/orders/{po_id}/receive",
        headers={"X-CSRF-Token": csrf},
        json={
            "idempotency_key": f"pkg-1-{uuid.uuid4().hex[:10]}",
            "receipts": [
                {
                    "purchase_item_id": item_id,
                    "batch_number": "B-1",
                    "expiry_date": FUTURE,
                    "quantity": "1",
                }
            ],
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "partially_received"
    # qty_received stays at the ordered level (boxes), NOT tablets
    assert r.json()["data"]["items"][0]["qty_received"] == "1.000"

    batches = await client.get(
        "/api/v1/inventory/batches", params={"branch_id": str(branch.id), "medication_id": med}
    )
    rows = batches.json()["data"]
    assert len(rows) == 1
    assert Decimal(rows[0]["quantity"]) == Decimal("30")
    assert Decimal(rows[0]["purchase_price"]) == Decimal("4.00")

    inv = await client.get("/api/v1/inventory", params={"branch_id": str(branch.id)})
    mine = next(x for x in inv.json()["data"] if x["medication_id"] == med)
    assert Decimal(mine["cached_quantity"]) == Decimal("30")

    # receive the remaining box -> received, second batch of 30
    r2 = await client.post(
        f"/api/v1/purchases/orders/{po_id}/receive",
        headers={"X-CSRF-Token": csrf},
        json={
            "idempotency_key": f"pkg-2-{uuid.uuid4().hex[:10]}",
            "receipts": [
                {
                    "purchase_item_id": item_id,
                    "batch_number": "B-2",
                    "expiry_date": FUTURE,
                    "quantity": "1",
                }
            ],
        },
    )
    assert r2.json()["data"]["status"] == "received"
    assert r2.json()["data"]["items"][0]["qty_received"] == "2.000"
    drift = await client.get("/api/v1/inventory/drift", params={"branch_id": str(branch.id)})
    assert drift.json()["data"]["ok"] is True


async def test_create_rejects_incomplete_level_chain(admin, branch, db_session: AsyncSession):  # type: ignore[no-untyped-def]
    """A deeper level with a missing qty_in_parent cannot be converted — the PO
    must be rejected at creation, not at receiving time."""
    client, csrf = admin
    supplier_id = await _make_supplier(client, csrf)
    unit_id = await _unit_id(db_session)
    med = Medication(trade_name=f"BROKEN {uuid.uuid4().hex[:6]}", trade_name_ar="سلسلة ناقصة")
    db_session.add(med)
    await db_session.flush()
    box = MedicationPackaging(
        medication_id=med.id,
        level=1,
        unit_id=unit_id,
        name_ar="علبة",
        selling_price=Decimal("10.00"),
        is_default_sale=True,
    )
    strip = MedicationPackaging(
        medication_id=med.id,
        level=2,
        unit_id=unit_id,
        name_ar="شريط",
        qty_in_parent=None,
        selling_price=Decimal("4.00"),
    )
    db_session.add_all([box, strip])
    await db_session.commit()
    r = await _create_po(
        client,
        csrf,
        branch_id=str(branch.id),
        supplier_id=supplier_id,
        lines=[
            {
                "medication_id": str(med.id),
                "packaging_id": str(box.id),
                "qty_ordered": "5",
                "unit_cost": "10",
            }
        ],
    )
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "E-VAL-001"


async def test_partially_received_po_can_be_cancelled(admin, branch, db_session: AsyncSession):  # type: ignore[no-untyped-def]
    """Review D4: a partially-received PO can be cancelled to close out the
    undelivered remainder; the stock already received stays booked."""
    client, csrf = admin
    supplier_id = await _make_supplier(client, csrf)
    med, pkg = await _make_med(db_session)
    po = (
        await _create_po(
            client,
            csrf,
            branch_id=str(branch.id),
            supplier_id=supplier_id,
            lines=[
                {"medication_id": med, "packaging_id": pkg, "qty_ordered": "100", "unit_cost": "2"}
            ],
        )
    ).json()["data"]
    po_id, item_id = po["id"], po["items"][0]["id"]
    await _post(client, csrf, f"/api/v1/purchases/orders/{po_id}/submit")
    await _post(client, csrf, f"/api/v1/purchases/orders/{po_id}/approve")
    r = await client.post(
        f"/api/v1/purchases/orders/{po_id}/receive",
        headers={"X-CSRF-Token": csrf},
        json={
            "idempotency_key": f"life-40-{uuid.uuid4().hex[:10]}",
            "receipts": [
                {
                    "purchase_item_id": item_id,
                    "batch_number": "B-1",
                    "expiry_date": FUTURE,
                    "quantity": "40",
                }
            ],
        },
    )
    assert r.json()["data"]["status"] == "partially_received"

    # Close out the remaining 60 by cancelling.
    cancelled = await _post(client, csrf, f"/api/v1/purchases/orders/{po_id}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["data"]["status"] == "cancelled"

    # The 40 already received remain in inventory (one batch).
    inv = await client.get("/api/v1/inventory", params={"branch_id": str(branch.id)})
    mine = next(x for x in inv.json()["data"] if x["medication_id"] == med)
    assert mine["cached_quantity"] in ("40.000", "40")


async def test_invalid_transitions(admin, branch, db_session: AsyncSession):  # type: ignore[no-untyped-def]
    client, csrf = admin
    supplier_id = await _make_supplier(client, csrf)
    med, pkg = await _make_med(db_session)
    po = (
        await _create_po(
            client,
            csrf,
            branch_id=str(branch.id),
            supplier_id=supplier_id,
            lines=[
                {"medication_id": med, "packaging_id": pkg, "qty_ordered": "10", "unit_cost": "1"}
            ],
        )
    ).json()["data"]
    po_id, item_id = po["id"], po["items"][0]["id"]

    # cannot approve a draft, cannot receive before approval
    assert (
        await _post(client, csrf, f"/api/v1/purchases/orders/{po_id}/approve")
    ).status_code == 422
    rec = await client.post(
        f"/api/v1/purchases/orders/{po_id}/receive",
        headers={"X-CSRF-Token": csrf},
        json={
            "idempotency_key": f"inv-draft-{uuid.uuid4().hex[:10]}",
            "receipts": [
                {
                    "purchase_item_id": item_id,
                    "batch_number": "X",
                    "expiry_date": FUTURE,
                    "quantity": "1",
                }
            ],
        },
    )
    assert rec.status_code == 422
    # submit twice -> second is invalid
    assert (
        await _post(client, csrf, f"/api/v1/purchases/orders/{po_id}/submit")
    ).status_code == 200
    assert (
        await _post(client, csrf, f"/api/v1/purchases/orders/{po_id}/submit")
    ).status_code == 422


async def test_cancel_paths(admin, branch, db_session: AsyncSession):  # type: ignore[no-untyped-def]
    client, csrf = admin
    supplier_id = await _make_supplier(client, csrf)
    med, pkg = await _make_med(db_session)
    po = (
        await _create_po(
            client,
            csrf,
            branch_id=str(branch.id),
            supplier_id=supplier_id,
            lines=[
                {"medication_id": med, "packaging_id": pkg, "qty_ordered": "10", "unit_cost": "1"}
            ],
        )
    ).json()["data"]
    po_id = po["id"]
    assert (await _post(client, csrf, f"/api/v1/purchases/orders/{po_id}/cancel")).json()["data"][
        "status"
    ] == "cancelled"
    # cannot submit a cancelled PO
    assert (
        await _post(client, csrf, f"/api/v1/purchases/orders/{po_id}/submit")
    ).status_code == 422


# ------------------------------ permissions ------------------------------


async def test_permission_tiers(client, branch, db_session: AsyncSession):  # type: ignore[no-untyped-def]
    # admin sets up an approved PO
    admin_csrf = await _login(client, await _seed_user(db_session, "super_admin"))
    supplier_id = await _make_supplier(client, admin_csrf)
    med, pkg = await _make_med(db_session)
    po = (
        await _create_po(
            client,
            admin_csrf,
            branch_id=str(branch.id),
            supplier_id=supplier_id,
            lines=[
                {"medication_id": med, "packaging_id": pkg, "qty_ordered": "10", "unit_cost": "1"}
            ],
        )
    ).json()["data"]
    po_id, item_id = po["id"], po["items"][0]["id"]
    await _post(client, admin_csrf, f"/api/v1/purchases/orders/{po_id}/submit")
    await _post(client, admin_csrf, f"/api/v1/purchases/orders/{po_id}/approve")

    # pharmacist: view yes, create no, approve no, receive YES
    ph_csrf = await _login(client, await _seed_user(db_session, "pharmacist"))
    assert (await client.get("/api/v1/purchases/orders")).status_code == 200
    denied_create = await _create_po(
        client,
        ph_csrf,
        branch_id=str(branch.id),
        supplier_id=supplier_id,
        lines=[{"medication_id": med, "packaging_id": pkg, "qty_ordered": "1", "unit_cost": "1"}],
    )
    assert (
        denied_create.status_code == 403 and denied_create.json()["error"]["code"] == "E-AUTH-002"
    )
    # a fresh approved PO to receive against (pharmacist cannot approve, so admin already did above)
    rec = await client.post(
        f"/api/v1/purchases/orders/{po_id}/receive",
        headers={"X-CSRF-Token": ph_csrf},
        json={
            "idempotency_key": f"perm-ph-{uuid.uuid4().hex[:10]}",
            "receipts": [
                {
                    "purchase_item_id": item_id,
                    "batch_number": "PH-1",
                    "expiry_date": FUTURE,
                    "quantity": "10",
                }
            ],
        },
    )
    assert rec.status_code == 200, rec.text
    assert rec.json()["data"]["status"] == "received"

    # cashier: not even view
    await _login(client, await _seed_user(db_session, "cashier"))
    assert (await client.get("/api/v1/purchases/orders")).status_code == 403


# --------------------- goods-in caps and idempotency (audit) -----------------


async def _approved_po(client, csrf, branch, db_session, *, qty="20", cost="12.00"):  # type: ignore[no-untyped-def]
    supplier_id = await _make_supplier(client, csrf)
    med, pkg = await _make_med(db_session)
    r = await _create_po(
        client,
        csrf,
        branch_id=str(branch.id),
        supplier_id=supplier_id,
        lines=[
            {
                "medication_id": med,
                "packaging_id": pkg,
                "qty_ordered": qty,
                "unit_cost": cost,
            }
        ],
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    po_id, item_id = data["id"], data["items"][0]["id"]
    submit_r = await _post(client, csrf, f"/api/v1/purchases/orders/{po_id}/submit")
    assert submit_r.status_code == 200
    approve_r = await _post(client, csrf, f"/api/v1/purchases/orders/{po_id}/approve")
    assert approve_r.status_code == 200
    return po_id, item_id


def _receipt(item_id, batch, qty, key=None):  # type: ignore[no-untyped-def]
    body = {
        "idempotency_key": key if key is not None else f"po-rcv-{uuid.uuid4().hex[:12]}",
        "receipts": [
            {
                "purchase_item_id": item_id,
                "batch_number": batch,
                "expiry_date": FUTURE,
                "quantity": qty,
            }
        ],
    }
    return body


async def test_receiving_twice_cannot_exceed_the_ordered_quantity(admin, branch, db_session):  # type: ignore[no-untyped-def]
    """A PO for 20 could be received 15 + 15: the first receipt leaves the PO
    partially_received, which is still open, and nothing capped the cumulative
    quantity. That invented stock the supplier never invoiced."""
    client, csrf = admin
    po_id, item_id = await _approved_po(client, csrf, branch, db_session)

    first = await client.post(
        f"/api/v1/purchases/orders/{po_id}/receive",
        headers={"X-CSRF-Token": csrf},
        json=_receipt(item_id, "BATCH-1", "15"),
    )
    assert first.status_code == 200, first.text
    assert first.json()["data"]["status"] == "partially_received"

    second = await client.post(
        f"/api/v1/purchases/orders/{po_id}/receive",
        headers={"X-CSRF-Token": csrf},
        json=_receipt(item_id, "BATCH-2", "15"),
    )
    assert second.status_code == 422, second.text
    assert "more than was ordered" in second.text

    detail = await client.get(f"/api/v1/purchases/orders/{po_id}")
    assert detail.json()["data"]["items"][0]["qty_received"] == "15.000"


async def test_a_repeated_receipt_with_the_same_key_receives_once(admin, branch, db_session):  # type: ignore[no-untyped-def]
    """A double-click on Receive sends the same request twice; the key makes the
    second a no-op answer instead of a second batch."""
    client, csrf = admin
    po_id, item_id = await _approved_po(client, csrf, branch, db_session)
    body = _receipt(item_id, "BATCH-K", "10", key="double-click-0001")

    first = await client.post(
        f"/api/v1/purchases/orders/{po_id}/receive",
        headers={"X-CSRF-Token": csrf},
        json=body,
    )
    assert first.status_code == 200, first.text
    second = await client.post(
        f"/api/v1/purchases/orders/{po_id}/receive",
        headers={"X-CSRF-Token": csrf},
        json=body,
    )
    assert second.status_code == 200, second.text
    assert second.json()["data"]["items"][0]["qty_received"] == "10.000"

    movements = (
        await db_session.execute(
            text(
                "SELECT COALESCE(SUM(quantity_delta), 0) FROM stock_movements "
                "WHERE reference_type = 'purchase_order' AND reference_id = CAST(:p AS uuid) "
                "AND movement_type = 'purchase_in'"
            ).bindparams(p=po_id)
        )
    ).scalar_one()
    assert Decimal(str(movements)) == Decimal("10")


async def test_receive_requires_idempotency_key(admin, branch, db_session):  # type: ignore[no-untyped-def]
    """F-BIZ-002: receiving without idempotency_key must be rejected with 422."""
    client, csrf = admin
    po_id, item_id = await _approved_po(client, csrf, branch, db_session)
    r = await client.post(
        f"/api/v1/purchases/orders/{po_id}/receive",
        headers={"X-CSRF-Token": csrf},
        json={
            "receipts": [
                {
                    "purchase_item_id": item_id,
                    "batch_number": "BATCH-NOKEY",
                    "expiry_date": FUTURE,
                    "quantity": "5",
                }
            ]
        },
    )
    assert r.status_code == 422, r.text


async def test_reusing_idempotency_key_with_different_payload_conflicts(admin, branch, db_session):  # type: ignore[no-untyped-def]
    """F-BIZ-002: reusing a key with a different receipt payload must return 409."""
    client, csrf = admin
    po_id, item_id = await _approved_po(client, csrf, branch, db_session)
    key = f"conflict-{uuid.uuid4().hex[:8]}"

    first = await client.post(
        f"/api/v1/purchases/orders/{po_id}/receive",
        headers={"X-CSRF-Token": csrf},
        json=_receipt(item_id, "BATCH-C1", "5", key=key),
    )
    assert first.status_code == 200, first.text

    second = await client.post(
        f"/api/v1/purchases/orders/{po_id}/receive",
        headers={"X-CSRF-Token": csrf},
        json=_receipt(item_id, "BATCH-C2", "8", key=key),
    )
    assert second.status_code == 409, second.text
    assert second.json()["error"]["code"] == "E-SYN-001"

    detail = await client.get(f"/api/v1/purchases/orders/{po_id}")
    assert detail.json()["data"]["items"][0]["qty_received"] == "5.000"


async def test_a_key_with_no_recorded_payload_is_not_reported_as_success(admin, branch, db_session):  # type: ignore[no-untyped-def]
    """Keys written before payload_hash existed cannot be proven to be resends."""
    client, csrf = admin
    po_id, item_id = await _approved_po(client, csrf, branch, db_session)
    key = f"legacy-{uuid.uuid4().hex[:8]}"
    await db_session.execute(
        text(
            "INSERT INTO purchase_receipt_keys (purchase_order_id, key) "
            "VALUES (CAST(:p AS uuid), :k)"
        ).bindparams(p=po_id, k=key)
    )
    await db_session.commit()

    r = await client.post(
        f"/api/v1/purchases/orders/{po_id}/receive",
        headers={"X-CSRF-Token": csrf},
        json=_receipt(item_id, "BATCH-L", "5", key=key),
    )
    assert r.status_code == 409, r.text


async def test_concurrent_receives_serialize_and_never_exceed_ordered(
    admin, branch, db_session: AsyncSession
):  # type: ignore[no-untyped-def]
    """F-BIZ-002: concurrent receives with same key or different keys must not
    inflate stock or push qty_received past qty_ordered."""
    import asyncio
    from datetime import date

    from pharmaos_api.db import get_session_factory
    from pharmaos_api.models import PurchaseOrder, User
    from pharmaos_api.services import purchase_service as posvc

    client, csrf = admin
    po_id, item_id = await _approved_po(client, csrf, branch, db_session, qty="20")
    actor = (
        await db_session.execute(select(User).where(User.is_deleted.is_(False)).limit(1))
    ).scalar_one()

    async def _run_receive(batch: str, qty: str, key: str) -> str:
        async with get_session_factory()() as sess:
            po = (
                await sess.execute(
                    select(PurchaseOrder).where(PurchaseOrder.id == uuid.UUID(po_id))
                )
            ).scalar_one()
            try:
                await posvc.receive(
                    sess,
                    actor=actor,
                    po=po,
                    receipts=[
                        posvc.ReceiptLineIn(
                            purchase_item_id=uuid.UUID(item_id),
                            batch_number=batch,
                            expiry_date=date.fromisoformat(FUTURE),
                            quantity=Decimal(qty),
                        )
                    ],
                    idempotency_key=key,
                )
                return "ok"
            except Exception as exc:  # noqa: BLE001
                return getattr(exc, "code", type(exc).__name__)

    # Case 1: two concurrent receives with the SAME key for qty 10.
    same_key = f"conc-same-{uuid.uuid4().hex[:8]}"
    res_same = await asyncio.gather(
        _run_receive("CONC-S", "10", same_key),
        _run_receive("CONC-S", "10", same_key),
    )
    assert res_same == ["ok", "ok"], res_same

    # Case 2: two concurrent receives with DIFFERENT keys for qty 10 each (only 10 left).
    res_diff = await asyncio.gather(
        _run_receive("CONC-D1", "10", f"conc-d1-{uuid.uuid4().hex[:8]}"),
        _run_receive("CONC-D2", "10", f"conc-d2-{uuid.uuid4().hex[:8]}"),
    )
    assert sorted(res_diff) == ["E-VAL-001", "ok"], res_diff

    detail = await client.get(f"/api/v1/purchases/orders/{po_id}")
    assert detail.json()["data"]["items"][0]["qty_received"] == "20.000"
    assert detail.json()["data"]["status"] == "received"

    movements = (
        await db_session.execute(
            text(
                "SELECT COALESCE(SUM(quantity_delta), 0) FROM stock_movements "
                "WHERE reference_type = 'purchase_order' AND reference_id = CAST(:p AS uuid) "
                "AND movement_type = 'purchase_in'"
            ).bindparams(p=po_id)
        )
    ).scalar_one()
    assert Decimal(str(movements)) == Decimal("20")


async def test_db_check_rejects_qty_received_over_ordered(admin, branch, db_session: AsyncSession):  # type: ignore[no-untyped-def]
    """F-BIZ-002: DB CHECK constraint blocks qty_received > qty_ordered directly."""
    from sqlalchemy.exc import IntegrityError

    client, csrf = admin
    po_id, item_id = await _approved_po(client, csrf, branch, db_session, qty="10")
    with pytest.raises(IntegrityError):
        async with db_session.begin_nested():
            await db_session.execute(
                text(
                    "UPDATE purchase_items SET qty_received = 11 WHERE id = CAST(:i AS uuid)"
                ).bindparams(i=item_id)
            )
            await db_session.flush()


async def test_the_po_lifecycle_leaves_audit_rows(admin, branch, db_session):  # type: ignore[no-untyped-def]
    """A status column alone cannot say who received what."""
    client, csrf = admin
    po_id, item_id = await _approved_po(client, csrf, branch, db_session)
    ok = await client.post(
        f"/api/v1/purchases/orders/{po_id}/receive",
        headers={"X-CSRF-Token": csrf},
        json=_receipt(item_id, "BATCH-A", "5"),
    )
    assert ok.status_code == 200, ok.text
    actions = (
        (
            await db_session.execute(
                text(
                    "SELECT action FROM audit_logs WHERE entity_id = CAST(:e AS uuid) "
                    "AND entity_type = 'purchase_order' ORDER BY action"
                ).bindparams(e=po_id)
            )
        )
        .scalars()
        .all()
    )
    assert "purchase_order.created" in actions
    assert "purchase_order.approved" in actions
    assert "purchase_order.received" in actions


async def test_order_detail_carries_product_name_per_line(admin, branch, db_session: AsyncSession):  # type: ignore[no-untyped-def]
    """Every order line names its product in the order-detail response.

    The receiving screen must not fan out one medication request per line, so
    the name travels with the line. Repeated products must each be named.
    """
    client, csrf = admin
    supplier_id = await _make_supplier(client, csrf)
    unit_id = await _unit_id(db_session)

    async def _med(name_ar: str, name_en: str) -> tuple[str, str]:
        med = Medication(trade_name=name_en, trade_name_ar=name_ar)
        db_session.add(med)
        await db_session.flush()
        pkg = MedicationPackaging(
            medication_id=med.id,
            level=1,
            unit_id=unit_id,
            name_ar="علبة",
            selling_price=Decimal("10.00"),
            is_default_sale=True,
        )
        db_session.add(pkg)
        await db_session.commit()
        return str(med.id), str(pkg.id)

    suffix = uuid.uuid4().hex[:6]
    amox_name_ar, amox_name = f"ديموأموكسيسيلين {suffix}", f"DEMO-Amox-{suffix}"
    para_name_ar, para_name = f"ديموباراسيتامول {suffix}", f"DEMO-Para-{suffix}"
    amox = await _med(amox_name_ar, amox_name)
    para = await _med(para_name_ar, para_name)
    lines = [
        {
            "medication_id": amox[0],
            "packaging_id": amox[1],
            "qty_ordered": "2",
            "unit_cost": "10.0000",
        },
        {
            "medication_id": para[0],
            "packaging_id": para[1],
            "qty_ordered": "3",
            "unit_cost": "12.5000",
        },
        {
            "medication_id": amox[0],
            "packaging_id": amox[1],
            "qty_ordered": "1",
            "unit_cost": "10.0000",
        },
    ]
    created = await _create_po(
        client, csrf, branch_id=str(branch.id), supplier_id=supplier_id, lines=lines
    )
    assert created.status_code == 200, created.text
    po_id = created.json()["data"]["id"]

    detail = await client.get(f"/api/v1/purchases/orders/{po_id}")
    assert detail.status_code == 200, detail.text
    items = detail.json()["data"]["items"]
    assert len(items) == 3
    expected_ar = {amox[0]: amox_name_ar, para[0]: para_name_ar}
    expected_en = {amox[0]: amox_name, para[0]: para_name}
    for item in items:
        assert item["medication_name_ar"] == expected_ar[item["medication_id"]]
        assert item["medication_name"] == expected_en[item["medication_id"]]
