"""WAVE 3 / slice 1 — product identity, price history, and the catalog pipeline.

Every row in this file is SAMPLE DATA: the product names carry a "SAMPLE" prefix
and a per-test nonce, and each row carries `__sample_data__`. Nothing here can be
mistaken for a real drug, a real barcode or a real price, and none of the
pharmacy's workbook rows are used.

The tests follow the pipeline one stage at a time, because each stage owns a
different promise:

  source    the rows are what arrived, and cannot be rewritten afterwards
  normalize placeholders become absence, never values
  dedupe    spelling variants are surfaced, pack sizes stay separate
  validate  what cannot be true never reaches a reviewer as a value
  review    nothing becomes "verified" without a source
  release   the price moves by appending, never by overwriting
  rollback  the state comes back, and the undo is audited
"""

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import User
from pharmaos_api.services import catalog_completeness_service as completeness
from pharmaos_api.services import catalog_pipeline as pipeline
from pharmaos_api.services import catalog_price_service as price_service
from pharmaos_api.services.catalog_pipeline import support as pipeline_support
from pharmaos_api.services.catalog_pipeline.review import ReviewDecision
from pharmaos_api.services.catalog_pipeline.types import FACT_DUPLICATE, FACT_READY

SAMPLE_BANNER = "SAMPLE DATA - test fixture, not a real product"

#: A GTIN-14 with a correct GS1 check digit (checked against catalog_gtin_valid).
VALID_GTIN = "06224000000011"


def valid_gtin(nonce: str | None = None) -> str:
    """A GTIN-14 with a correct check digit, unique to this test's nonce."""
    digits = "".join(ch for ch in (nonce or uuid.uuid4().hex).upper() if ch.isdigit())
    body = "0622" + digits.ljust(9, "0")[:9]
    total = sum(int(digit) * (3 if index % 2 == 0 else 1) for index, digit in enumerate(body))
    return body + str((10 - total % 10) % 10)


#: The workbook's placeholder barcode: 8 digits, wrong check digit, not an id.
PLACEHOLDER_GTIN = "12345678"
#: A 13-digit barcode whose check digit is wrong.
BAD_CHECKSUM_GTIN = "06224000000018"


def sample_row(nonce: str | None = None, **overrides: object) -> dict[str, object]:
    """One SAMPLE row.

    `nonce` keeps one test's product distinct from every other test's: the QA
    database is shared and a real import re-runs against live data, so a fixture
    that assumes an empty catalog would be testing the wrong thing.
    """
    nonce = nonce or uuid.uuid4().hex[:6].upper()
    row: dict[str, object] = {
        "__sample_data__": SAMPLE_BANNER,
        "__sample_id__": uuid.uuid4().hex,
        "internal_code": f"SAMPLE-{nonce}",
        "trade_name_en": f"SAMPLEPARA{nonce} 500 MG 20 TAB",
        "trade_name_ar": f"سامبل بارا {nonce} ٥٠٠ مجم",
        "scientific_name": "Sampleparacetamol",
        "manufacturer": "Sample Manufacturing Co",
        "drug_class": "Analgesic (sample)",
        "route": "oral",
        "gtin": "",
        "price_egp": "12.50",
        "branch": "SAMPLE BRANCH",
        "batch_number": "SAMPLE-BATCH-1",
        "expiry_date": "2030-01-01",
        "quantity": "999",
        "purchase_price": "9.00",
        "reorder_point": "5",
        "min_stock_level": "5",
        "max_stock_level": "50",
        "shelf_location": "SAMPLE-SHELF",
    }
    row.update(overrides)
    return row


async def _actor(db_session: AsyncSession, seeded_user: dict[str, str]) -> User:
    user_id = (
        await db_session.execute(
            text("SELECT id FROM users WHERE username = :u").bindparams(u=seeded_user["username"])
        )
    ).scalar_one()
    return await db_session.get(User, user_id)


