"""WAVE 3 slice 1 — search that survives how a pharmacist actually types.

Each rule from the slice has its own case here, and each case is a query the old
search got wrong (no hit, or the wrong hit) rather than a restatement of the SQL.
The parity test pushes a sample table through the Python fold and the SQL twin and
fails on any drift between them, the same way test_review3_hardening.py guards the
duplicate-name key.
"""

import uuid

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.models import Role, User
from pharmaos_api.security.passwords import hash_password
from pharmaos_api.services.arabic_search import (
    digit_runs_match,
    fold,
    query_forms,
    squash,
)

# ------------------------------ the fold itself ------------------------------


def test_fold_hamza_forms_taa_marbuta_and_alef_maqsura() -> None:
    # 1) hamza forms and seats
    assert fold("أموكسيسيلين") == "اموكسيسيلين"
    assert fold("إيبوبروفين") == "ايبوبروفين"
    assert fold("آلام") == "الام"
    assert fold("مؤشر") == "موشر"
    assert fold("رئيس") == "رييس"
    assert fold("دواء") == "دوا"  # bare hamza dropped
    # 2) taa marbuta vs haa
    assert fold("كبسولة") == "كبسوله"
    # 3) alef maqsura vs yaa
    assert fold("موسى") == "موسي"
    # 4) diacritics, tatweel and invisible characters carry no meaning
    assert fold("اَموكسيسيلين") == "اموكسيسيلين"
    assert fold("اموكسيـسيلين") == "اموكسيسيلين"
    assert fold("اموكسي" + chr(0x200B) + "سيلين") == "اموكسيسيلين"
    # 5) Arabic-Indic and Persian digits become ASCII
    assert fold("٥٠٠ مجم") == "500 مجم"
    assert fold("۵۰۰ مجم") == "500 مجم"
    # 6) Latin and numbers keep their meaning: only the case changes
    assert fold("AUGMENTIN 625") == "augmentin 625"
    assert fold("Augmentin 1g") == "augmentin 1g"


def test_squash_makes_spaces_optional_without_merging_numbers() -> None:
    assert squash("أموكسيسيلين 500 مجم") == squash("اموكسيسيلين500مجم") == "اموكسيسيلين500مجم"
    assert squash("Augmentin 625") == "augmentin625"
    # A digit run must match a whole run: 500 is not a 1500.
    assert digit_runs_match("500", "فولتارين 500 مجم") is True
    assert digit_runs_match("500", "فولتارين 1500 مجم") is False
    assert digit_runs_match("500 مجم", "فولتارين 1500 مجم") is False
    assert digit_runs_match("1500", "فولتارين 1500 مجم") is True
    # No digits in the query: nothing to guard.
    assert digit_runs_match("بانادول", "بانادول 1500") is True
    # Dropping the space between two number groups merges them in the query.
    # The pack is the same pack, so the guard must read the name both ways:
    # "Augmentin 625 410c04" is one run when the space is gone, two in the name.
    assert digit_runs_match("augmentin625 410c04", "أوجمنتين Augmentin 625 410c04") is True
    assert digit_runs_match("augmentin 625 410c04", "Augmentin 625 410c04") is True
    # And the merge must not open the door to a longer number.
    assert digit_runs_match("augmentin625 410c04", "Augmentin 6250 410c04") is False


def test_query_forms_returns_both_layers() -> None:
    assert query_forms("أموكسيسيلين 500") == ("اموكسيسيلين 500", "اموكسيسيلين500")
    assert query_forms("   ") == ("", "")


async def test_sql_fold_and_python_fold_agree(db_session: AsyncSession) -> None:
    """The SQL twin must agree character for character, or the index and the query
    are normalizing differently and every match is luck."""
    samples = [
        "أموكسيسيلين 500 مجم",
        "إيبوبروفين",
        "كبسولة",
        "موسى",
        "دواء",
        "٥٠٠ مجم",
        "  اَموكسيسيلين   500  ",
        "AUGMENTIN 625",
        "اموكسي" + chr(0x200B) + "سيلين",
        "كافيـين",
        "",
    ]
    # One round trip per sample keeps the assertion readable and the failure exact.
    for value in samples:
        row = (
            await db_session.execute(
                text("SELECT arabic_search_fold(:v), arabic_search_squash(:v)"),
                {"v": value},
            )
        ).one()
        assert row[0] == fold(value), f"fold drift on {value!r}"
        assert row[1] == squash(value), f"squash drift on {value!r}"


# ------------------------------ API fixtures ------------------------------


async def _seed_admin(db_session: AsyncSession) -> str:
    role = (await db_session.execute(select(Role).where(Role.code == "super_admin"))).scalar_one()
    username = f"w3_{uuid.uuid4().hex[:8]}"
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


