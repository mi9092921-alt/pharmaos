"""WAVE 3 slice 1 — alternatives at the point of sale.

The safety property under test is the warning, not the ranking: a candidate whose
strength differs from the pack in hand must say so in words, and a candidate whose
strength nobody recorded must say that instead of passing as equal.
"""

import uuid

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.models import Medication, Role, User
from pharmaos_api.security.passwords import hash_password
from pharmaos_api.services.catalog_alternatives import (
    FORM_DIFFERS,
    SAME_STRENGTH_AND_FORM,
    STRENGTH_DIFFERS,
    STRENGTH_UNKNOWN,
    classify,
    strength_distance,
)
from pharmaos_api.services.strength_text import compare_strengths, parse_strength

# ------------------------------ strength parsing ------------------------------


def test_same_strength_in_different_spellings_compares_equal() -> None:
    assert compare_strengths(parse_strength("500 mg"), parse_strength("0.5 g")) == "same"
    assert compare_strengths(parse_strength("500 mg"), parse_strength("500mg")) == "same"
    assert compare_strengths(parse_strength("٥٠٠ مجم"), parse_strength("500 mg")) == "same"
    assert compare_strengths(parse_strength("10 mg/5 ml"), parse_strength("2 mg/ml")) == "same"
    assert compare_strengths(parse_strength("1 g"), parse_strength("1000 mg")) == "same"


def test_different_strengths_are_never_equal() -> None:
    assert compare_strengths(parse_strength("500 mg"), parse_strength("500 mcg")) == "differs"
    assert compare_strengths(parse_strength("500 mg"), parse_strength("1000 mg")) == "differs"
    assert compare_strengths(parse_strength("500 mg"), parse_strength("500 mg/5 ml")) == "differs"
    assert (
        compare_strengths(parse_strength("500 mg + 125 mg"), parse_strength("500 mg")) == "differs"
    )


def test_unreadable_strength_is_unknown_never_equal() -> None:
    assert parse_strength(None) is None
    assert parse_strength("") is None
    assert parse_strength("مرهم") is None
    assert compare_strengths(parse_strength("500 mg"), None) == "unknown"
    assert compare_strengths(None, parse_strength("500 mg")) == "unknown"


def test_classify_warns_on_every_difference() -> None:
    same = classify(
        source_strength="500 mg",
        source_form="tablet",
        candidate_strength="0.5 g",
        candidate_form="Tablet",
    )
    assert same == (SAME_STRENGTH_AND_FORM, False, None)

    weaker = classify(
        source_strength="500 mg",
        source_form="tablet",
        candidate_strength="250 mg",
        candidate_form="tablet",
    )
    assert weaker[0] == STRENGTH_DIFFERS
    assert weaker[1] is True
    assert "250 mg" in (weaker[2] or "") and "500 mg" in (weaker[2] or "")

    unknown = classify(
        source_strength="500 mg",
        source_form="tablet",
        candidate_strength=None,
        candidate_form="tablet",
    )
    assert unknown[0] == STRENGTH_UNKNOWN
    assert unknown[1] is True

    other_form = classify(
        source_strength="500 mg",
        source_form="tablet",
        candidate_strength="500 mg",
        candidate_form="syrup",
    )
    assert other_form[0] == FORM_DIFFERS
    assert other_form[1] is True


def test_strength_distance_orders_the_closest_difference_first() -> None:
    source = parse_strength("500 mg")
    assert strength_distance(source, parse_strength("500 mg")) == 0.0
    near = strength_distance(source, parse_strength("250 mg"))
    far = strength_distance(source, parse_strength("1000 mg"))
    assert near < far
    assert strength_distance(source, None) > far


# ------------------------------ endpoint ------------------------------


async def _seed_admin(db_session: AsyncSession) -> str:
    role = (await db_session.execute(select(Role).where(Role.code == "super_admin"))).scalar_one()
    username = f"w3alt_{uuid.uuid4().hex[:8]}"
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
    response = await client.post(
        "/api/v1/auth/login", json={"username": username, "password": "T3st@user!"}
    )
    assert response.status_code == 200, response.text
    return client, response.json()["data"]["csrf_token"]


