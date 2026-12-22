"""Unit purchase price keeps 4 decimals; money inputs are bounded (422, not 500)."""

import datetime as dt
import uuid
from decimal import Decimal

import httpx
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.models import Branch, Medication, MedicationBatch, MedicationPackaging
from pharmaos_api.services import inventory_service
from pharmaos_api.timeutil import pharmacy_today
from tests.test_purchases_po_m2 import (  # noqa: F401  (fixtures + helpers)
    FUTURE,
    _create_po,
    _make_med_chain,
    _make_supplier,
    _post,
    admin,
    branch,
)


async def _box_of_14_strips(db_session: AsyncSession) -> tuple[str, str]:
    unit_id = (
        await db_session.execute(
            text(
                "INSERT INTO units (name_ar) VALUES ('علبة') "
                "ON CONFLICT (name_ar) DO UPDATE SET name_ar=EXCLUDED.name_ar RETURNING id"
            )
        )
    ).scalar_one()
    await db_session.commit()
    med = Medication(trade_name=f"Prec {uuid.uuid4().hex[:6]}", trade_name_ar="دقة")
    db_session.add(med)
    await db_session.flush()
    box = MedicationPackaging(
        medication_id=med.id,
        level=1,
        unit_id=unit_id,
        name_ar="علبة",
        qty_in_parent=None,
        selling_price=Decimal("40.00"),
        is_default_sale=True,
    )
    strip = MedicationPackaging(
        medication_id=med.id,
        level=2,
        unit_id=unit_id,
        name_ar="شريط",
        qty_in_parent=Decimal(14),
        selling_price=Decimal("3.00"),
        is_sellable=False,
    )
    db_session.add_all([box, strip])
    await db_session.commit()
    return str(med.id), str(box.id)


async def test_receive_keeps_four_decimals_per_unit(
    db_session: AsyncSession, branch: Branch, admin  # noqa: F811
) -> None:
    """25.00 per box of 14 strips = 1.7857 per strip (was rounded to 1.79, which
    overstated the batch's value: 14 x 1.79 = 25.06 against a 25.00 purchase)."""
    from pharmaos_api.models import User

    actor = (await db_session.execute(select(User).limit(1))).scalar_one()
    med_id, box_id = await _box_of_14_strips(db_session)
    batch = await inventory_service.receive_stock(
        db_session,
        actor=actor,
        branch_id=branch.id,
        medication_id=uuid.UUID(med_id),
        batch_number="PREC-1",
        expiry_date=pharmacy_today() + dt.timedelta(days=365),
        quantity=Decimal(1),
        purchase_price=Decimal("25.00"),
        packaging_id=uuid.UUID(box_id),
    )
    await db_session.refresh(batch)
    assert batch.quantity == Decimal("14.000")
    assert batch.purchase_price == Decimal("1.7857")
    assert (batch.quantity * batch.purchase_price).quantize(Decimal("0.01")) == Decimal("25.00")
    stored = (
        await db_session.execute(
            select(MedicationBatch.purchase_price).where(MedicationBatch.id == batch.id)
        )
    ).scalar_one()
    assert stored == Decimal("1.7857")


async def test_po_receive_keeps_four_decimals(
    admin, branch, db_session: AsyncSession  # noqa: F811
) -> None:
    """PO path: 25.00 per box of 30 tablets = 0.8333 per tablet, not 0.83."""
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
                {"medication_id": med, "packaging_id": pkg, "qty_ordered": "1", "unit_cost": "25"}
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
            "idempotency_key": f"prec-po-{uuid.uuid4().hex[:12]}",
            "receipts": [
                {
                    "purchase_item_id": item_id,
                    "batch_number": "PREC-PO",
                    "expiry_date": FUTURE,
                    "quantity": "1",
                }
            ],
        },
    )
    assert r.status_code == 200, r.text
    rows = (
        await client.get(
            "/api/v1/inventory/batches", params={"branch_id": str(branch.id), "medication_id": med}
        )
    ).json()["data"]
    assert len(rows) == 1
    assert Decimal(rows[0]["quantity"]) == Decimal("30")
    assert Decimal(rows[0]["purchase_price"]) == Decimal("0.8333")


async def test_receive_rejects_absurd_purchase_price(
    admin, branch, db_session: AsyncSession  # noqa: F811
) -> None:
    client, csrf = admin
    med = Medication(trade_name=f"Bound {uuid.uuid4().hex[:6]}", trade_name_ar="حد")
    db_session.add(med)
    await db_session.commit()
    body = {
        "branch_id": str(branch.id),
        "medication_id": str(med.id),
        "batch_number": "BOUND-1",
        "expiry_date": FUTURE,
        "quantity": "1",
        "purchase_price": "99999999999999",
    }
    r = await client.post("/api/v1/inventory/receive", headers={"X-CSRF-Token": csrf}, json=body)
    assert r.status_code == 422, r.text
    body["purchase_price"] = "1000000"  # the bound itself is accepted
    ok = await client.post("/api/v1/inventory/receive", headers={"X-CSRF-Token": csrf}, json=body)
    assert ok.status_code == 200, ok.text


async def test_packaging_rejects_absurd_selling_price(
    admin, db_session: AsyncSession  # noqa: F811
) -> None:
    client, csrf = admin
    med = Medication(trade_name=f"Bound {uuid.uuid4().hex[:6]}", trade_name_ar="حد")
    db_session.add(med)
    await db_session.commit()
    unit_id = (
        await db_session.execute(
            text(
                "INSERT INTO units (name_ar) VALUES ('علبة') "
                "ON CONFLICT (name_ar) DO UPDATE SET name_ar=EXCLUDED.name_ar RETURNING id"
            )
        )
    ).scalar_one()
    await db_session.commit()

    def body(price: str) -> dict[str, object]:
        return {
            "levels": [
                {
                    "level": 1,
                    "unit_id": str(unit_id),
                    "name_ar": "علبة",
                    "selling_price": price,
                    "is_default_sale": True,
                }
            ]
        }

    r = await client.put(
        f"/api/v1/medications/{med.id}/packaging",
        headers={"X-CSRF-Token": csrf},
        json=body("99999999999999"),
    )
    assert r.status_code == 422, r.text
    ok = await client.put(
        f"/api/v1/medications/{med.id}/packaging",
        headers={"X-CSRF-Token": csrf},
        json=body("1000000"),
    )
    assert ok.status_code == 200, ok.text
    assert isinstance(client, httpx.AsyncClient)