#: A tag made of Arabic letters only, so it cannot carry a query by itself: the
#: Latin half of a name is a token the old FTS could match on, which would hide a
#: rule that does not work.
_AR = "ابتثجحخدذرزسشصضط"  # 16 letters, one per hex digit


def _ar_tag() -> str:
    return "".join(_AR[int(ch, 16)] for ch in uuid.uuid4().hex[:6])


async def _create(client, csrf: str, *, trade_name: str, trade_name_ar: str) -> str:
    response = await client.post(
        "/api/v1/medications",
        headers={"X-CSRF-Token": csrf},
        json={"trade_name": trade_name, "trade_name_ar": trade_name_ar},
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]["id"]


async def _search(client, query: str) -> list[str]:
    response = await client.get("/api/v1/medications", params={"search": query, "limit": 10})
    assert response.status_code == 200, response.text
    return [row["trade_name"] for row in response.json()["data"]]


# ------------------------------ one case per rule ------------------------------
#
# Assertions are membership, not counts: the QA database is shared between runs
# and keeps the products earlier runs created, exactly like the rest of the suite.


async def test_rule_hamza_forms_find_the_pack(admin) -> None:
    client, csrf = admin
    tag = _ar_tag()
    name = f"H{uuid.uuid4().hex[:8]}"
    await _create(client, csrf, trade_name=name, trade_name_ar=f"أموكسيسيلين {tag} 500 مجم")
    assert name in await _search(client, f"اموكسيسيلين {tag} 500")


async def test_rule_taa_marbuta_and_alef_maqsura(admin) -> None:
    client, csrf = admin
    tag = _ar_tag()
    capsule = f"C{uuid.uuid4().hex[:8]}"
    maxy = f"M{uuid.uuid4().hex[:8]}"
    await _create(client, csrf, trade_name=capsule, trade_name_ar=f"كبسولة {tag}")
    await _create(client, csrf, trade_name=maxy, trade_name_ar=f"ماكسى {tag}")
    assert capsule in await _search(client, f"كبسوله {tag}")
    assert maxy in await _search(client, f"ماكسي {tag}")


async def test_rule_optional_spaces(admin) -> None:
    """The counter types "بانادول{tag}500" when the pack prints "بانادول {tag} 500"."""
    client, csrf = admin
    tag = _ar_tag()
    name = f"P{uuid.uuid4().hex[:8]}"
    await _create(client, csrf, trade_name=name, trade_name_ar=f"بانادول {tag} 500 مجم")
    assert name in await _search(client, f"بانادول{tag}500")
    assert name in await _search(client, f"بانادول{tag}   500")


async def test_rule_arabic_indic_digits(admin) -> None:
    client, csrf = admin
    tag = _ar_tag()
    name = f"A{uuid.uuid4().hex[:8]}"
    await _create(client, csrf, trade_name=name, trade_name_ar=f"أوجمنتين {tag} 1000 مجم")
    assert name in await _search(client, f"اوجمنتين {tag} ١٠٠٠")


async def test_rule_common_misspelling(admin) -> None:
    client, csrf = admin
    tag = _ar_tag()
    name = f"K{uuid.uuid4().hex[:8]}"
    await _create(client, csrf, trade_name=name, trade_name_ar=f"كونجيستال {tag}")
    assert name in await _search(client, f"كونجستال {tag}")


async def test_rule_short_prefix_ranks_the_name_first(admin) -> None:
    client, csrf = admin
    tag = _ar_tag()
    name = f"Z{uuid.uuid4().hex[:8]}"
    await _create(client, csrf, trade_name=name, trade_name_ar=f"زيرتك {tag}")
    assert name in await _search(client, f"زيرت {tag}")


async def test_rule_latin_trade_name_and_numbers_are_not_broken(admin) -> None:
    client, csrf = admin
    latin = f"Augmentin 625 {uuid.uuid4().hex[:6]}"
    await _create(client, csrf, trade_name=latin, trade_name_ar=f"أوجمنتين {_ar_tag()}")
    assert latin in await _search(client, latin.lower())
    # Same name with the space removed must still find it, digits intact.
    assert latin in await _search(client, latin.replace(" 625 ", "625").lower())


async def test_rule_a_number_never_matches_a_longer_number(admin) -> None:
    """500 must not surface a 1500: that is a strength error, not a typo."""
    client, csrf = admin
    tag = _ar_tag()
    weak = f"V{uuid.uuid4().hex[:8]}"
    strong = f"W{uuid.uuid4().hex[:8]}"
    await _create(client, csrf, trade_name=strong, trade_name_ar=f"فولتارين {tag} 1500 مجم")
    await _create(client, csrf, trade_name=weak, trade_name_ar=f"فولتارين {tag} 500 مجم")
    results = await _search(client, f"فولتارين {tag} 500")
    assert weak in results
    assert strong not in results
