"""End-to-end DB + API tests for DDI-M5/M7: ack tokens, re-auth, create_sale interlock, audit."""

import datetime as dt
import uuid
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.config import get_settings
from pharmaos_api.models import (
    Branch,
    DdiAckToken,
    DdiAuditLog,
    DdiIngredient,
    Medication,
    MedicationBatch,
    MedicationIngredient,
    MedicationPackaging,
    Role,
    User,
)
from pharmaos_api.security.passwords import hash_password
from pharmaos_api.timeutil import pharmacy_today

FUTURE = (pharmacy_today() + dt.timedelta(days=365)).isoformat()
DATASET_DIR = str(Path(__file__).resolve().parent / "fixtures" / "ddi_runtime")


async def _seed_user(db_session: AsyncSession, role_code: str) -> tuple[User, str]:
    role = (await db_session.execute(select(Role).where(Role.code == role_code))).scalar_one()
    username = f"{role_code}_{uuid.uuid4().hex[:8]}"
    password = "T3st@user!"
    user = User(
        username=username,
        full_name=f"م {role_code}",
        password_hash=hash_password(password),
        role_id=role.id,
    )
    db_session.add(user)
    await db_session.commit()
    return user, password


async def _login(client: httpx.AsyncClient, username: str, password: str) -> str:
    r = await client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["data"]["csrf_token"]


async def _seed_med_with_ingredient(
    db_session: AsyncSession,
    *,
    branch_id: uuid.UUID,
    name: str,
    ingredient_id: str,
    ingredient_name: str,
) -> tuple[Medication, MedicationPackaging]:
    existing_ing = (
        await db_session.execute(
            select(DdiIngredient).where(DdiIngredient.ingredient_id == ingredient_id)
        )
    ).scalar_one_or_none()
    if existing_ing is None:
        db_session.add(
            DdiIngredient(
                ingredient_id=ingredient_id,
                name=ingredient_name,
                identity_status="rxnorm_observed",
            )
        )
        await db_session.flush()

    med = Medication(trade_name=f"{name} {uuid.uuid4().hex[:6]}", is_active=True)
    db_session.add(med)
    await db_session.flush()

    box_unit_id = (
        await db_session.execute(
            text(
                "INSERT INTO units (name_ar) VALUES (:name) "
                "ON CONFLICT (name_ar) DO UPDATE SET name_ar = EXCLUDED.name_ar "
                "RETURNING id"
            ).bindparams(name="علبة")
        )
    ).scalar_one()

    pkg = MedicationPackaging(
        medication_id=med.id,
        level=1,
        unit_id=box_unit_id,
        name_ar="علبة",
        qty_in_parent=None,
        selling_price=Decimal("50.00"),
        is_default_sale=True,
    )
    db_session.add(pkg)
    db_session.add(
        MedicationIngredient(
            medication_id=med.id,
            ingredient_id=ingredient_id,
            mapping_status="reviewed",
            mapping_source="qa_test",
        )
    )
    db_session.add(
        MedicationBatch(
            branch_id=branch_id,
            medication_id=med.id,
            batch_number=f"B-{uuid.uuid4().hex[:6]}",
            expiry_date=dt.date.fromisoformat(FUTURE),
            quantity=Decimal("100.000"),
            purchase_price=Decimal("25.00"),
            status="active",
        )
    )
    await db_session.commit()
    return med, pkg


@pytest.fixture
async def branch(db_session: AsyncSession) -> Branch:
    b = Branch(name=f"فرع {uuid.uuid4().hex[:6]}", country_code="EG", currency_code="EGP")
    db_session.add(b)
    await db_session.commit()
    return b


