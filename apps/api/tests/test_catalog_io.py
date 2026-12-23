"""Catalog import/export (super_admin only) — template, export, import.

Contract under test (CLAUDE.md "قالب ملف استيراد/تصدير الكاتلوج"):
- Template: header-only sheet + Arabic instructions sheet, generated from the
  same column constant the parser validates against; uploading it unchanged
  must be a harmless no-op.
- Export: pure catalog without a branch; per-ACTIVE-batch quantity rows with a
  branch; ASCII-only filename; audited as catalog.exported.
- Import: dry_run writes nothing; execute creates medications + level-1
  packaging + price history + batches + purchase_in movements + cache deltas;
  updates are idempotent (empty cells keep values, name never renamed);
  round-trip of an exported file re-imports without rejects or duplicates;
  every bad row is rejected with a named reason; catalog.import + CSRF gate.
"""

import datetime as dt
import io
import os
import subprocess
import uuid
from decimal import Decimal
from pathlib import Path

import httpx
import openpyxl
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.models import (
    Branch,
    Medication,
    MedicationBarcode,
    PrescriptionItem,
    Role,
    User,
)
from pharmaos_api.security.passwords import hash_password
from pharmaos_api.services import catalog_io_service as catalog_io
from pharmaos_api.services import prescription_service
from pharmaos_api.timeutil import pharmacy_today

EXPORT = "/api/v1/catalog/export"
TEMPLATE = "/api/v1/catalog/import-template"
IMPORT = "/api/v1/catalog/import"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

FUTURE = (pharmacy_today() + dt.timedelta(days=365)).isoformat()

_REPO_ROOT = Path(__file__).resolve().parents[3]
_SEED_FILE = _REPO_ROOT / "packages" / "db" / "seeds" / "rbac_seed.sql"


@pytest.fixture(scope="session", autouse=True)
def _fresh_rbac_seed() -> None:
    """Boot migrations are skipped in the test env, so a test DB migrated
    before the latest permissions.ts change would 403 super_admin on the new
    codes. The seed is idempotent ("code wins") — apply it like test_rbac."""
    subprocess.run(
        ["psql", os.environ["DATABASE_URL"], "-v", "ON_ERROR_STOP=1", "-q", "-f", str(_SEED_FILE)],
        check=True,
        capture_output=True,
    )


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
async def admin(client: httpx.AsyncClient, db_session: AsyncSession):
    csrf = await _login(client, await _seed_user(db_session, "super_admin"))
    return client, csrf


@pytest.fixture
async def branch(db_session: AsyncSession) -> Branch:
    b = Branch(name=f"فرع {uuid.uuid4().hex[:6]}", country_code="EG", currency_code="EGP")
    db_session.add(b)
    await db_session.commit()
    return b


