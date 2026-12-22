"""Decision D53 — cost, purchase price and margin are financial data on every
channel, read and write.

Before this cut the rule was inconsistent: mobile hid cost from roles without
the financial permission while the web shipped inventory valuation and batch
purchase prices to anyone holding `reports.inventory` / `inventory.view`, and a
price correction was gated by a stock permission alone. These tests pin the one
rule on the API surface this change owns:

  - a caller WITHOUT the financial permission gets the stock payload with every
    money field blanked (never a number, and no 403 on a plain stock read), and a
    403 on the two writes that set a purchase price and on the valuation report;
  - owner (super_admin) and branch manager still read the numbers and still edit;
  - the web side of the same rule is `canSeeFinancial(role)` in
    packages/shared/src/permissions.ts, exercised by the web unit tests.

The redaction itself is `services/financial_redaction.redact_fields` — this file
does not restate the rule, it observes what the wire actually carries.
"""

import datetime as dt
import uuid
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.models import Branch, Medication, Role, User
from pharmaos_api.security.passwords import hash_password
from pharmaos_api.timeutil import pharmacy_today

FUTURE = (pharmacy_today() + dt.timedelta(days=365)).isoformat()

# A key that names money on these payloads. The scan below fails if any of them
# comes back with a number for a role that may not see cost — so a new cost field
# added later cannot slip through by being forgotten in a hand-written assert.
_MONEY_KEY_PARTS = ("price", "cost", "margin", "value")

NO_COST_ROLES = ("cashier", "pharmacist")
COST_ROLES = ("super_admin", "branch_manager")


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


async def _login(client: httpx.AsyncClient, db_session: AsyncSession, role_code: str) -> str:
    username = await _seed_user(db_session, role_code)
    r = await client.post(
        "/api/v1/auth/login", json={"username": username, "password": "T3st@user!"}
    )
    assert r.status_code == 200, r.text
    return r.json()["data"]["csrf_token"]


@pytest.fixture
async def branch(db_session: AsyncSession) -> Branch:
    b = Branch(name=f"فرع {uuid.uuid4().hex[:6]}", country_code="EG", currency_code="EGP")
    db_session.add(b)
    await db_session.commit()
    return b


async def _make_med(db_session: AsyncSession) -> str:
    med = Medication(trade_name=f"Cost {uuid.uuid4().hex[:6]}", trade_name_ar="دواء تكلفة")
    db_session.add(med)
    await db_session.commit()
    return str(med.id)


async def _receive(
    client: httpx.AsyncClient, csrf: str, *, branch_id: str, medication_id: str
) -> dict[str, object]:
    r = await client.post(
        "/api/v1/inventory/receive",
        headers={"X-CSRF-Token": csrf},
        json={
            "branch_id": branch_id,
            "medication_id": medication_id,
            "batch_number": f"B-{uuid.uuid4().hex[:6]}",
            "expiry_date": FUTURE,
            "quantity": "10",
            "purchase_price": "2.50",
        },
    )
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _money_values(payload: object) -> list[tuple[str, object]]:
    """Every (key, value) whose key names money, at any depth."""
    found: list[tuple[str, object]] = []
    if isinstance(payload, dict):
        for key, value in payload.items():
            if any(part in key for part in _MONEY_KEY_PARTS) and not isinstance(
                value, (dict, list)
            ):
                found.append((key, value))
            else:
                found.extend(_money_values(value))
    elif isinstance(payload, list):
        for item in payload:
            found.extend(_money_values(item))
    return found