async def _decide_everything(db_session: AsyncSession, actor: User, batch) -> None:  # type: ignore[no-untyped-def]
    """Accept every ready fact: as verified only where a source URL exists."""
    ready = (
        await db_session.execute(
            text(
                "SELECT id, provenance FROM catalog_batch_facts"
                " WHERE batch_id = :b AND status = :s ORDER BY created_at"
            ).bindparams(b=batch.id, s=FACT_READY)
        )
    ).all()
    await pipeline.stage_review(
        db_session,
        actor=actor,
        batch=batch,
        decisions=[
            ReviewDecision(
                fact_id=fact_id,
                decision=(
                    "accept_verified" if (provenance or {}).get("source_url") else "accept_partial"
                ),
            )
            for fact_id, provenance in ready
        ],
    )


async def _drive_to_approved(db_session: AsyncSession, actor: User, batch):  # type: ignore[no-untyped-def]
    """Walk an already-staged batch to approved through the legal steps."""
    for stage in (
        pipeline.stage_normalize,
        pipeline.stage_dedupe,
        pipeline.stage_validate,
    ):
        batch = await pipeline_support.get_batch(db_session, batch.id)
        await stage(db_session, actor=actor, batch=batch)
    batch = await pipeline_support.get_batch(db_session, batch.id)
    await _decide_everything(db_session, actor, batch)
    batch = await pipeline_support.get_batch(db_session, batch.id)
    await pipeline.stage_approve(db_session, actor=actor, batch=batch)
    return await pipeline_support.get_batch(db_session, batch.id)


async def _stage_all(
    db_session: AsyncSession,
    actor: User,
    rows: list[dict[str, object]],
    *,
    release: bool = False,
    source_ref: str = "sample-fixture.xlsx",
):
    batch = await pipeline.stage_source(
        db_session, actor=actor, source_kind="file", rows=rows, source_ref=source_ref
    )
    for stage in (
        pipeline.stage_normalize,
        pipeline.stage_dedupe,
        pipeline.stage_validate,
    ):
        batch = await pipeline_support.get_batch(db_session, batch.id)
        await stage(db_session, actor=actor, batch=batch)
    batch = await pipeline_support.get_batch(db_session, batch.id)
    await _decide_everything(db_session, actor, batch)
    batch = await pipeline_support.get_batch(db_session, batch.id)
    await pipeline.stage_approve(db_session, actor=actor, batch=batch)
    if release:
        batch = await pipeline_support.get_batch(db_session, batch.id)
        await pipeline.stage_release(db_session, actor=actor, batch=batch)
    return await pipeline_support.get_batch(db_session, batch.id)


async def _facts(db_session: AsyncSession, batch_id: uuid.UUID) -> list[dict[str, object]]:
    rows = (
        await db_session.execute(
            text(
                "SELECT field, entity_kind, value_json, value_state, status, issues,"
                " fact_key FROM catalog_batch_facts WHERE batch_id = :b"
                " ORDER BY created_at, field"
            ).bindparams(b=batch_id)
        )
    ).mappings()
    return [dict(row) for row in rows]


def _issue_codes(fact: dict[str, object]) -> list[str]:
    issues = fact.get("issues") or []
    return [str(item.get("code")) for item in issues]  # type: ignore[union-attr]


async def _medication_id(db_session: AsyncSession, batch_id: uuid.UUID) -> uuid.UUID:
    """The product this batch applied, taken from the batch's own facts."""
    value = (
        await db_session.execute(
            text(
                "SELECT target_id FROM catalog_batch_facts WHERE batch_id = :b"
                " AND entity_kind = 'product_identity' AND target_id IS NOT NULL LIMIT 1"
            ).bindparams(b=batch_id)
        )
    ).scalar_one()
    return uuid.UUID(str(value))


async def _packaging_id(db_session: AsyncSession, medication_id: uuid.UUID) -> uuid.UUID:
    value = (
        await db_session.execute(
            text(
                "SELECT id FROM medication_packaging WHERE medication_id = :m"
                " AND NOT is_deleted ORDER BY level LIMIT 1"
            ).bindparams(m=medication_id)
        )
    ).scalar_one()
    return uuid.UUID(str(value))