def _xlsx(rows: list[dict[str, str]]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(list(catalog_io._COLUMNS))  # noqa: SLF001 — the shared format contract
    for row in rows:
        ws.append([row.get(c, "") for c in catalog_io._COLUMNS])  # noqa: SLF001
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def _csv_bytes(rows: list[dict[str, str]]) -> bytes:
    """CSV twin of _xlsx — with a UTF-8 BOM, exactly like the system's own
    exports, so the parser's utf-8-sig path is what gets exercised."""
    lines = [",".join(catalog_io._COLUMNS)]  # noqa: SLF001
    for row in rows:
        lines.append(",".join(row.get(c, "") for c in catalog_io._COLUMNS))  # noqa: SLF001
    return ("\ufeff" + "\n".join(lines) + "\n").encode("utf-8")


async def _post_import(
    client, csrf, branch_id, payload: bytes, *, name="catalog.xlsx", dry_run=True, csrf_on=True
):
    headers = {"X-CSRF-Token": csrf} if csrf_on else {}
    return await client.post(
        IMPORT,
        data={"branch_id": str(branch_id), "dry_run": str(dry_run).lower()},
        files={"file": (name, payload, XLSX_MIME)},
        headers=headers,
    )


def _row(name: str, **kw: str) -> dict[str, str]:
    base = {"trade_name_en": name, "expiry_date": FUTURE}
    base.update(kw)
    return base


async def _med_count(db_session: AsyncSession) -> int:
    return len(
        (await db_session.execute(text("SELECT id FROM medications WHERE NOT is_deleted"))).all()
    )


# ------------------------------ template ------------------------------


async def test_template_shape(admin):
    client, csrf = admin
    r = await client.get(TEMPLATE)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith(XLSX_MIME)
    wb = openpyxl.load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["القالب", "تعليمات"]
    rows = list(wb.worksheets[0].iter_rows(values_only=True))
    assert [c.lower() for c in rows[0]] == list(catalog_io._COLUMNS)  # noqa: SLF001
    assert len(rows) == 1  # header only — nothing importable by accident
    # the instructions sheet documents every column
    doc_rows = list(wb.worksheets[1].iter_rows(values_only=True))
    documented = {r[0] for r in doc_rows if r and r[0] in catalog_io._COLUMNS}  # noqa: SLF001
    assert documented == set(catalog_io._COLUMNS)  # noqa: SLF001


async def test_template_upload_is_noop(admin, branch):
    client, csrf = admin
    r = await client.get(TEMPLATE)
    resp = await _post_import(client, csrf, branch.id, r.content, name="catalog_template.xlsx")
    assert resp.status_code == 200, resp.text
    report = resp.json()["data"]
    assert report["total"] == 0 and report["rejected"] == []


async def test_template_permission_denied(client, db_session: AsyncSession):
    await _login(client, await _seed_user(db_session, "pharmacist"))
    assert (await client.get(TEMPLATE)).status_code == 403
    assert (await client.get(EXPORT)).status_code == 403


# ------------------------------- export -------------------------------


async def test_export_catalog_only_and_with_branch(admin, branch, db_session: AsyncSession):
    client, csrf = admin
    med = Medication(trade_name=f"Export {uuid.uuid4().hex[:6]}", trade_name_ar="دواء تصدير")
    db_session.add(med)
    await db_session.commit()

    r = await client.get(EXPORT)
    assert r.status_code == 200, r.text
    wb = openpyxl.load_workbook(io.BytesIO(r.content))
    rows = list(wb.worksheets[0].iter_rows(values_only=True))
    assert [c.lower() for c in rows[0]] == list(catalog_io._COLUMNS)  # noqa: SLF001
    med_row = next(x for x in rows[1:] if x[0] == med.trade_name)
    idx = {c: i for i, c in enumerate(catalog_io._COLUMNS)}  # noqa: SLF001
    # openpyxl reads written empty cells back as None
    assert not med_row[idx["branch"]] and not med_row[idx["quantity"]]

    # receive a batch through the normal API, then export that branch
    body = {
        "branch_id": str(branch.id),
        "medication_id": str(med.id),
        "batch_number": "B-EXP-1",
        "expiry_date": FUTURE,
        "quantity": "7.5",
        "purchase_price": "3.25",
    }
    rr = await client.post("/api/v1/inventory/receive", headers={"X-CSRF-Token": csrf}, json=body)
    assert rr.status_code == 200, rr.text

    r2 = await client.get(EXPORT, params={"branch_id": str(branch.id)})
    assert r2.status_code == 200
    assert branch.id.hex[:8] in r2.headers["content-disposition"]
    wb2 = openpyxl.load_workbook(io.BytesIO(r2.content))
    rows2 = list(wb2.worksheets[0].iter_rows(values_only=True))[1:]
    batch_rows = [x for x in rows2 if x[0] == med.trade_name]
    assert len(batch_rows) == 1  # one row per active batch — no extra catalog row
    assert batch_rows[0][idx["batch_number"]] == "B-EXP-1"
    assert batch_rows[0][idx["quantity"]] == "7.500"  # Numeric(12,3) string
    assert batch_rows[0][idx["branch"]] == branch.name

    # the export is audited
    log = (
        await db_session.execute(
            text(
                "SELECT action FROM audit_logs WHERE action = 'catalog.exported' "
                "ORDER BY created_at DESC LIMIT 1"
            )
        )
    ).scalar()
    assert log == "catalog.exported"


async def test_export_unknown_branch_422(admin):
    client, _ = admin
    r = await client.get(EXPORT, params={"branch_id": str(uuid.uuid4())})
    assert r.status_code == 422


# ------------------------------- import -------------------------------


async def test_import_dry_run_writes_nothing(admin, branch, db_session: AsyncSession):
    client, csrf = admin
    before = await _med_count(db_session)
    payload = _xlsx([_row("ImportDry New", price_egp="10.00", quantity="5", batch_number="B1")])
    resp = await _post_import(client, csrf, branch.id, payload)
    assert resp.status_code == 200, resp.text
    report = resp.json()["data"]
    assert report["dry_run"] is True and report["to_create"] == 1 and report["batches"] == 1
    assert await _med_count(db_session) == before


async def test_import_execute_creates_full_chain(admin, branch, db_session: AsyncSession):
    client, csrf = admin
    name = f"ImportExec {uuid.uuid4().hex[:6]}"
    payload = _xlsx(
        [
            _row(
                name,
                trade_name_ar="دواء استيراد",
                price_egp="12.50",
                quantity="10",
                batch_number="B-X1",
                purchase_price="8.00",
            )
        ]
    )
    resp = await _post_import(client, csrf, branch.id, payload, dry_run=False)
    assert resp.status_code == 200, resp.text
    report = resp.json()["data"]
    assert report["created"] == 1 and report["batches"] == 1

    med = (
        await db_session.execute(select(Medication).where(Medication.trade_name == name))
    ).scalar_one()
    pkg = (
        await db_session.execute(
            text(
                "SELECT selling_price, price_source FROM medication_packaging "
                "WHERE medication_id = :m AND level = 1"
            ).bindparams(m=med.id)
        )
    ).one()
    assert str(pkg.selling_price) == "12.50" and pkg.price_source == "import"
    hist = (
        await db_session.execute(
            text(
                "SELECT old_price, new_price, price_source FROM medication_price_history "
                "WHERE medication_id = :m"
            ).bindparams(m=med.id)
        )
    ).one()
    assert hist.old_price is None and str(hist.new_price) == "12.50"
    batch = (
        await db_session.execute(
            text(
                "SELECT b.quantity, m.movement_type, m.reference_type FROM medication_batches b "
                "JOIN stock_movements m ON m.batch_id = b.id "
                "WHERE b.medication_id = :m AND b.branch_id = :br"
            ).bindparams(m=med.id, br=branch.id)
        )
    ).one()
    assert str(batch.quantity) == "10.000"
    assert batch.movement_type == "purchase_in" and batch.reference_type == "catalog_import"
    cached = (
        await db_session.execute(
            text(
                "SELECT cached_quantity FROM branch_inventory "
                "WHERE branch_id = :br AND medication_id = :m"
            ).bindparams(br=branch.id, m=med.id)
        )
    ).scalar()
    assert str(cached) == "10.000"
    log = (
        await db_session.execute(
            text("SELECT action FROM audit_logs WHERE action = 'catalog.imported' LIMIT 1")
        )
    ).scalar()
    assert log == "catalog.imported"


async def test_import_updates_existing_idempotently(admin, branch, db_session: AsyncSession):
    client, csrf = admin
    med = Medication(
        trade_name=f"ImportUpd {uuid.uuid4().hex[:6]}",
        scientific_name="Old Molecule",
        manufacturer="Old Co",
    )
    db_session.add(med)
    await db_session.commit()
    await db_session.execute(
        text(
            "INSERT INTO medication_packaging (medication_id, level, unit_id, name_ar, "
            "is_sellable, selling_price, is_default_sale, price_source) "
            "SELECT :m, 1, id, 'علبة', TRUE, 5.00, TRUE, 'manual' FROM units LIMIT 1"
        ).bindparams(m=med.id)
    )
    await db_session.commit()

    # empty cells keep values; provided price updates level-1 + history
    payload = _xlsx([_row(med.trade_name, price_egp="6.00")])
    resp = await _post_import(client, csrf, branch.id, payload, dry_run=False)
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["updated"] == 1
    pkg = (
        await db_session.execute(
            text("SELECT scientific_name, manufacturer FROM medications WHERE id = :m").bindparams(
                m=med.id
            )
        )
    ).one()
    assert pkg.scientific_name == "Old Molecule" and pkg.manufacturer == "Old Co"
    price = (
        await db_session.execute(
            text(
                "SELECT p.selling_price, h.old_price, h.new_price, h.price_source "
                "FROM medication_packaging p JOIN medication_price_history h "
                "ON h.packaging_id = p.id WHERE p.medication_id = :m AND p.level = 1 "
                "ORDER BY h.created_at DESC LIMIT 1"
            ).bindparams(m=med.id)
        )
    ).one()
    assert str(price.selling_price) == "6.00" and str(price.old_price) == "5.00"
    assert price.price_source == "import"


async def test_import_round_trip_clean(admin, branch):
    client, csrf = admin
    name = f"ImportRT {uuid.uuid4().hex[:6]}"
    payload = _xlsx([_row(name, price_egp="9.00", quantity="4", batch_number="B-RT")])
    resp = await _post_import(client, csrf, branch.id, payload, dry_run=False)
    assert resp.status_code == 200, resp.text

    exported = await client.get(EXPORT, params={"branch_id": str(branch.id)})
    assert exported.status_code == 200
    # re-import ONLY this medication's rows — the shared test DB holds
    # security-corpus names that must not leak into the round-trip assertion
    wb = openpyxl.load_workbook(io.BytesIO(exported.content))
    data_rows = list(wb.worksheets[0].iter_rows(values_only=True))
    cols = [str(c).lower() if c is not None else "" for c in data_rows[0]]
    mine = [
        {c: ("" if v is None else str(v)) for c, v in zip(cols, row, strict=False)}
        for row in data_rows[1:]
        if row and row[0] == name
    ]
    assert len(mine) == 1  # one row per active batch — no extra catalog row
    again = await _post_import(client, csrf, branch.id, _xlsx(mine), name="roundtrip.xlsx")
    assert again.status_code == 200, again.text
    report = again.json()["data"]
    # the catalog row AND the batch row both match the existing medication —
    # duplicates are only per (medication, batch_number), so nothing is rejected
    assert report["rejected"] == []
    assert report["to_update"] == 1
    # The exported batch already exists on the branch: re-importing the file must
    # NOT book it again (it used to, and 4 became 8 on hand).
    assert report["batches"] == 0
    assert report["batches_skipped"] == 1
    assert report["quantity_total"] == "0"


async def test_import_rejects_bad_rows_with_reasons(admin, branch):
    client, csrf = admin
    payload = _xlsx(
        [
            _row("", price_egp="1"),  # empty_name
            _row("Bad Price", price_egp="abc"),  # bad_price
            _row("No Batch", price_egp="2.00", quantity="3"),  # missing_batch_number
            _row(
                "No Expiry", price_egp="2.00", expiry_date="", quantity="3", batch_number="B1"
            ),  # missing_expiry
            _row(
                "Bad Expiry",
                price_egp="2.00",
                quantity="3",
                batch_number="B1",
                expiry_date="31/05/2027",
            ),
            _row(
                "Stale",
                price_egp="2.00",
                quantity="3",
                batch_number="B1",
                expiry_date=(pharmacy_today() - dt.timedelta(days=1)).isoformat(),
            ),
            _row("Bad Qty", price_egp="2.00", quantity="-2", batch_number="B1"),  # bad_quantity
            _row("Wrong Branch", price_egp="2.00", branch="فرع آخر"),  # branch_mismatch
            _row(
                "Dup", price_egp="2.00", quantity="1", batch_number="B9"
            ),  # duplicate_batch_in_file
            _row("Dup", price_egp="2.00", quantity="2", batch_number="B9"),
        ]
    )
    resp = await _post_import(client, csrf, branch.id, payload)
    assert resp.status_code == 200, resp.text
    report = resp.json()["data"]
    reasons = {r["reason"] for r in report["rejected"]}
    assert reasons == {
        "empty_name",
        "bad_price",
        "missing_batch_number",
        "missing_expiry",
        "bad_expiry",
        "expired_batch",
        "bad_quantity",
        "branch_mismatch",
        "duplicate_batch_in_file",
    }
    dup_rows = [r["row"] for r in report["rejected"] if r["reason"] == "duplicate_batch_in_file"]
    # first occurrence applies, the repeat is rejected — no silent last-wins
    assert dup_rows == [11]


async def test_import_rejects_long_trade_names_without_unexpected_error(admin, branch, db_session):
    """Names beyond the medication column limit are row validation errors.

    This guards the regression where the insert truncated the name to 255
    characters but the in-memory lookup still used the full key, producing a
    server-side KeyError for a bulk file.
    """
    client, csrf = admin
    long_names = [f"Long import {i} " + ("x" * 260) for i in range(31)]
    payload = _xlsx([_row(name) for name in long_names])
    before = await _med_count(db_session)

    preview_resp = await _post_import(client, csrf, branch.id, payload)
    assert preview_resp.status_code == 200, preview_resp.text
    preview = preview_resp.json()["data"]
    assert preview["total"] == 31
    assert len(preview["rejected"]) == 31
    assert {row["reason"] for row in preview["rejected"]} == {"trade_name_too_long"}

    execute_resp = await _post_import(client, csrf, branch.id, payload, dry_run=False)
    assert execute_resp.status_code == 200, execute_resp.text
    execute = execute_resp.json()["data"]
    assert execute["aborted"] is True
    assert len(execute["rejected"]) == 31
    assert await _med_count(db_session) == before


async def test_a_second_live_medication_with_the_same_name_is_refused(
    admin, branch, db_session: AsyncSession
):
    """The duplicate guard now gets there first: two live medications cannot share
    a trade name, so the import's ambiguous_name branch is unreachable for live
    rows and stays only as a safety net for restored data. The second row is
    refused at the index even when the case differs, because the key is casefolded.
    """
    shared = f"Ambig {uuid.uuid4().hex[:6]}"
    db_session.add(Medication(trade_name=shared))
    await db_session.commit()
    db_session.add(Medication(trade_name=shared.upper()))
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


async def test_import_csv_with_bom(admin, branch, db_session: AsyncSession):
    client, csrf = admin
    name = f"ImportCSV {uuid.uuid4().hex[:6]}"
    payload = _csv_bytes(
        [
            _row(
                name,
                trade_name_ar="دواء CSV",
                price_egp="9.00",
                quantity="2.5",
                batch_number="B-CSV",
                purchase_price="1.00",
            )
        ]
    )
    resp = await _post_import(client, csrf, branch.id, payload, name="catalog.csv", dry_run=False)
    assert resp.status_code == 200, resp.text
    report = resp.json()["data"]
    assert report["created"] == 1 and report["batches"] == 1
    med = (
        await db_session.execute(select(Medication).where(Medication.trade_name == name))
    ).scalar_one()
    assert med.trade_name_ar == "دواء CSV"


async def test_import_permission_and_csrf(client, db_session: AsyncSession, branch):
    # cashier: denied even with a valid session
    cashier_csrf = await _login(client, await _seed_user(db_session, "cashier"))
    r = await _post_import(client, cashier_csrf, branch.id, _xlsx([_row("X")]))
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "E-AUTH-002"
    # super_admin without the CSRF header: rejected
    admin_csrf = await _login(client, await _seed_user(db_session, "super_admin"))
    r2 = await _post_import(client, admin_csrf, branch.id, _xlsx([_row("X")]), csrf_on=False)
    assert r2.status_code == 403


async def test_import_caps(admin, branch):
    client, csrf = admin
    # The cap must clear a real pharmacy catalog: 33,374 rows is a live file.
    assert catalog_io.CATALOG_IMPORT_MAX_ROWS == 60_000  # noqa: SLF001
    assert catalog_io.CATALOG_IMPORT_MAX_BYTES == 25 * 1024 * 1024  # noqa: SLF001
    payload = _csv_bytes(
        [
            {"trade_name_en": f"CapRow {i}", "branch": branch.name}
            for i in range(catalog_io.CATALOG_IMPORT_MAX_ROWS + 1)  # noqa: SLF001
        ]
    )
    resp = await _post_import(client, csrf, branch.id, payload, name="big.csv")
    assert resp.status_code == 422
    # The screen shows the server's words, so they must name the real limit.
    assert "60,000" in resp.json()["error"]["message"]


async def test_import_bytes_cap(admin, branch):
    client, csrf = admin
    oversized = b"trade_name_en\n" + b"x" * (
        catalog_io.CATALOG_IMPORT_MAX_BYTES + 1
    )  # noqa: SLF001
    resp = await _post_import(client, csrf, branch.id, oversized, name="huge.csv")
    assert resp.status_code == 422


async def test_import_accepts_two_letter_shelf(admin, branch):
    """AA1/AB12/ZZ9 are real aisle+rack codes: the import must slot them, not
    reject the row as invalid_shelf (33,296 rows of a live catalog died here)."""
    client, csrf = admin
    rows = [
        _row(
            f"TwoLetter A {uuid.uuid4().hex[:6]}",
            price_egp="5.00",
            quantity="1",
            batch_number="B-AA-1",
            shelf_location="AA1",
        ),
        _row(
            f"TwoLetter B {uuid.uuid4().hex[:6]}",
            price_egp="5.00",
            quantity="1",
            batch_number="B-AB-12",
            shelf_location="AB12",
        ),
        _row(
            f"TwoLetter C {uuid.uuid4().hex[:6]}",
            price_egp="5.00",
            quantity="1",
            batch_number="B-ZZ-9",
            shelf_location="ZZ9",
        ),
    ]
    preview = await _post_import(client, csrf, branch.id, _xlsx(rows), dry_run=True)
    assert preview.status_code == 200, preview.text
    assert preview.json()["data"]["rejected"] == []

    execute = await _post_import(client, csrf, branch.id, _xlsx(rows), dry_run=False)
    assert execute.status_code == 200, execute.text
    report = execute.json()["data"]
    assert report["aborted"] is False
    assert report["rejected"] == []

    inv = await client.get("/api/v1/inventory", params={"branch_id": str(branch.id)})
    assert inv.status_code == 200, inv.text
    slotted = {
        str(x["trade_name"]): x["shelf_location"]
        for x in inv.json()["data"]
        if str(x["trade_name"]).startswith("TwoLetter ") and x["shelf_location"]
    }
    assert sorted(slotted.values()) == ["AA1", "AB12", "ZZ9"]


async def test_import_rejects_empty_price_on_a_new_medication(admin, branch):
    """A row with no price_egp used to create a sellable product at 0.00 that
    then rang up for free. A NEW medication now needs a price; the row is
    rejected with its own reason instead of being created for nothing."""
    client, csrf = admin
    name = f"NoPrice {uuid.uuid4().hex[:6]}"
    payload = _xlsx([_row(name)])  # no price_egp at all
    preview = await _post_import(client, csrf, branch.id, payload, dry_run=True)
    assert preview.status_code == 200, preview.text
    data = preview.json()["data"]
    assert [r["reason"] for r in data["rejected"]] == ["empty_price"]
    assert data["rejected"][0]["row"] == 2
    assert data["to_create"] == 0

    execute = await _post_import(client, csrf, branch.id, payload, dry_run=False)
    assert execute.status_code == 200, execute.text
    assert execute.json()["data"]["aborted"] is True
    assert execute.json()["data"]["rejected"][0]["reason"] == "empty_price"


async def test_import_rejects_explicit_zero_price(admin, branch):
    client, csrf = admin
    payload = _xlsx([_row(f"ZeroPrice {uuid.uuid4().hex[:6]}", price_egp="0.00")])
    preview = await _post_import(client, csrf, branch.id, payload, dry_run=True)
    assert preview.status_code == 200, preview.text
    assert [r["reason"] for r in preview.json()["data"]["rejected"]] == ["zero_price"]


async def test_import_existing_medication_keeps_its_price_when_the_cell_is_empty(
    admin, branch, db_session: AsyncSession
):
    """The empty-cell-keeps-the-value rule still holds for a medication that
    already exists: only a NEW one is refused."""
    client, csrf = admin
    name = f"KeepPrice {uuid.uuid4().hex[:6]}"
    first = await _post_import(
        client, csrf, branch.id, _xlsx([_row(name, price_egp="12.50")]), dry_run=False
    )
    assert first.status_code == 200, first.text
    assert first.json()["data"]["aborted"] is False

    again = await _post_import(client, csrf, branch.id, _xlsx([_row(name)]), dry_run=True)
    assert again.status_code == 200, again.text
    assert again.json()["data"]["rejected"] == []

    price = (
        await db_session.execute(
            text("""
                SELECT mp.selling_price
                FROM medication_packaging mp
                JOIN medications m ON m.id = mp.medication_id
                WHERE m.trade_name = :name AND mp.level = 1 AND NOT mp.is_deleted
                """),
            {"name": name},
        )
    ).scalar_one()
    assert str(price) == "12.50"


async def test_import_twice_does_not_double_stock(admin, branch, db_session: AsyncSession):
    """Loading the same file twice used to book the batch twice: one batch of 10
    became two batches and 20 on hand. The in-file seen-set never looked at the
    database, so a second load must now be a no-op."""
    client, csrf = admin
    name = f"TwiceImport {uuid.uuid4().hex[:6]}"
    rows = [_row(name, price_egp="10.00", quantity="10", batch_number="B-TW-1")]

    first = await _post_import(client, csrf, branch.id, _xlsx(rows), dry_run=False)
    assert first.status_code == 200, first.text
    first_data = first.json()["data"]
    assert first_data["aborted"] is False
    assert first_data["batches"] == 1
    assert first_data["batches_skipped"] == 0

    async def stock() -> str:
        row = (
            await db_session.execute(
                text("""
                    SELECT bi.cached_quantity
                    FROM branch_inventory bi
                    JOIN medications m ON m.id = bi.medication_id
                    WHERE m.trade_name = :name AND bi.branch_id = :branch
                    """),
                {"name": name, "branch": branch.id},
            )
        ).scalar_one()
        return str(row)

    assert await stock() == "10.000"

    preview = await _post_import(client, csrf, branch.id, _xlsx(rows), dry_run=True)
    assert preview.status_code == 200, preview.text
    assert preview.json()["data"]["batches_skipped"] == 1
    assert preview.json()["data"]["batches"] == 0

    second = await _post_import(client, csrf, branch.id, _xlsx(rows), dry_run=False)
    assert second.status_code == 200, second.text
    second_data = second.json()["data"]
    assert second_data["aborted"] is False
    assert second_data["batches"] == 0
    assert second_data["batches_skipped"] == 1
    assert second_data["quantity_total"] == "0"
    assert await stock() == "10.000"

    batch_count = (
        await db_session.execute(
            text("""
                SELECT count(*) FROM medication_batches b
                JOIN medications m ON m.id = b.medication_id
                WHERE m.trade_name = :name AND NOT b.is_deleted
                """),
            {"name": name},
        )
    ).scalar_one()
    assert batch_count == 1


async def test_import_rejects_three_letters_and_leading_zero(admin, branch):
    client, csrf = admin
    payload = _xlsx(
        [
            _row("Bad A0", price_egp="2.00", shelf_location="A0"),
            _row("Bad 1A", price_egp="2.00", shelf_location="1A"),
            _row("Bad AAA1", price_egp="2.00", shelf_location="AAA1"),
        ]
    )
    preview = await _post_import(client, csrf, branch.id, payload, dry_run=True)
    assert preview.status_code == 200, preview.text
    assert [r["reason"] for r in preview.json()["data"]["rejected"]] == ["invalid_shelf"] * 3
    # every rejection carries its spreadsheet row number so the user can find it
    assert [r["row"] for r in preview.json()["data"]["rejected"]] == [2, 3, 4]


async def test_import_unsupported_type(admin, branch):
    client, csrf = admin
    resp = await _post_import(client, csrf, branch.id, b"hello", name="catalog.txt")
    assert resp.status_code == 422
    assert "Unsupported" in resp.json()["error"]["message"]


# --------------------------- all-or-nothing execute ---------------------------


async def test_import_execute_aborts_on_any_rejected_row(admin, branch, db_session: AsyncSession):
    """ALL-OR-NOTHING: one bad row in an execute call aborts the WHOLE import —
    even fully-valid rows in the same file write NOTHING (review decision:
    a partial stock import is worse than a failed one)."""
    client, csrf = admin
    before_meds = await _med_count(db_session)
    name = f"AbortOK {uuid.uuid4().hex[:6]}"
    payload = _xlsx(
        [
            _row(name, price_egp="5.00", quantity="3", batch_number="B-OK"),
            _row("Abort Bad Row", price_egp="not-a-price"),
        ]
    )
    resp = await _post_import(client, csrf, branch.id, payload, dry_run=False)
    assert resp.status_code == 200, resp.text
    report = resp.json()["data"]
    assert report["aborted"] is True
    assert report["created"] == 0 and report["batches"] == 0
    assert [r["reason"] for r in report["rejected"]] == ["bad_price"]
    assert await _med_count(db_session) == before_meds, "valid row wrote nothing either"


async def test_import_execute_aborts_on_apply_failure_rolls_back(
    admin, branch, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
):
    """An apply-time failure (a race that passed validation) rolls back the
    ENTIRE transaction — medications, packaging, prices, batches, cache — and
    the response names the failing row."""
    from pharmaos_api.errors import ApiError, ErrorCode
    from pharmaos_api.services import inventory_service

    client, csrf = admin
    before_meds = await _med_count(db_session)
    before_batches = (
        await db_session.execute(text("SELECT count(*) FROM medication_batches"))
    ).scalar_one()

    real_receive = inventory_service.receive_batch
    calls = {"n": 0}

    async def flaky_receive(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:  # 2nd batch row "races" at apply time
            raise ApiError(ErrorCode.STOCK_INSUFFICIENT, 422, message="simulated race")
        return await real_receive(*args, **kwargs)

    monkeypatch.setattr(inventory_service, "receive_batch", flaky_receive)

    n1, n2 = f"Rollback1 {uuid.uuid4().hex[:6]}", f"Rollback2 {uuid.uuid4().hex[:6]}"
    payload = _xlsx(
        [
            _row(n1, price_egp="5.00", quantity="3", batch_number="B-R1"),
            _row(n2, price_egp="6.00", quantity="4", batch_number="B-R2"),
        ]
    )
    resp = await _post_import(client, csrf, branch.id, payload, dry_run=False)
    assert resp.status_code == 200, resp.text
    report = resp.json()["data"]
    assert report["aborted"] is True
    assert [r["reason"] for r in report["rejected"]] == ["apply_failed"]
    assert report["rejected"][0]["row"] == 3
    assert await _med_count(db_session) == before_meds, "first row rolled back too"
    after_batches = (
        await db_session.execute(text("SELECT count(*) FROM medication_batches"))
    ).scalar_one()
    assert after_batches == before_batches
    cache = (
        await db_session.execute(
            text(
                "SELECT count(*) FROM branch_inventory bi JOIN medications m "
                "ON m.id = bi.medication_id WHERE m.trade_name IN (:a, :b)"
            ).bindparams(a=n1, b=n2)
        )
    ).scalar_one()
    assert cache == 0, "cache deltas rolled back too"


async def test_import_10k_rows_single_transaction(admin, branch, db_session: AsyncSession):
    """Size probe (~10k rows, the review's requested scale): one transaction,
    timed — total wall clock is the lock-duration proxy (there is exactly ONE
    commit). Prints the duration; the ceiling guards against pathology."""
    import time as time_module

    client, csrf = admin
    stamp = uuid.uuid4().hex[:6]
    payload = _csv_bytes(
        [
            _row(
                f"Bulk {stamp} {i}",
                price_egp="10.00",
                quantity="5",
                batch_number=f"BLK-{i}",
                purchase_price="7.00",
            )
            for i in range(10_000)
        ]
    )
    started = time_module.perf_counter()
    resp = await _post_import(client, csrf, branch.id, payload, name="bulk10k.csv", dry_run=False)
    elapsed = time_module.perf_counter() - started
    assert resp.status_code == 200, resp.text
    report = resp.json()["data"]
    assert report["aborted"] is False
    assert report["created"] == 10_000
    assert report["batches"] == 10_000
    assert report["quantity_total"] == "50000.000"
    print(f"\n10k-row import: {elapsed:.1f}s (single transaction)")
    assert elapsed < 300, f"10k-row import regressed badly: {elapsed:.1f}s"


# -------------------- optional stock thresholds & shelf --------------------


async def test_export_includes_stock_settings_only_with_branch(
    admin, branch, db_session: AsyncSession
):
    client, csrf = admin
    med = Medication(trade_name=f"ExportSettings {uuid.uuid4().hex[:6]}")
    db_session.add(med)
    await db_session.commit()

    sr = await client.patch(
        "/api/v1/inventory/settings",
        headers={"X-CSRF-Token": csrf},
        json={
            "branch_id": str(branch.id),
            "medication_id": str(med.id),
            "reorder_point": "12",
            "min_stock_level": "5.5",
            "max_stock_level": "100",
            "shelf_location": "b7",
        },
    )
    assert sr.status_code == 200, sr.text

    idx = {c: i for i, c in enumerate(catalog_io._COLUMNS)}  # noqa: SLF001

    # Pure catalog export (no branch): branch-scoped stock settings stay blank
    r_all = await client.get(EXPORT)
    assert r_all.status_code == 200
    wb_all = openpyxl.load_workbook(io.BytesIO(r_all.content))
    rows_all = list(wb_all.worksheets[0].iter_rows(values_only=True))
    med_all = next(x for x in rows_all[1:] if x[0] == med.trade_name)
    assert not med_all[idx["reorder_point"]]
    assert not med_all[idx["min_stock_level"]]
    assert not med_all[idx["max_stock_level"]]
    assert not med_all[idx["shelf_location"]]

    # Branch export: includes settings even when the medication has 0 batches
    r_br = await client.get(EXPORT, params={"branch_id": str(branch.id)})
    assert r_br.status_code == 200
    wb_br = openpyxl.load_workbook(io.BytesIO(r_br.content))
    rows_br = list(wb_br.worksheets[0].iter_rows(values_only=True))
    med_br = next(x for x in rows_br[1:] if x[0] == med.trade_name)
    assert med_br[idx["reorder_point"]] == "12.000"
    assert med_br[idx["min_stock_level"]] == "5.500"
    assert med_br[idx["max_stock_level"]] == "100.000"
    assert med_br[idx["shelf_location"]] == "B7"


async def test_import_stock_settings_and_shelf_optional_without_quantity(
    admin, branch, db_session: AsyncSession
):
    client, csrf = admin
    branch_id = branch.id
    name = f"ImportSettings {uuid.uuid4().hex[:6]}"

    # 1) Create medication with settings + normalized shelf ("a-3" -> "A3") and NO quantity
    payload = _xlsx(
        [
            _row(
                name,
                price_egp="5.00",
                reorder_point="15",
                min_stock_level="4.5",
                max_stock_level="80",
                shelf_location="a-3",
            )
        ]
    )
    resp = await _post_import(client, csrf, branch_id, payload, dry_run=False)
    assert resp.status_code == 200, resp.text
    report = resp.json()["data"]
    assert report["created"] == 1 and report["batches"] == 0 and report["rejected"] == []

    inv = (
        await db_session.execute(
            text(
                "SELECT bi.cached_quantity, bi.reorder_point, bi.min_stock_level, "
                "bi.max_stock_level, bi.shelf_location "
                "FROM branch_inventory bi JOIN medications m ON m.id = bi.medication_id "
                "WHERE bi.branch_id = :br AND m.trade_name = :n"
            ).bindparams(br=branch_id, n=name)
        )
    ).one()
    assert str(inv.cached_quantity) == "0.000"
    assert str(inv.reorder_point) == "15.000"
    assert str(inv.min_stock_level) == "4.500"
    assert str(inv.max_stock_level) == "80.000"
    assert inv.shelf_location == "A3"
    await db_session.commit()

    # 2) Idempotent partial update: only reorder_point filled -> other settings preserved
    payload2 = _xlsx([_row(name, reorder_point="20")])
    resp2 = await _post_import(client, csrf, branch_id, payload2, dry_run=False)
    assert resp2.status_code == 200, resp2.text
    assert resp2.json()["data"]["updated"] == 1

    inv2 = (
        await db_session.execute(
            text(
                "SELECT bi.reorder_point, bi.min_stock_level, "
                "bi.max_stock_level, bi.shelf_location "
                "FROM branch_inventory bi JOIN medications m ON m.id = bi.medication_id "
                "WHERE bi.branch_id = :br AND m.trade_name = :n"
            ).bindparams(br=branch_id, n=name)
        )
    ).one()
    assert str(inv2.reorder_point) == "20.000"
    assert str(inv2.min_stock_level) == "4.500"
    assert str(inv2.max_stock_level) == "80.000"
    assert inv2.shelf_location == "A3"


async def test_import_legacy_headers_without_optional_columns(admin, branch):
    client, csrf = admin
    legacy_cols = [
        c for c in catalog_io._COLUMNS if c not in catalog_io._OPTIONAL_COLUMNS
    ]  # noqa: SLF001

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(legacy_cols)
    r_xlsx = _row(f"LegacyXlsx {uuid.uuid4().hex[:6]}", price_egp="5.00")
    ws.append([r_xlsx.get(c, "") for c in legacy_cols])
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()

    resp_xlsx = await _post_import(client, csrf, branch.id, buf.getvalue(), dry_run=False)
    assert resp_xlsx.status_code == 200, resp_xlsx.text
    assert resp_xlsx.json()["data"]["created"] == 1
    assert resp_xlsx.json()["data"]["rejected"] == []

    r_csv = _row(f"LegacyCsv {uuid.uuid4().hex[:6]}", price_egp="7.50")
    csv_row = ",".join(r_csv.get(c, "") for c in legacy_cols)
    csv_payload = ("\ufeff" + ",".join(legacy_cols) + "\n" + csv_row + "\n").encode("utf-8")
    resp_csv = await _post_import(
        client, csrf, branch.id, csv_payload, name="legacy.csv", dry_run=False
    )
    assert resp_csv.status_code == 200, resp_csv.text
    assert resp_csv.json()["data"]["created"] == 1
    assert resp_csv.json()["data"]["rejected"] == []


async def test_import_rejects_bad_stock_settings_and_invalid_shelf(
    admin, branch, db_session: AsyncSession
):
    client, csrf = admin
    before = await _med_count(db_session)
    valid_name = f"ValidBeforeBad {uuid.uuid4().hex[:6]}"
    payload = _xlsx(
        [
            _row(valid_name, price_egp="10.00", shelf_location="B7"),
            _row("Neg Reorder", price_egp="2.00", reorder_point="-1"),
            _row("Prec Min", price_egp="2.00", min_stock_level="1.2345"),
            _row("Over Max", price_egp="2.00", max_stock_level="1000001"),
            _row("Bad Shelf", price_egp="2.00", shelf_location="BADSHELF"),
            _row("Dash Shelf", price_egp="2.00", shelf_location="---"),
        ]
    )
    preview = await _post_import(client, csrf, branch.id, payload, dry_run=True)
    assert preview.status_code == 200, preview.text
    reasons = [r["reason"] for r in preview.json()["data"]["rejected"]]
    assert reasons == [
        "bad_reorder_point",
        "bad_min_stock_level",
        "bad_max_stock_level",
        "invalid_shelf",
        "invalid_shelf",
    ]

    # Execute aborts atomically on those rejections
    execute = await _post_import(client, csrf, branch.id, payload, dry_run=False)
    assert execute.status_code == 200, execute.text
    assert execute.json()["data"]["aborted"] is True
    assert await _med_count(db_session) == before


async def test_import_round_trip_with_stock_settings_and_shelf(admin, branch):
    client, csrf = admin
    name = f"RoundTripSS {uuid.uuid4().hex[:6]}"
    payload = _xlsx(
        [
            _row(
                name,
                price_egp="14.00",
                quantity="6",
                batch_number="B-SS-1",
                reorder_point="10",
                min_stock_level="3",
                max_stock_level="50",
                shelf_location="C12",
            )
        ]
    )
    resp = await _post_import(client, csrf, branch.id, payload, dry_run=False)
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["aborted"] is False

    exported = await client.get(EXPORT, params={"branch_id": str(branch.id)})
    assert exported.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(exported.content))
    data_rows = list(wb.worksheets[0].iter_rows(values_only=True))
    cols = [str(c).lower() if c is not None else "" for c in data_rows[0]]
    mine = [
        {c: ("" if v is None else str(v)) for c, v in zip(cols, row, strict=False)}
        for row in data_rows[1:]
        if row and row[0] == name
    ]
    assert len(mine) == 1
    assert mine[0]["reorder_point"] == "10.000"
    assert mine[0]["min_stock_level"] == "3.000"
    assert mine[0]["max_stock_level"] == "50.000"
    assert mine[0]["shelf_location"] == "C12"

    again = await _post_import(client, csrf, branch.id, _xlsx(mine), name="rt_settings.xlsx")
    assert again.status_code == 200, again.text
    report = again.json()["data"]
    assert report["rejected"] == []
    assert report["to_update"] == 1
    assert report["batches"] == 0  # already on the branch: not re-received
    assert report["batches_skipped"] == 1
    assert report["quantity_total"] == "0"


# ------------- prescription / controlled-substance flags (P2-M8 safety) -------------


async def _stored_flags(db_session: AsyncSession, name: str) -> tuple[bool, bool]:
    row = (
        await db_session.execute(
            select(Medication.requires_prescription, Medication.controlled_substance).where(
                Medication.trade_name == name, Medication.is_deleted.is_(False)
            )
        )
    ).one()
    return bool(row[0]), bool(row[1])


async def test_import_new_med_without_flag_cell_fails_closed(admin, branch, db_session):
    """A new medication with no flag cell is created prescription-only and counted
    for review — the column default (FALSE) sold an imported Tramadol as OTC."""
    client, csrf = admin
    name = f"RxDefault {uuid.uuid4().hex[:6]}"
    payload = _xlsx(
        [
            _row(
                name,
                drug_class="Opioid",
                price_egp="15.00",
                quantity="5",
                batch_number="B-RX1",
            )
        ]
    )
    preview = await _post_import(client, csrf, branch.id, payload)
    assert preview.status_code == 200, preview.text
    assert preview.json()["data"]["requires_prescription_defaulted"] == 1
    assert (
        await db_session.execute(select(Medication).where(Medication.trade_name == name))
    ).scalar_one_or_none() is None  # a preview writes nothing

    resp = await _post_import(client, csrf, branch.id, payload, dry_run=False)
    assert resp.status_code == 200, resp.text
    report = resp.json()["data"]
    assert report["created"] == 1
    assert report["requires_prescription_defaulted"] == 1
    # drug_class is never interpreted: the default comes from the empty cell
    assert await _stored_flags(db_session, name) == (True, False)


async def test_import_reads_both_flag_columns(admin, branch, db_session):
    client, csrf = admin
    rx = f"RxYes {uuid.uuid4().hex[:6]}"
    otc = f"RxNo {uuid.uuid4().hex[:6]}"
    payload = _xlsx(
        [
            _row(rx, requires_prescription="1", controlled_substance="1", price_egp="10.00"),
            _row(otc, requires_prescription="0", controlled_substance="false", price_egp="10.00"),
        ]
    )
    resp = await _post_import(client, csrf, branch.id, payload, dry_run=False)
    assert resp.status_code == 200, resp.text
    report = resp.json()["data"]
    assert report["created"] == 2
    assert report["requires_prescription_defaulted"] == 0
    assert await _stored_flags(db_session, rx) == (True, True)
    assert await _stored_flags(db_session, otc) == (False, False)


async def test_import_never_flips_flags_of_an_existing_medication(admin, branch, db_session):
    """An existing medication keeps its stored flags; a file asking for the
    opposite is reported, never applied."""
    client, csrf = admin
    name = f"RxExisting {uuid.uuid4().hex[:6]}"
    db_session.add(
        Medication(trade_name=name, requires_prescription=True, controlled_substance=True)
    )
    await db_session.commit()

    mismatch = _xlsx([_row(name, requires_prescription="0", controlled_substance="0")])
    resp = await _post_import(client, csrf, branch.id, mismatch, dry_run=False)
    assert resp.status_code == 200, resp.text
    report = resp.json()["data"]
    assert report["aborted"] is False
    assert report["flag_mismatch_count"] == 1
    assert report["flag_mismatches"][0]["trade_name"] == name
    assert await _stored_flags(db_session, name) == (True, True)

    # a file that agrees with the stored flags is not a mismatch
    same = _xlsx([_row(name, requires_prescription="1", controlled_substance="true")])
    resp = await _post_import(client, csrf, branch.id, same, dry_run=False)
    assert resp.json()["data"]["flag_mismatch_count"] == 0
    assert await _stored_flags(db_session, name) == (True, True)


async def test_import_rejects_an_unreadable_flag_cell(admin, branch, db_session):
    client, csrf = admin
    name = f"RxBad {uuid.uuid4().hex[:6]}"
    payload = _xlsx([_row(name, requires_prescription="maybe", price_egp="10.00")])
    resp = await _post_import(client, csrf, branch.id, payload, dry_run=False)
    assert resp.status_code == 200, resp.text
    report = resp.json()["data"]
    assert report["aborted"] is True and report["created"] == 0
    assert report["rejected"] == [
        {
            "row": 2,
            "trade_name": name,
            "reason": "bad_requires_prescription",
            "reasons": ["bad_requires_prescription"],
        }
    ]
    assert (
        await db_session.execute(select(Medication).where(Medication.trade_name == name))
    ).scalar_one_or_none() is None


async def test_import_row_reports_a_price_reason_and_a_flag_reason_together(
    admin, branch, db_session
):
    """The two families of checks must not hide each other: a row with a bad
    price AND an unreadable flag comes back with both, and the row count above
    the table stays a row count."""
    client, csrf = admin
    name = f"RxBoth {uuid.uuid4().hex[:6]}"
    payload = _xlsx([_row(name, price_egp="12.345", controlled_substance="maybe")])
    resp = await _post_import(client, csrf, branch.id, payload, dry_run=False)
    assert resp.status_code == 200, resp.text
    report = resp.json()["data"]
    assert report["aborted"] is True
    assert len(report["rejected"]) == 1  # one row, not one reason
    assert report["rejected"][0]["reasons"] == [
        "bad_controlled_substance",
        "bad_price",
    ]
    assert report["rejected"][0]["reason"] == "bad_controlled_substance"


async def test_export_carries_flags_and_reimport_is_clean(admin, branch, db_session):
    """The exported 1/0 cells come back unchanged: re-importing that row is a
    no-op, not a flag mismatch."""
    client, csrf = admin
    name = f"RxRound {uuid.uuid4().hex[:6]}"
    db_session.add(
        Medication(trade_name=name, requires_prescription=True, controlled_substance=True)
    )
    await db_session.commit()

    exported = await client.get(EXPORT)
    assert exported.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(exported.content))
    data_rows = list(wb.worksheets[0].iter_rows(values_only=True))
    cols = [str(c).lower() if c is not None else "" for c in data_rows[0]]
    mine = [
        {c: ("" if v is None else str(v)) for c, v in zip(cols, row, strict=False)}
        for row in data_rows[1:]
        if row and row[0] == name
    ]
    assert len(mine) == 1
    assert mine[0]["requires_prescription"] == "1"
    assert mine[0]["controlled_substance"] == "1"

    again = await _post_import(client, csrf, branch.id, _xlsx(mine), name="rt_flags.xlsx")
    assert again.status_code == 200, again.text
    report = again.json()["data"]
    assert report["rejected"] == []
    assert report["to_create"] == 0
    assert report["flag_mismatch_count"] == 0