async def _stock_payloads(
    client: httpx.AsyncClient, branch_id: str, *, include_reports: bool = True
) -> dict[str, object]:
    """The inventory reads that carried cost before D53.

    `include_reports` is off for a role without `reports.inventory` (the cashier):
    that report is 403 for them for the older reason, not this decision."""
    reads = [
        ("batches", "/api/v1/inventory/batches", {"branch_id": branch_id}),
        ("batch_report", "/api/v1/inventory/batch-report", {"branch_id": branch_id}),
        ("expiry_alerts", "/api/v1/inventory/expiry-alerts", {"branch_id": branch_id}),
    ]
    if include_reports:
        reads.append(
            (
                "expiry_waste",
                "/api/v1/reports/inventory/expiry-waste",
                {
                    "branch_id": branch_id,
                    "date_from": pharmacy_today().isoformat(),
                    "date_to": pharmacy_today().isoformat(),
                },
            )
        )
    out: dict[str, object] = {}
    for name, path, params in reads:
        r = await client.get(path, params=params)
        assert r.status_code == 200, f"{name}: {r.text}"
        out[name] = r.json()["data"]
    return out


@pytest.mark.parametrize("role", NO_COST_ROLES)
async def test_stock_reads_carry_no_cost_for_roles_without_financial(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch, role: str
) -> None:
    """A cashier (and a pharmacist) still reads stock — with no cost on it."""
    manager_csrf = await _login(client, db_session, "branch_manager")
    med_id = await _make_med(db_session)
    batch = await _receive(client, manager_csrf, branch_id=str(branch.id), medication_id=med_id)
    assert Decimal(str(batch["purchase_price"])) == Decimal("2.50")  # manager saw it

    await _login(client, db_session, role)
    payloads = await _stock_payloads(client, str(branch.id), include_reports=role == "pharmacist")

    for name, payload in payloads.items():
        leaked = [
            (key, value)
            for key, value in _money_values(payload)
            if value is not None and value != "" and value != "0.00"
        ]
        assert leaked == [], f"{role} received cost on {name}: {leaked}"

    # The stock itself is still there: blanked fields, not a stripped payload.
    batches = payloads["batches"]
    assert isinstance(batches, list) and batches
    assert batches[0]["purchase_price"] is None
    assert Decimal(str(batches[0]["quantity"])) == Decimal("10")
    report = payloads["batch_report"]
    assert isinstance(report, dict)
    assert report["sellable_value"] is None
    assert report["totals"]["batch_count"] == 1


@pytest.mark.parametrize("role", COST_ROLES)
async def test_stock_reads_keep_cost_for_owner_and_manager(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch, role: str
) -> None:
    csrf = await _login(client, db_session, role)
    med_id = await _make_med(db_session)
    await _receive(client, csrf, branch_id=str(branch.id), medication_id=med_id)

    payloads = await _stock_payloads(client, str(branch.id))
    batches = payloads["batches"]
    assert isinstance(batches, list) and batches
    assert Decimal(str(batches[0]["purchase_price"])) == Decimal("2.50")
    report = payloads["batch_report"]
    assert Decimal(str(report["sellable_value"])) == Decimal("25.00")
    alerts = payloads["expiry_alerts"]
    assert alerts["totals"]["total_value"] is not None


@pytest.mark.parametrize("role", NO_COST_ROLES)
async def test_price_correction_is_forbidden_without_financial(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch, role: str
) -> None:
    manager_csrf = await _login(client, db_session, "branch_manager")
    med_id = await _make_med(db_session)
    batch = await _receive(client, manager_csrf, branch_id=str(branch.id), medication_id=med_id)

    csrf = await _login(client, db_session, role)
    r = await client.patch(
        f"/api/v1/inventory/batches/{batch['id']}",
        headers={"X-CSRF-Token": csrf},
        json={"purchase_price": "3.00", "reason": "تصحيح التكلفة"},
    )
    assert r.status_code == 403, f"{role} edited the purchase price: {r.text}"