@pytest.mark.asyncio
async def test_ddi_sale_requires_ack_and_consumes_token_once(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "ddi_dataset_dir", DATASET_DIR)
    monkeypatch.setattr(get_settings(), "ddi_test_mode", False)

    user, password = await _seed_user(db_session, "pharmacist")
    csrf = await _login(client, user.username, password)
    headers = {"X-CSRF-Token": csrf}

    # Moderate pair: Metformin (ing_rxcui_6809) + Topiramate (ing_rxcui_38404)
    med1, pkg1 = await _seed_med_with_ingredient(
        db_session,
        branch_id=branch.id,
        name="Glucophage",
        ingredient_id="ing_rxcui_6809",
        ingredient_name="metformin",
    )
    med2, pkg2 = await _seed_med_with_ingredient(
        db_session,
        branch_id=branch.id,
        name="Topamax",
        ingredient_id="ing_rxcui_38404",
        ingredient_name="topiramate",
    )

    basket = [
        {"medication_id": str(med1.id), "packaging_id": str(pkg1.id), "quantity": "1"},
        {"medication_id": str(med2.id), "packaging_id": str(pkg2.id), "quantity": "1"},
    ]

    # 1. Sale without ack token -> E-DDI-001
    r_no_ack = await client.post(
        "/api/v1/pos/sale",
        headers=headers,
        json={
            "branch_id": str(branch.id),
            "lines": basket,
            "payment_method": "cash",
            "tendered": "100",
        },
    )
    assert r_no_ack.status_code == 409
    assert r_no_ack.json()["error"]["code"] == "E-DDI-001"

    # 2. Pre-check -> returns moderate alert + check_hash
    r_chk = await client.post(
        "/api/v1/pos/ddi-check",
        headers=headers,
        json={"branch_id": str(branch.id), "basket_items": basket},
    )
    assert r_chk.status_code == 200
    chk_data = r_chk.json()["data"]
    assert len(chk_data["alerts"]) == 1
    assert chk_data["alerts"][0]["severity"] == "moderate"

    # 3. Fast ack -> issues single-use token
    r_ack = await client.post(
        "/api/v1/pos/ddi-ack",
        headers=headers,
        json={
            "branch_id": str(branch.id),
            "fingerprint_kind": "full_check",
            "fingerprint": chk_data["check_hash"],
            "kind": "alerts_ack",
            "highest_severity": "moderate",
            "decisions": [
                {
                    "interaction_id": chk_data["alerts"][0]["interaction_id"],
                    "severity": "moderate",
                }
            ],
            "dataset_version": chk_data["dataset_version"],
        },
    )
    assert r_ack.status_code == 200
    token = r_ack.json()["data"]["token"]

    # 4. Mutated basket -> E-DDI-002 (and token NOT consumed on rollback)
    mutated_basket = [
        {"medication_id": str(med1.id), "packaging_id": str(pkg1.id), "quantity": "2"},
        {"medication_id": str(med2.id), "packaging_id": str(pkg2.id), "quantity": "1"},
    ]
    r_mut = await client.post(
        "/api/v1/pos/sale",
        headers=headers,
        json={
            "branch_id": str(branch.id),
            "lines": mutated_basket,
            "payment_method": "cash",
            "tendered": "200",
            "ddi_ack_token": token,
        },
    )
    assert r_mut.status_code == 409
    assert r_mut.json()["error"]["code"] == "E-DDI-002"

    # 5. Original basket with same token -> 200 OK & token consumed
    r_sale = await client.post(
        "/api/v1/pos/sale",
        headers=headers,
        json={
            "branch_id": str(branch.id),
            "lines": basket,
            "payment_method": "cash",
            "tendered": "100",
            "ddi_ack_token": token,
        },
    )
    assert r_sale.status_code == 200, r_sale.text

    # 6. Reusing consumed token -> E-DDI-006
    r_reuse = await client.post(
        "/api/v1/pos/sale",
        headers=headers,
        json={
            "branch_id": str(branch.id),
            "lines": basket,
            "payment_method": "cash",
            "tendered": "100",
            "ddi_ack_token": token,
        },
    )
    assert r_reuse.status_code == 409
    assert r_reuse.json()["error"]["code"] == "E-DDI-006"