async def test_imported_controlled_med_blocks_sale_and_writes_register(
    client, db_session: AsyncSession, branch: Branch
):
    """End to end: the imported medication cannot be sold without a prescription,
    and dispensing it against one appends the controlled-substance register row."""
    username = await _seed_user(db_session, "super_admin")
    csrf = await _login(client, username)
    actor = (await db_session.execute(select(User).where(User.username == username))).scalar_one()

    name = f"RxTramadol {uuid.uuid4().hex[:6]}"
    payload = _xlsx(
        [
            _row(
                name,
                drug_class="Opioid analgesic",
                requires_prescription="1",
                controlled_substance="1",
                price_egp="15.00",
                quantity="10",
                batch_number="B-CTRL-1",
                purchase_price="10.00",
            )
        ]
    )
    resp = await _post_import(client, csrf, branch.id, payload, dry_run=False)
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["created"] == 1

    med = (
        await db_session.execute(select(Medication).where(Medication.trade_name == name))
    ).scalar_one()
    pkg_id = (
        await db_session.execute(
            text(
                "SELECT id FROM medication_packaging "
                "WHERE medication_id = :m AND level = 1 AND NOT is_deleted"
            ).bindparams(m=med.id)
        )
    ).scalar_one()

    def _sale_line(item_id: uuid.UUID | None = None) -> dict[str, object]:
        line: dict[str, object] = {
            "medication_id": str(med.id),
            "packaging_id": str(pkg_id),
            "quantity": "1",
        }
        if item_id is not None:
            line["prescription_item_id"] = str(item_id)
        return line

    # 1) no prescription -> the sale is refused (E-RX-001)
    blocked = await client.post(
        "/api/v1/pos/sale",
        headers={"X-CSRF-Token": csrf},
        json={"branch_id": str(branch.id), "lines": [_sale_line()], "payment_method": "cash"},
    )
    assert blocked.status_code == 422, blocked.text
    assert blocked.json()["error"]["code"] == "E-RX-001"

    # 2) with a prescription -> sold, and the register records the dispense
    rx = await prescription_service.create_prescription(
        db_session,
        actor=actor,
        branch_id=branch.id,
        customer_id=None,
        doctor_name="د. سامي فؤاد",
        doctor_license_no="LIC-5566",
        prescription_date=pharmacy_today(),
        notes=None,
        items=[prescription_service.NewPrescriptionItem(med.id, pkg_id, Decimal("2"))],
    )
    item_id = (
        await db_session.execute(
            select(PrescriptionItem.id).where(PrescriptionItem.prescription_id == rx.id)
        )
    ).scalar_one()

    sold = await client.post(
        "/api/v1/pos/sale",
        headers={"X-CSRF-Token": csrf},
        json={
            "branch_id": str(branch.id),
            "lines": [_sale_line(item_id)],
            "payment_method": "cash",
        },
    )
    assert sold.status_code == 200, sold.text

    logs = (
        await db_session.execute(
            text(
                "SELECT count(*), sum(quantity_dispensed) FROM controlled_substance_log "
                "WHERE medication_id = :m"
            ).bindparams(m=med.id)
        )
    ).one()
    assert logs[0] == 1 and Decimal(logs[1]) == Decimal("1")


async def test_import_row_with_a_barcode_on_a_deleted_medication(admin, branch, db_session):
    """A live barcode can outlive its soft-deleted medication. It must not resolve
    to the deleted record: the preview used to die on the missing name."""
    client, csrf = admin
    dead = Medication(trade_name=f"RxDead {uuid.uuid4().hex[:6]}", is_deleted=True)
    db_session.add(dead)
    await db_session.flush()
    barcode = f"629{uuid.uuid4().int % 10**10:010d}"
    db_session.add(MedicationBarcode(medication_id=dead.id, barcode=barcode))
    await db_session.commit()

    name = f"RxLive {uuid.uuid4().hex[:6]}"
    payload = _xlsx([_row(name, gtin=barcode, price_egp="10.00")])
    preview = await _post_import(client, csrf, branch.id, payload)
    assert preview.status_code == 200, preview.text
    report = preview.json()["data"]
    assert report["to_create"] == 1 and report["rejected"] == []