async def test_price_correction_still_works_for_manager(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    csrf = await _login(client, db_session, "branch_manager")
    med_id = await _make_med(db_session)
    batch = await _receive(client, csrf, branch_id=str(branch.id), medication_id=med_id)

    r = await client.patch(
        f"/api/v1/inventory/batches/{batch['id']}",
        headers={"X-CSRF-Token": csrf},
        json={"purchase_price": "3.00", "reason": "تصحيح التكلفة"},
    )
    assert r.status_code == 200, r.text
    assert Decimal(str(r.json()["data"]["purchase_price"])) == Decimal("3.00")


@pytest.mark.parametrize("role", NO_COST_ROLES)
async def test_receiving_is_forbidden_without_financial(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch, role: str
) -> None:
    """Receiving sets purchase_price, so it is a financial write too."""
    csrf = await _login(client, db_session, role)
    med_id = await _make_med(db_session)
    r = await client.post(
        "/api/v1/inventory/receive",
        headers={"X-CSRF-Token": csrf},
        json={
            "branch_id": str(branch.id),
            "medication_id": med_id,
            "batch_number": f"B-{uuid.uuid4().hex[:6]}",
            "expiry_date": FUTURE,
            "quantity": "5",
            "purchase_price": "1.00",
        },
    )
    assert r.status_code == 403, f"{role} received stock with a price: {r.text}"


async def test_valuation_report_requires_financial(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    manager_csrf = await _login(client, db_session, "branch_manager")
    med_id = await _make_med(db_session)
    await _receive(client, manager_csrf, branch_id=str(branch.id), medication_id=med_id)

    for role in NO_COST_ROLES:
        await _login(client, db_session, role)
        r = await client.get(
            "/api/v1/reports/inventory/valuation", params={"branch_id": str(branch.id)}
        )
        assert r.status_code == 403, f"{role} read the valuation report: {r.text}"

    await _login(client, db_session, "super_admin")
    r = await client.get(
        "/api/v1/reports/inventory/valuation", params={"branch_id": str(branch.id)}
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert Decimal(str(data["totals"]["sellable_value"])) == Decimal("25.00")
    assert Decimal(str(data["items"][0]["value"])) == Decimal("25.00")


async def test_adjust_response_hides_price_from_pharmacist(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    """The adjust response used to echo the batch's purchase price back."""
    manager_csrf = await _login(client, db_session, "branch_manager")
    med_id = await _make_med(db_session)
    batch = await _receive(client, manager_csrf, branch_id=str(branch.id), medication_id=med_id)

    csrf = await _login(client, db_session, "pharmacist")
    r = await client.post(
        f"/api/v1/inventory/batches/{batch['id']}/adjust",
        headers={"X-CSRF-Token": csrf},
        json={"quantity_delta": "-1", "reason": "تالف"},
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["purchase_price"] is None
    assert Decimal(str(data["quantity"])) == Decimal("9")


# ---------------------------------------------------------------------------
# The other writers of purchase_price: purchase-order receiving and the bulk
# catalog import.
#
# Receiving stays open (goods-in at the door is an operation, and the cost was
# chosen on the order by a manager), so the rule is applied to the RESPONSE: a
# pharmacist receives the delivery and gets the order back with its cost fields
# blanked. Catalog import DOES write cost from the file, so it is gated.
# ---------------------------------------------------------------------------


async def _packaged_med(db_session: AsyncSession) -> tuple[str, str]:
    """A medication with one packaging level (unit cost is priced per level)."""
    from sqlalchemy import text

    from pharmaos_api.models import MedicationPackaging

    unit_id = (
        await db_session.execute(text("SELECT id FROM units WHERE NOT is_deleted LIMIT 1"))
    ).scalar_one_or_none()
    if unit_id is None:
        unit_id = (
            await db_session.execute(
                text("INSERT INTO units (name_ar) VALUES ('وحدة') RETURNING id")
            )
        ).scalar_one()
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


async def _approved_po(
    client: httpx.AsyncClient, csrf: str, db_session: AsyncSession, branch: Branch
) -> tuple[str, str]:
    """supplier -> draft PO with a unit cost -> submit -> approve."""
    supplier = await client.post(
        "/api/v1/purchases/suppliers",
        headers={"X-CSRF-Token": csrf},
        json={"name": f"مورّد {uuid.uuid4().hex[:6]}"},
    )
    assert supplier.status_code == 200, supplier.text
    med_id, pkg_id = await _packaged_med(db_session)
    po = await client.post(
        "/api/v1/purchases/orders",
        headers={"X-CSRF-Token": csrf},
        json={
            "branch_id": str(branch.id),
            "supplier_id": supplier.json()["data"]["id"],
            "lines": [
                {
                    "medication_id": med_id,
                    "packaging_id": pkg_id,
                    "qty_ordered": "10",
                    "unit_cost": "2.00",
                }
            ],
        },
    )
    assert po.status_code == 200, po.text
    po_id = po.json()["data"]["id"]
    item_id = po.json()["data"]["items"][0]["id"]
    for action in ("submit", "approve"):
        r = await client.post(
            f"/api/v1/purchases/orders/{po_id}/{action}", headers={"X-CSRF-Token": csrf}
        )
        assert r.status_code == 200, f"{action}: {r.text}"
    return po_id, item_id


async def _receive_po(client: httpx.AsyncClient, csrf: str, po_id: str, item_id: str):
    return await client.post(
        f"/api/v1/purchases/orders/{po_id}/receive",
        headers={"X-CSRF-Token": csrf},
        json={
            "idempotency_key": f"cost-gate-{uuid.uuid4().hex[:12]}",
            "receipts": [
                {
                    "purchase_item_id": item_id,
                    "batch_number": f"B-{uuid.uuid4().hex[:6]}",
                    "expiry_date": FUTURE,
                    "quantity": "10",
                }
            ],
        },
    )


async def test_purchase_order_receiving_keeps_working_but_hides_cost(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    """A pharmacist receives goods-in and never sees what it cost."""
    manager_csrf = await _login(client, db_session, "branch_manager")
    po_id, item_id = await _approved_po(client, manager_csrf, db_session, branch)

    pharmacist_csrf = await _login(client, db_session, "pharmacist")
    received = await _receive_po(client, pharmacist_csrf, po_id, item_id)
    assert received.status_code == 200, f"pharmacist could not receive: {received.text}"
    data = received.json()["data"]
    assert data["status"] in ("partially_received", "received")
    leaked = [
        (key, value)
        for key, value in _money_values(data)
        if value is not None and value != "" and value != "0.00"
    ]
    assert leaked == [], f"pharmacist received cost on goods-in: {leaked}"
    assert data["items"][0]["unit_cost"] is None

    # The order read is blanked for the pharmacist too...
    order = await client.get(f"/api/v1/purchases/orders/{po_id}")
    assert order.status_code == 200, order.text
    assert order.json()["data"]["items"][0]["unit_cost"] is None
    assert order.json()["data"]["total"] is None

    # ...and a manager still sees the numbers.
    manager_csrf = await _login(client, db_session, "branch_manager")
    seen = await client.get(f"/api/v1/purchases/orders/{po_id}")
    assert seen.status_code == 200, seen.text
    assert Decimal(str(seen.json()["data"]["items"][0]["unit_cost"])) == Decimal("2.00")
    assert Decimal(str(seen.json()["data"]["total"])) > 0


async def test_catalog_import_is_forbidden_without_financial(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch
) -> None:
    """The import file carries a purchase_price column, so it writes cost."""
    pharmacist_csrf = await _login(client, db_session, "pharmacist")
    forbidden = await client.post(
        "/api/v1/catalog/import",
        headers={"X-CSRF-Token": pharmacist_csrf},
        data={"branch_id": str(branch.id), "dry_run": "true"},
        files={"file": ("catalog.csv", b"barcode_or_name,name_ar\n", "text/csv")},
    )
    assert forbidden.status_code == 403, f"pharmacist imported a catalog: {forbidden.text}"

    # The owner holds both permissions: the gate passes and the file is judged
    # on its content instead.
    owner_csrf = await _login(client, db_session, "super_admin")
    owner = await client.post(
        "/api/v1/catalog/import",
        headers={"X-CSRF-Token": owner_csrf},
        data={"branch_id": str(branch.id), "dry_run": "true"},
        files={"file": ("catalog.csv", b"barcode_or_name,name_ar\n", "text/csv")},
    )
    assert owner.status_code != 403, owner.text
