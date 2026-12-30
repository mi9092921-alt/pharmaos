"""WAVE 1 (R-02): substitutes must agree on strength and dosage form, not only on
the active ingredient. Known-different -> excluded; unknown -> flagged
needs_review; both known and equal -> same_strength_and_form. Also covers the
catalog API carrying the two new identity attributes.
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
from pharmaos_api.services.shortage_service import (
    SUBSTITUTE_MATCH_REVIEW,
    SUBSTITUTE_MATCH_SAME,
    classify_substitute,
)
from pharmaos_api.timeutil import pharmacy_today

SH = "/api/v1/shortages"


# ------------------------------ pure classification ------------------------------


def test_same_strength_and_form_is_a_candidate_match():
    assert classify_substitute("500 mg", "Tablet", "500mg", "tablet") == (
        SUBSTITUTE_MATCH_SAME,
        "shortages.substitute_reason_match",
    )


@pytest.mark.parametrize(
    ("src", "alt"),
    [
        (("500 mg", "tablet"), ("1000 mg", "tablet")),
        (("500 mg", "tablet"), ("500 mg", "syrup")),
        (("10 mg/5 ml", "syrup"), ("20 mg/5 ml", "syrup")),
    ],
)
def test_known_different_strength_or_form_is_excluded(src, alt):
    assert classify_substitute(*src, *alt) is None


@pytest.mark.parametrize(
    ("src", "alt", "reason"),
    [
        ((None, "tablet"), ("500 mg", "tablet"), "shortages.substitute_reason_strength_unknown"),
        (("500 mg", "tablet"), (None, None), "shortages.substitute_reason_strength_unknown"),
        (("500 mg", None), ("500 mg", "tablet"), "shortages.substitute_reason_form_unknown"),
        (("500 mg", "tablet"), ("500 mg", "  "), "shortages.substitute_reason_form_unknown"),
    ],
)
def test_unknown_attribute_is_flagged_never_treated_as_equal(src, alt, reason):
    assert classify_substitute(*src, *alt) == (SUBSTITUTE_MATCH_REVIEW, reason)


def test_unknown_does_not_hide_a_known_mismatch_on_the_other_attribute():
    # strength unknown, but form is known and different -> still excluded
    assert classify_substitute(None, "tablet", "500 mg", "syrup") is None


# ------------------------------ API + DB ------------------------------


async def _seed_admin(db_session: AsyncSession) -> str:
    role = (await db_session.execute(select(Role).where(Role.code == "super_admin"))).scalar_one()
    username = f"sa_{uuid.uuid4().hex[:8]}"
    db_session.add(
        User(
            username=username,
            full_name="م",
            password_hash=hash_password("T3st@user!"),
            role_id=role.id,
        )
    )
    await db_session.commit()
    return username


@pytest.fixture
async def admin(client: httpx.AsyncClient, db_session: AsyncSession):
    username = await _seed_admin(db_session)
    r = await client.post(
        "/api/v1/auth/login", json={"username": username, "password": "T3st@user!"}
    )
    assert r.status_code == 200, r.text
    return client, r.json()["data"]["csrf_token"]


@pytest.fixture
async def branch(db_session: AsyncSession) -> Branch:
    b = Branch(name=f"فرع {uuid.uuid4().hex[:6]}", country_code="EG", currency_code="EGP")
    db_session.add(b)
    await db_session.commit()
    return b


async def _med(db_session, sci, strength, form, tag) -> Medication:
    med = Medication(
        trade_name=f"{tag} {uuid.uuid4().hex[:6]}",
        trade_name_ar=f"دواء {tag}",
        scientific_name=sci,
        strength=strength,
        dosage_form=form,
    )
    db_session.add(med)
    await db_session.commit()
    return med


async def _stock(db_session, branch, med):
    from pharmaos_api.services import inventory_service

    actor = (
        await db_session.execute(select(User).where(User.username.like("sa_%")).limit(1))
    ).scalar_one()
    await inventory_service.receive_batch(
        db_session,
        actor=actor,
        branch_id=branch.id,
        medication_id=med.id,
        batch_number=f"B-{uuid.uuid4().hex[:6]}",
        expiry_date=pharmacy_today() + dt.timedelta(days=300),
        quantity=Decimal("20"),
        purchase_price=Decimal("2.00"),
    )
    await db_session.commit()


async def test_substitutes_endpoint_filters_by_strength_and_form(
    admin, branch, db_session: AsyncSession
):
    client, csrf = admin
    sci = f"ISO-{uuid.uuid4().hex[:8]}"
    src = await _med(db_session, sci, "500 mg", "tablet", "Src")
    same = await _med(db_session, sci, "500mg", "Tablet", "Same")
    other_strength = await _med(db_session, sci, "1000 mg", "tablet", "Strong")
    other_form = await _med(db_session, sci, "500 mg", "syrup", "Syrup")
    unknown_strength = await _med(db_session, sci, None, "tablet", "NoStrength")
    for m in (same, other_strength, other_form, unknown_strength):
        await _stock(db_session, branch, m)

    r = await client.post(
        SH,
        headers={"X-CSRF-Token": csrf},
        json={
            "branch_id": str(branch.id),
            "kind": "pharmacy",
            "source": "manual",
            "medication_id": str(src.id),
        },
    )
    item_id = r.json()["data"]["id"]
    resp = await client.get(f"{SH}/{item_id}/substitutes", params={"branch_id": str(branch.id)})
    assert resp.status_code == 200, resp.text
    by_id = {x["medication_id"]: x for x in resp.json()["data"]["items"]}

    assert str(other_strength.id) not in by_id  # 1000 mg is not a 500 mg substitute
    assert str(other_form.id) not in by_id  # syrup is not a tablet substitute
    assert by_id[str(same.id)]["match"] == SUBSTITUTE_MATCH_SAME
    assert by_id[str(unknown_strength.id)]["match"] == SUBSTITUTE_MATCH_REVIEW
    assert by_id[str(unknown_strength.id)]["reason_key"] == (
        "shortages.substitute_reason_strength_unknown"
    )
    assert by_id[str(same.id)]["strength"] == "500mg"


async def test_catalog_api_round_trips_strength_and_dosage_form(admin):
    client, csrf = admin
    created = await client.post(
        "/api/v1/medications",
        headers={"X-CSRF-Token": csrf},
        json={
            "trade_name": f"StrengthTest {uuid.uuid4().hex[:6]}",
            "scientific_name": "x",
            "strength": "250 mg",
            "dosage_form": "capsule",
        },
    )
    assert created.status_code == 200, created.text
    data = created.json()["data"]
    assert (data["strength"], data["dosage_form"]) == ("250 mg", "capsule")

    patched = await client.patch(
        f"/api/v1/medications/{data['id']}",
        headers={"X-CSRF-Token": csrf},
        json={"strength": "500 mg"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["data"]["strength"] == "500 mg"
    assert patched.json()["data"]["dosage_form"] == "capsule"