async def _med(db_session: AsyncSession, *, sci: str, strength, form, tag: str) -> Medication:
    med = Medication(
        trade_name=f"{tag}-{uuid.uuid4().hex[:6]}",
        trade_name_ar=f"{tag} {uuid.uuid4().hex[:4]}",
        scientific_name=sci,
        strength=strength,
        dosage_form=form,
    )
    db_session.add(med)
    await db_session.commit()
    return med


async def test_alternatives_rank_by_strength_and_warn_on_difference(
    admin, db_session: AsyncSession
) -> None:
    client, _csrf = admin
    sci = f"W3-{uuid.uuid4().hex[:8]}"
    source = await _med(db_session, sci=sci, strength="500 mg", form="tablet", tag="Source")
    same = await _med(db_session, sci=sci, strength="0.5 g", form="tablet", tag="Same")
    weaker = await _med(db_session, sci=sci, strength="250 mg", form="tablet", tag="Weaker")
    unknown = await _med(db_session, sci=sci, strength=None, form="tablet", tag="Unknown")
    syrup = await _med(db_session, sci=sci, strength="500 mg", form="syrup", tag="Syrup")

    response = await client.get(
        f"/api/v1/catalog/medications/{source.id}/alternatives",
        params={"branch_id": str(uuid.uuid4()), "limit": 10},
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    items = {item["medication_id"]: item for item in data["items"]}

    # The closest pack is first: same strength written two ways is not a difference.
    assert data["items"][0]["medication_id"] == str(same.id)
    assert items[str(same.id)]["match"] == SAME_STRENGTH_AND_FORM
    assert items[str(same.id)]["requires_warning"] is False
    assert items[str(same.id)]["warning"] is None

    # A different strength is offered, ranked below, and says both numbers out loud.
    assert items[str(weaker.id)]["match"] == STRENGTH_DIFFERS
    assert items[str(weaker.id)]["requires_warning"] is True
    assert "250 mg" in items[str(weaker.id)]["warning"]
    assert "500 mg" in items[str(weaker.id)]["warning"]

    # Unknown strength is its own warning, never a silent match.
    assert items[str(unknown.id)]["match"] == STRENGTH_UNKNOWN
    assert items[str(unknown.id)]["requires_warning"] is True

    # A different form is a warning of its own kind.
    assert items[str(syrup.id)]["match"] == FORM_DIFFERS
    assert items[str(syrup.id)]["requires_warning"] is True

    order = [item["medication_id"] for item in data["items"]]
    assert order.index(str(same.id)) < order.index(str(weaker.id))
    assert order.index(str(unknown.id)) < order.index(str(weaker.id))
    assert data["counts"][SAME_STRENGTH_AND_FORM] == 1
    assert data["counts"][STRENGTH_DIFFERS] == 1


async def test_alternatives_ignore_other_ingredients(admin, db_session: AsyncSession) -> None:
    client, _csrf = admin
    sci = f"W3-{uuid.uuid4().hex[:8]}"
    source = await _med(db_session, sci=sci, strength="500 mg", form="tablet", tag="Source")
    await _med(
        db_session,
        sci=f"OTHER-{uuid.uuid4().hex[:8]}",
        strength="500 mg",
        form="tablet",
        tag="Other",
    )
    response = await client.get(
        f"/api/v1/catalog/medications/{source.id}/alternatives",
        params={"branch_id": str(uuid.uuid4())},
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["items"] == []


async def test_alternatives_for_an_unknown_id_is_empty_not_an_error(admin) -> None:
    client, _csrf = admin
    response = await client.get(
        f"/api/v1/catalog/medications/{uuid.uuid4()}/alternatives",
        params={"branch_id": str(uuid.uuid4())},
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["items"] == []
