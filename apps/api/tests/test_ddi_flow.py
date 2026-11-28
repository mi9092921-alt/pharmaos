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

FUTURE = (dt.date.today() + dt.timedelta(days=365)).isoformat()
DATASET_DIR = str(
    Path(__file__).resolve().parents[3]
    / "outputs"
    / "ddi-free-source-20261113"
    / "normalized-v0.3.0"
)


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
            await db_session.execute(
                select(DdiAuditLog).where(DdiAuditLog.branch_id == branch.id)
            )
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