@pytest.mark.asyncio
async def test_ddi_high_severity_requires_reauth_and_writes_audit(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "ddi_dataset_dir", DATASET_DIR)
    monkeypatch.setattr(get_settings(), "ddi_test_mode", False)

    user, password = await _seed_user(db_session, "pharmacist")
    csrf = await _login(client, user.username, password)
    headers = {"X-CSRF-Token": csrf}

    # High pair: Bisoprolol (ing_rxcui_19484) + Albuterol (ing_rxcui_435)
    med1, pkg1 = await _seed_med_with_ingredient(
        db_session,
        branch_id=branch.id,
        name="Concor",
        ingredient_id="ing_rxcui_19484",
        ingredient_name="bisoprolol",
    )
    med2, pkg2 = await _seed_med_with_ingredient(
        db_session,
        branch_id=branch.id,
        name="Ventolin",
        ingredient_id="ing_rxcui_435",
        ingredient_name="albuterol",
    )
    basket = [
        {"medication_id": str(med1.id), "packaging_id": str(pkg1.id), "quantity": "1"},
        {"medication_id": str(med2.id), "packaging_id": str(pkg2.id), "quantity": "1"},
    ]

    r_chk = await client.post(
        "/api/v1/pos/ddi-check",
        headers=headers,
        json={"branch_id": str(branch.id), "basket_items": basket},
    )
    assert r_chk.status_code == 200
    chk_data = r_chk.json()["data"]
    assert chk_data["alerts"][0]["severity"] == "high"

    # Fast ack rejected for high severity -> 403 E-DDI-003
    r_fast = await client.post(
        "/api/v1/pos/ddi-ack",
        headers=headers,
        json={
            "branch_id": str(branch.id),
            "fingerprint_kind": "full_check",
            "fingerprint": chk_data["check_hash"],
            "kind": "alerts_ack",
            "highest_severity": "high",
            "decisions": [],
        },
    )
    assert r_fast.status_code == 403
    assert r_fast.json()["error"]["code"] == "E-DDI-003"

    # Wrong password on re-verify -> 401 E-DDI-005
    decision = {
        "interaction_id": chk_data["alerts"][0]["interaction_id"],
        "reason_code": "benefit_outweighs_risk",
    }
    r_bad = await client.post(
        "/api/v1/auth/re-verify",
        headers=headers,
        json={
            "branch_id": str(branch.id),
            "password": "wrong-password",
            "fingerprint_kind": "full_check",
            "fingerprint": chk_data["check_hash"],
            "decisions": [decision],
        },
    )
    assert r_bad.status_code == 401
    assert r_bad.json()["error"]["code"] == "E-DDI-005"

    # Valid re-verify -> token issued -> sale completes
    r_ok = await client.post(
        "/api/v1/auth/re-verify",
        headers=headers,
        json={
            "branch_id": str(branch.id),
            "password": password,
            "fingerprint_kind": "full_check",
            "fingerprint": chk_data["check_hash"],
            "decisions": [decision],
            "dataset_version": chk_data["dataset_version"],
        },
    )
    assert r_ok.status_code == 200
    token = r_ok.json()["data"]["token"]

    r_sale = await client.post(
        "/api/v1/pos/sale",
        headers=headers,
        json={
            "branch_id": str(branch.id),
            "lines": basket,
            "payment_method": "cash",
            "tendered": "100",
            "ddi_ack_token": token,
        },
    )
    assert r_sale.status_code == 200, r_sale.text

    audit_events = {
        row.event_type
        for row in (
            await db_session.execute(select(DdiAuditLog).where(DdiAuditLog.branch_id == branch.id))
        )
        .scalars()
        .all()
    }
    assert {
        "DDI_ALERTS_SHOWN",
        "DDI_REAUTH_FAILED",
        "DDI_DECISION_RECORDED",
        "DDI_ACK_ISSUED",
    } <= audit_events

    token_row = (
        await db_session.execute(
            select(DdiAckToken).where(DdiAckToken.fingerprint == chk_data["check_hash"])
        )
    ).scalar_one()
    assert token_row.consumed_at is not None
    assert str(token_row.consumed_invoice_id) == r_sale.json()["data"]["invoice_id"]