# ------------------------------- source ----------------------------------


async def test_source_stores_rows_verbatim_with_a_checksum(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    actor = await _actor(db_session, seeded_user)
    nonce = uuid.uuid4().hex[:6].upper()
    rows = [
        sample_row(nonce=nonce),
        sample_row(nonce=nonce, trade_name_en=f"SAMPLEB{nonce} 10 TAB"),
    ]
    batch = await pipeline.stage_source(
        db_session, actor=actor, source_kind="file", rows=rows, source_ref="sample-fixture.xlsx"
    )
    assert batch.row_count == 2
    assert batch.source_checksum and len(batch.source_checksum) >= 32
    payloads = list(
        (
            await db_session.execute(
                text(
                    "SELECT raw_payload FROM catalog_batch_rows WHERE batch_id = :b"
                    " ORDER BY row_number"
                ).bindparams(b=batch.id)
            )
        ).scalars()
    )
    assert payloads[0]["trade_name_en"] == rows[0]["trade_name_en"]
    assert payloads[0]["__sample_data__"] == SAMPLE_BANNER


async def test_the_same_source_twice_is_refused(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    """The same bytes: staging twice is allowed until one batch releases them.

    Only a RELEASED batch claims its source content, so a staged or abandoned
    attempt stays resumable (a killed import must not lock the pharmacy out of
    its own file). The duplicate is refused at both moments that matter: staging
    the same content after a release, and releasing a second batch that carries
    content another released batch already applied.
    """
    actor = await _actor(db_session, seeded_user)
    rows = [sample_row()]

    # Two batches of the same bytes can both be staged while nothing released,
    # and they are distinct batches, not the same row twice.
    first = await pipeline.stage_source(db_session, actor=actor, source_kind="file", rows=rows)
    second = await pipeline.stage_source(db_session, actor=actor, source_kind="file", rows=rows)
    assert first.id != second.id
    assert first.source_checksum == second.source_checksum

    # Both reach approved through the legal steps; only then does one release.
    second = await _drive_to_approved(db_session, actor, second)
    first = await _drive_to_approved(db_session, actor, first)
    await pipeline.stage_release(db_session, actor=actor, batch=first)

    # 1) The same content staged after a release is refused outright.
    with pytest.raises(ApiError) as excinfo:
        await pipeline.stage_source(db_session, actor=actor, source_kind="file", rows=rows)
    assert excinfo.value.code == ErrorCode.CATALOG_BATCH_DUPLICATE_SOURCE

    # 2) The batch that was staged before the release cannot release it again.
    with pytest.raises(ApiError) as excinfo:
        await pipeline.stage_release(db_session, actor=actor, batch=second)
    assert excinfo.value.code == ErrorCode.CATALOG_BATCH_DUPLICATE_SOURCE
    assert (await pipeline_support.get_batch(db_session, second.id)).status == "approved"


async def test_source_rows_cannot_be_rewritten(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    actor = await _actor(db_session, seeded_user)
    batch = await pipeline.stage_source(
        db_session, actor=actor, source_kind="file", rows=[sample_row()]
    )
    with pytest.raises(DBAPIError):
        await db_session.execute(
            text(
                "UPDATE catalog_batch_rows SET raw_payload = '{}'::jsonb WHERE batch_id = :b"
            ).bindparams(b=batch.id)
        )
        await db_session.commit()
    await db_session.rollback()


async def test_stages_cannot_be_skipped(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    actor = await _actor(db_session, seeded_user)
    batch = await pipeline.stage_source(
        db_session, actor=actor, source_kind="file", rows=[sample_row()]
    )
    with pytest.raises(ApiError) as excinfo:
        await pipeline.stage_release(db_session, actor=actor, batch=batch)
    assert excinfo.value.code == ErrorCode.CATALOG_BATCH_STAGE


# ------------------------------ normalize --------------------------------


async def test_placeholder_gtin_is_stored_as_absent_not_as_a_value(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    actor = await _actor(db_session, seeded_user)
    batch = await _stage_all(
        db_session,
        actor,
        [sample_row(gtin=PLACEHOLDER_GTIN, gtin_status="UNVERIFIED_PLACEHOLDER")],
    )
    facts = {fact["field"]: fact for fact in await _facts(db_session, batch.id)}
    gtin_fact = facts["gtin"]
    assert gtin_fact["value_json"] is None, "a placeholder must be absent, never a value"
    assert gtin_fact["value_state"] == "placeholder"
    assert "gtin_placeholder_or_invalid" in _issue_codes(gtin_fact)


async def test_a_barcode_with_a_bad_check_digit_is_also_absence(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    actor = await _actor(db_session, seeded_user)
    batch = await _stage_all(
        db_session,
        actor,
        [sample_row(gtin=BAD_CHECKSUM_GTIN, gtin_status="PARTIAL")],
    )
    facts = {fact["field"]: fact for fact in await _facts(db_session, batch.id)}
    assert facts["gtin"]["value_json"] is None
    assert "gtin_placeholder_or_invalid" in _issue_codes(facts["gtin"])


async def test_placeholder_manufacturer_is_absence(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    actor = await _actor(db_session, seeded_user)
    batch = await _stage_all(db_session, actor, [sample_row(manufacturer="غير معرفة")])
    facts = {fact["field"]: fact for fact in await _facts(db_session, batch.id)}
    manufacturer = facts["manufacturer"]
    assert manufacturer["value_json"] is None
    assert "manufacturer_placeholder" in _issue_codes(manufacturer)


async def test_price_of_one_is_flagged_not_trusted(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    actor = await _actor(db_session, seeded_user)
    batch = await _stage_all(db_session, actor, [sample_row(price_egp="1")])
    facts = {fact["field"]: fact for fact in await _facts(db_session, batch.id)}
    assert "possible_placeholder_price" in _issue_codes(facts["selling_price"])


async def test_inventory_columns_are_read_and_not_applied(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    actor = await _actor(db_session, seeded_user)
    before = (
        await db_session.execute(text("SELECT COUNT(*) FROM medication_batches"))
    ).scalar_one()
    batch = await _stage_all(db_session, actor, [sample_row(quantity="999")], release=True)
    assert batch.status == "released"
    after = (await db_session.execute(text("SELECT COUNT(*) FROM medication_batches"))).scalar_one()
    assert after == before, "the import takes catalog data without taking the demo stock"
    row_issues = (
        await db_session.execute(
            text("SELECT issues FROM catalog_batch_rows WHERE batch_id = :b").bindparams(b=batch.id)
        )
    ).scalars()
    codes = {issue.get("code") for issues in row_issues for issue in (issues or [])}
    assert "inventory_columns_not_imported" in codes


# -------------------------------- dedupe ---------------------------------


async def test_spelling_variants_of_one_product_are_flagged(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    nonce = uuid.uuid4().hex[:6].upper()
    actor = await _actor(db_session, seeded_user)
    rows = [
        sample_row(nonce=nonce),
        sample_row(
            nonce=nonce,
            trade_name_en=f"  samplepara{nonce}   500mg 20 tab ",
            trade_name_ar=f"سامبل بارا {nonce} 500 مجم",
        ),
    ]
    batch = await _stage_all(db_session, actor, rows)
    facts = await _facts(db_session, batch.id)
    flagged = [fact for fact in facts if "possible_spelling_duplicate" in _issue_codes(fact)]
    assert flagged, "a spelling variant of the same product is surfaced for a human"
    assert any(fact["field"] == "trade_name_en" for fact in flagged)


async def test_identical_rows_in_one_file_are_one_value(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    nonce = uuid.uuid4().hex[:6].upper()
    actor = await _actor(db_session, seeded_user)
    batch = await _stage_all(db_session, actor, [sample_row(nonce=nonce), sample_row(nonce=nonce)])
    facts = await _facts(db_session, batch.id)
    duplicates = [fact for fact in facts if fact["status"] == FACT_DUPLICATE]
    assert duplicates, "the same value twice in one file is one value"
    assert all("duplicate_in_batch" in _issue_codes(fact) for fact in duplicates)


async def test_different_pack_sizes_are_not_duplicates(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    nonce = uuid.uuid4().hex[:6].upper()
    actor = await _actor(db_session, seeded_user)
    rows = [
        sample_row(nonce=nonce, trade_name_en=f"SAMPLEPARA{nonce} 500 MG 20 TAB"),
        sample_row(nonce=nonce, trade_name_en=f"SAMPLEPARA{nonce} 500 MG 30 TAB"),
    ]
    batch = await _stage_all(db_session, actor, rows)
    facts = await _facts(db_session, batch.id)
    pack_keys = {
        fact["fact_key"]
        for fact in facts
        if fact["entity_kind"] == "pack_identity" and fact["status"] != FACT_DUPLICATE
    }
    assert len(pack_keys) >= 2, "two pack sizes are two pack identities, not a duplicate"


async def test_a_conflicting_scientific_name_against_a_live_product_is_marked(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    nonce = uuid.uuid4().hex[:6].upper()
    actor = await _actor(db_session, seeded_user)
    await _stage_all(
        db_session,
        actor,
        [sample_row(nonce=nonce, scientific_name="Sampleparacetamol")],
        release=True,
    )
    batch = await pipeline.stage_source(
        db_session,
        actor=actor,
        source_kind="file",
        rows=[sample_row(nonce=nonce, scientific_name="Sampleparacetamolum")],
        source_ref="sample-fixture-2.xlsx",
    )
    for stage in (pipeline.stage_normalize, pipeline.stage_dedupe, pipeline.stage_validate):
        batch = await pipeline_support.get_batch(db_session, batch.id)
        await stage(db_session, actor=actor, batch=batch)
    facts = await _facts(db_session, batch.id)
    scientific = [fact for fact in facts if fact["field"] == "scientific_name"]
    assert scientific
    assert any(
        fact["value_state"] == "conflict" or "scientific_name_conflict" in _issue_codes(fact)
        for fact in scientific
    ), "a second scientific name for a live product is a conflict, not a correction"


# -------------------------------- review ---------------------------------


async def test_verified_needs_a_source_url(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    actor = await _actor(db_session, seeded_user)
    batch = await pipeline.stage_source(
        db_session, actor=actor, source_kind="file", rows=[sample_row()]
    )
    for stage in (pipeline.stage_normalize, pipeline.stage_dedupe, pipeline.stage_validate):
        batch = await pipeline_support.get_batch(db_session, batch.id)
        await stage(db_session, actor=actor, batch=batch)
    batch = await pipeline_support.get_batch(db_session, batch.id)
    fact_id = (
        await db_session.execute(
            text(
                "SELECT id FROM catalog_batch_facts WHERE batch_id = :b AND status = :s"
                " AND provenance->>'source_url' IS NULL LIMIT 1"
            ).bindparams(b=batch.id, s=FACT_READY)
        )
    ).scalar_one()
    with pytest.raises(ApiError):
        await pipeline.stage_review(
            db_session,
            actor=actor,
            batch=batch,
            decisions=[ReviewDecision(fact_id=fact_id, decision="accept_verified")],
        )


async def test_a_partial_value_never_renders_as_verified(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    actor = await _actor(db_session, seeded_user)
    batch = await _stage_all(
        db_session,
        actor,
        [
            sample_row(
                scientific_name_status="PARTIAL",
                scientific_source_url="https://example.invalid/sample-source",
                gtin=valid_gtin(),
                gtin_status="PARTIAL",
                barcode_source_url="https://example.invalid/sample-source",
            )
        ],
        release=True,
    )
    states = set(
        (
            await db_session.execute(
                text(
                    "SELECT DISTINCT value_state FROM catalog_field_provenance"
                    " WHERE batch_id = :b AND superseded_at IS NULL"
                ).bindparams(b=batch.id)
            )
        ).scalars()
    )
    assert states <= {"verified", "partial", "own"}
    item = await completeness.item_completeness(
        db_session, medication_id=await _medication_id(db_session, batch.id)
    )
    assert item is not None
    assert item["identity_verified"] is False, "a partial value behind it means not verified"


# ------------------------------- release ---------------------------------


async def test_release_creates_identity_pack_and_a_first_price(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    actor = await _actor(db_session, seeded_user)
    nonce = uuid.uuid4().hex[:6].upper()
    batch = await _stage_all(
        db_session,
        actor,
        [
            sample_row(
                nonce=nonce,
                gtin=valid_gtin(nonce),
                gtin_status="VERIFIED",
                barcode_source_url="https://example.invalid/g",
            )
        ],
        release=True,
    )
    assert batch.status == "released"
    medication_id = await _medication_id(db_session, batch.id)
    row = (
        await db_session.execute(
            text(
                "SELECT i.trade_name_en, i.manufacturer, i.identity_source,"
                " pv.selling_price, pv.version_no, pi.gtin, pi.pack_size"
                " FROM catalog_product_identities i"
                " JOIN medication_packaging mp ON mp.medication_id = i.medication_id"
                " JOIN catalog_price_versions pv ON pv.packaging_id = mp.id"
                " LEFT JOIN catalog_pack_identities pi ON pi.packaging_id = mp.id"
                " WHERE i.medication_id = :m ORDER BY pv.version_no LIMIT 1"
            ).bindparams(m=medication_id)
        )
    ).one()
    assert row[0] == f"SAMPLEPARA{nonce} 500 MG 20 TAB"
    assert row[1] == "Sample Manufacturing Co"
    assert row[2] == "import"
    assert Decimal(str(row[3])) == Decimal("12.50")
    assert int(row[4]) == 1
    assert row[5] == valid_gtin(nonce)
    assert Decimal(str(row[6])) == Decimal("20")


async def test_a_second_price_is_appended_and_the_first_is_closed(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    actor = await _actor(db_session, seeded_user)
    batch = await _stage_all(db_session, actor, [sample_row()], release=True)
    packaging_id = await _packaging_id(db_session, await _medication_id(db_session, batch.id))
    second = await price_service.record_price(
        db_session,
        actor=actor,
        packaging_id=packaging_id,
        selling_price=Decimal("14.00"),
        price_source="manual",
    )
    assert second.version_no == 2
    assert second.previous_selling_price == Decimal("12.50")
    history = await price_service.price_history(db_session, packaging_id=packaging_id)
    assert [version.version_no for version in history] == [2, 1]
    assert history[0].superseded_at is None
    assert history[1].superseded_at is not None
    current = await price_service.current_price(db_session, packaging_id=packaging_id)
    assert current is not None and current.selling_price == Decimal("14.00")


async def test_a_price_version_cannot_be_edited_or_deleted(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    actor = await _actor(db_session, seeded_user)
    batch = await _stage_all(db_session, actor, [sample_row()], release=True)
    packaging_id = await _packaging_id(db_session, await _medication_id(db_session, batch.id))
    version_id = (
        await db_session.execute(
            text(
                "SELECT id FROM catalog_price_versions WHERE packaging_id = :p LIMIT 1"
            ).bindparams(p=packaging_id)
        )
    ).scalar_one()
    with pytest.raises(DBAPIError):
        await db_session.execute(
            text("UPDATE catalog_price_versions SET selling_price = 99 WHERE id = :i").bindparams(
                i=version_id
            )
        )
        await db_session.commit()
    await db_session.rollback()
    with pytest.raises(DBAPIError):
        await db_session.execute(
            text("DELETE FROM catalog_price_versions WHERE id = :i").bindparams(i=version_id)
        )
        await db_session.commit()
    await db_session.rollback()


async def test_the_catalog_cannot_be_edited_behind_the_identity_record(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    actor = await _actor(db_session, seeded_user)
    batch = await _stage_all(db_session, actor, [sample_row()], release=True)
    medication_id = await _medication_id(db_session, batch.id)
    with pytest.raises(DBAPIError):
        await db_session.execute(
            text("UPDATE medications SET trade_name = 'SAMPLE RENAMED' WHERE id = :i").bindparams(
                i=medication_id
            )
        )
        await db_session.commit()
    await db_session.rollback()
    with pytest.raises(DBAPIError):
        await db_session.execute(
            text(
                "UPDATE medication_packaging SET selling_price = 99"
                " WHERE medication_id = :i AND NOT is_deleted"
            ).bindparams(i=medication_id)
        )
        await db_session.commit()
    await db_session.rollback()


async def test_a_pack_identity_refuses_a_placeholder_barcode(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    actor = await _actor(db_session, seeded_user)
    batch = await _stage_all(db_session, actor, [sample_row()], release=True)
    medication_id = await _medication_id(db_session, batch.id)
    packaging_id = await _packaging_id(db_session, medication_id)
    with pytest.raises(DBAPIError):
        await db_session.execute(
            text(
                "INSERT INTO catalog_pack_identities"
                " (medication_id, packaging_id, pack_size, pack_unit, base_unit,"
                "  base_unit_qty, gtin)"
                " VALUES (:m, :p, 1, 'box', 'tablet', 1, :gtin)"
            ).bindparams(m=medication_id, p=packaging_id, gtin=PLACEHOLDER_GTIN)
        )
        await db_session.commit()
    await db_session.rollback()


# ------------------------------- rollback --------------------------------


async def test_rollback_restores_the_previous_price_and_soft_deletes_the_new_product(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    actor = await _actor(db_session, seeded_user)
    batch = await _stage_all(db_session, actor, [sample_row()], release=True)
    medication_id = await _medication_id(db_session, batch.id)
    result = await pipeline.stage_rollback(
        db_session, actor=actor, batch=batch, reason="SAMPLE: wrong pack size in the file"
    )
    assert result["facts"] >= 1
    batch = await pipeline_support.get_batch(db_session, batch.id)
    assert batch.status == "rolled_back"
    assert batch.rollback_reason == "SAMPLE: wrong pack size in the file"
    deleted = (
        await db_session.execute(
            text("SELECT is_deleted FROM medications WHERE id = :i").bindparams(i=medication_id)
        )
    ).scalar_one()
    assert deleted is True, "a product the batch created is soft-deleted, never hard-deleted"
    audit = (
        await db_session.execute(
            text(
                "SELECT COUNT(*) FROM audit_logs WHERE action = 'catalog.batch_rolled_back'"
                " AND entity_id = :i"
            ).bindparams(i=batch.id)
        )
    ).scalar_one()
    assert audit == 1


async def test_rollback_puts_the_price_the_batch_found_back_as_a_new_version(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    actor = await _actor(db_session, seeded_user)
    nonce = uuid.uuid4().hex[:6].upper()
    # The product and its 12.50 price exist before the batch runs...
    await _stage_all(db_session, actor, [sample_row(nonce=nonce)], release=True)
    # ...and the batch is the thing that changes the price to 13.00.
    changed = await _stage_all(
        db_session,
        actor,
        [sample_row(nonce=nonce, price_egp="13.00")],
        release=True,
        source_ref="sample-fixture-2.xlsx",
    )
    medication_id = await _medication_id(db_session, changed.id)
    packaging_id = await _packaging_id(db_session, medication_id)
    current = await price_service.current_price(db_session, packaging_id=packaging_id)
    assert current is not None and current.selling_price == Decimal("13.00")
    result = await pipeline.stage_rollback(
        db_session, actor=actor, batch=changed, reason="SAMPLE: undo the sample price change"
    )
    assert result["prices_restored"] >= 1
    current = await price_service.current_price(db_session, packaging_id=packaging_id)
    assert current is not None
    assert current.selling_price == Decimal("12.50"), "the price the batch found is back"
    history = await price_service.price_history(db_session, packaging_id=packaging_id)
    assert history[0].version_no > 2, "the undo is a new version, not an edit of history"


async def test_rollback_refuses_when_a_newer_batch_touched_the_same_product(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    actor = await _actor(db_session, seeded_user)
    nonce = uuid.uuid4().hex[:6].upper()
    first = await _stage_all(db_session, actor, [sample_row(nonce=nonce)], release=True)
    await _stage_all(
        db_session,
        actor,
        [sample_row(nonce=nonce, price_egp="13.00")],
        release=True,
        source_ref="sample-fixture-2.xlsx",
    )
    with pytest.raises(ApiError) as excinfo:
        await pipeline.stage_rollback(
            db_session, actor=actor, batch=first, reason="SAMPLE: undo the older batch"
        )
    assert excinfo.value.code == ErrorCode.CATALOG_BATCH_ROLLBACK_CONFLICT


# ------------------------------ completeness ------------------------------


async def test_completeness_answers_each_axis_separately(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    actor = await _actor(db_session, seeded_user)
    batch = await _stage_all(
        db_session,
        actor,
        [
            sample_row(
                gtin=valid_gtin(),
                gtin_status="VERIFIED",
                barcode_source_url="https://example.invalid/g",
                scientific_name_status="VERIFIED",
                scientific_source_url="https://example.invalid/s",
            )
        ],
        release=True,
    )
    medication_id = await _medication_id(db_session, batch.id)
    item = await completeness.item_completeness(db_session, medication_id=medication_id)
    assert item is not None
    # The workbook carries no strength, dosage form or country column, so a freshly
    # imported product is complete for packaging/barcode and NOT for identity: the
    # four axes are separate answers, and this is the honest one.
    assert item["identity_complete"] is False
    assert item["packaging_complete"] is True
    assert item["barcode_complete"] is True
    assert item["price_complete"] is False, "no human-verified price exists yet"

    branch_id = (
        await db_session.execute(text("SELECT id FROM branches ORDER BY created_at LIMIT 1"))
    ).scalar_one_or_none()
    if branch_id is None:
        branch_id = (
            await db_session.execute(
                text(
                    "INSERT INTO branches (name, country_code, currency_code)"
                    " VALUES ('SAMPLE BRANCH', 'EG', 'EGP') RETURNING id"
                )
            )
        ).scalar_one()
    await db_session.execute(
        text(
            "INSERT INTO branch_inventory (branch_id, medication_id, cached_quantity)"
            " VALUES (:b, :m, 0)"
        ).bindparams(b=branch_id, m=medication_id)
    )
    await db_session.commit()
    dashboard = await completeness.branch_dashboard(db_session, branch_id=branch_id, limit=5)
    assert dashboard["items_total"] >= 1
    assert dashboard["axes"]["price"]["complete_pct"] == 0.0
    assert dashboard["overall_pct"] < 100.0
    assert dashboard["worst_items"]


async def test_identity_completes_only_when_a_person_fills_the_definition(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    from pharmaos_api.models import Medication
    from pharmaos_api.services import catalog_identity_service as identity_service

    actor = await _actor(db_session, seeded_user)
    batch = await _stage_all(db_session, actor, [sample_row()], release=True)
    medication_id = await _medication_id(db_session, batch.id)
    before = await completeness.item_completeness(db_session, medication_id=medication_id)
    assert before is not None and before["identity_complete"] is False

    medication = await db_session.get(Medication, medication_id)
    assert medication is not None
    identity = await identity_service.upsert_identity(
        db_session,
        actor=actor,
        medication=medication,
        values={"dosage_form": "tablet", "strength_text": "500 mg", "country_code": "EG"},
        source="manual",
    )
    await identity_service.set_ingredients(
        db_session,
        actor=actor,
        identity=identity,
        ingredients=[
            identity_service.IngredientIn(
                name="Sampleparacetamol",
                strength_value=Decimal("500"),
                strength_unit="mg",
                is_primary=True,
            )
        ],
    )
    after = await completeness.item_completeness(db_session, medication_id=medication_id)
    assert after is not None
    assert after["identity_complete"] is True, "a filled definition is a complete one"