@pytest.mark.asyncio
async def test_import_backfill_and_manual_ingredient_linking_resolve_ddi(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pharmaos_api.services import catalog_io_service, ddi_service

    monkeypatch.setattr(get_settings(), "ddi_dataset_dir", DATASET_DIR)
    monkeypatch.setattr(get_settings(), "ddi_test_mode", False)

    admin, password = await _seed_user(db_session, "super_admin")
    csrf = await _login(client, admin.username, password)
    headers = {"X-CSRF-Token": csrf}

    # 1. Import bisoprolol + salbutamol via catalog import — must auto-link DDI ingredients.
    # The two Arabic names carry a run-unique suffix: this test used to create rows with fixed
    # names and then count every medication holding those names, so it passed on a fresh database
    # and failed on the second run against the same one. Same assertion, scoped to this run.
    suffix = uuid.uuid4().hex[:6]
    ar_bisoprolol = f"بيسو تيست {suffix}"
    ar_salbutamol = f"سالبو تيست {suffix}"
    import_report = await catalog_io_service.import_catalog(
        db_session,
        actor=admin,
        branch_id=branch.id,
        dry_run=False,
        rows=[
            {
                "trade_name_en": f"BisoproTest {uuid.uuid4().hex[:6]}",
                "trade_name_ar": ar_bisoprolol,
                "scientific_name": "Bisoprolol Fumarate",
                "price_egp": "50.00",
            },
            {
                "trade_name_en": f"SalbuTest {uuid.uuid4().hex[:6]}",
                "trade_name_ar": ar_salbutamol,
                "scientific_name": "Salbutamol",
                "price_egp": "40.00",
            },
        ],
    )
    assert import_report["aborted"] is False
    assert import_report["created"] == 2

    meds = (
        (
            await db_session.execute(
                select(Medication).where(
                    Medication.trade_name_ar.in_([ar_bisoprolol, ar_salbutamol]),
                    Medication.is_deleted.is_(False),
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(meds) == 2

    r_chk = await client.post(
        "/api/v1/pos/ddi-check",
        headers=headers,
        json={
            "branch_id": str(branch.id),
            "medication_ids": [str(m.id) for m in meds],
        },
    )
    assert r_chk.status_code == 200, r_chk.text
    chk_data = r_chk.json()["data"]
    assert chk_data["check_completed"] is True
    assert chk_data["status"] == "interaction_warning"
    assert chk_data["unidentified"] == []
    assert len(chk_data["alerts"]) == 1
    assert chk_data["alerts"][0]["ingredient_a_name"] == "bisoprolol"
    assert chk_data["alerts"][0]["ingredient_b_name"] == "albuterol"

    # 2. Unmapped medication shows readable name in unidentified, then manual linking fixes it.
    unmapped = Medication(
        trade_name=f"MysteryMed {uuid.uuid4().hex[:6]}",
        trade_name_ar="دواء غير مربوط",
        is_active=True,
    )
    db_session.add(unmapped)
    await db_session.commit()

    r_unmapped = await client.post(
        "/api/v1/pos/ddi-check",
        headers=headers,
        json={"branch_id": str(branch.id), "medication_ids": [str(unmapped.id)]},
    )
    assert r_unmapped.status_code == 200
    unmapped_data = r_unmapped.json()["data"]
    assert unmapped_data["status"] == "check_failed_or_incomplete"
    assert unmapped_data["unidentified"][0]["name"] == "دواء غير مربوط"

    r_search = await client.get("/api/v1/catalog/ddi-ingredients?search=bisoprolol")
    assert r_search.status_code == 200
    assert any(item["ingredient_id"] == "ing_rxcui_19484" for item in r_search.json()["data"])

    r_put = await client.put(
        f"/api/v1/medications/{unmapped.id}/ingredients",
        headers=headers,
        json={"ingredient_ids": ["ing_rxcui_19484"]},
    )
    assert r_put.status_code == 200, r_put.text
    assert r_put.json()["data"][0]["ingredient_id"] == "ing_rxcui_19484"

    r_detail = await client.get(f"/api/v1/medications/{unmapped.id}")
    assert r_detail.status_code == 200
    assert r_detail.json()["data"]["ingredients"][0]["ingredient_id"] == "ing_rxcui_19484"

    # 3. Boot backfill heals pre-existing unmapped medications with scientific_name.
    legacy_med = Medication(
        trade_name=f"LegacyAlbuterol {uuid.uuid4().hex[:6]}",
        scientific_name="Salbutamol",
        is_active=True,
    )
    db_session.add(legacy_med)
    await db_session.commit()

    summary = await ddi_service.backfill_ddi_catalog_and_mappings(db_session)
    assert summary["mappings_created"] >= 1

    r_after = await client.post(
        "/api/v1/pos/ddi-check",
        headers=headers,
        json={
            "branch_id": str(branch.id),
            "medication_ids": [str(unmapped.id), str(legacy_med.id)],
        },
    )
    assert r_after.status_code == 200
    after_data = r_after.json()["data"]
    assert after_data["check_completed"] is True
    assert after_data["status"] == "interaction_warning"
    assert len(after_data["alerts"]) == 1
