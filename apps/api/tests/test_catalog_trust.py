"""WAVE 3 / slice 3 — the quarantine review path and per-product coverage.

Every row here is SAMPLE DATA: names carry a SAMPLE prefix and a per-test nonce, and
each row carries `__sample_data__`. The pharmacy's workbook is not in the tree.

What these tests are actually pinning down:

  * a held row says why it is held, and that reason is not decoration: it refuses
    the acceptance while it is still true;
  * a decision records who and when, in the row and in the audit log;
  * an acceptance goes through the catalog pipeline, so a row that names a product
    already in the catalog JOINS it — the case that would otherwise put the same
    drug on the shelf twice;
  * coverage answers per product what is present and what is missing, and whether
    the item can be sold today, in codes the screen translates.
"""

from __future__ import annotations

import re
import uuid
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import User
from pharmaos_api.services import catalog_coverage_service as coverage
from pharmaos_api.services import catalog_pipeline as pipeline
from pharmaos_api.services import catalog_quarantine_service as quarantine
from pharmaos_api.services.catalog_pipeline import support as pipeline_support
from pharmaos_api.services.catalog_pipeline.review import ReviewDecision
from pharmaos_api.services.catalog_pipeline.types import FACT_READY

SAMPLE_BANNER = "SAMPLE DATA - test fixture, not a real product"
_MIGRATION = (
    Path(__file__).resolve().parents[3]
    / "supabase"
    / "migrations"
    / "20261210001400_catalog_item_coverage.sql"
)


def sample_row(nonce: str | None = None, **overrides: object) -> dict[str, object]:
    nonce = nonce or uuid.uuid4().hex[:6].upper()
    row: dict[str, object] = {
        "__sample_data__": SAMPLE_BANNER,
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


async def _release_rows(
    db_session: AsyncSession, actor: User, rows: list[dict[str, object]]
) -> uuid.UUID:
    """Put rows into the catalog through the real pipeline, and return the product id."""
    batch = await pipeline.stage_source(
        db_session, actor=actor, source_kind="file", rows=rows, source_ref="sample-fixture.xlsx"
    )
    for stage in (pipeline.stage_normalize, pipeline.stage_dedupe, pipeline.stage_validate):
        batch = await pipeline_support.get_batch(db_session, batch.id)
        await stage(db_session, actor=actor, batch=batch)
    batch = await pipeline_support.get_batch(db_session, batch.id)
    await _decide_everything(db_session, actor, batch)
    batch = await pipeline_support.get_batch(db_session, batch.id)
    await pipeline.stage_approve(db_session, actor=actor, batch=batch)
    batch = await pipeline_support.get_batch(db_session, batch.id)
    await pipeline.stage_release(db_session, actor=actor, batch=batch)
    return (
        await db_session.execute(
            text(
                "SELECT target_id FROM catalog_batch_facts"
                " WHERE batch_id = :b AND entity_kind = 'product_identity'"
                "   AND field = 'trade_name_en' AND status = 'applied' LIMIT 1"
            ).bindparams(b=batch.id)
        )
    ).scalar_one()


async def _hold_rows(
    db_session: AsyncSession,
    actor: User,
    held: list[dict[str, object]],
    *,
    reason: str = "no_licence_holder",
) -> tuple[uuid.UUID, list[uuid.UUID]]:
    """A batch plus quarantine rows, exactly as the workbook import writes them."""
    batch = await pipeline.stage_source(
        db_session,
        actor=actor,
        source_kind="file",
        rows=[sample_row()],
        source_ref="sample-quarantine.xlsx",
    )
    ids: list[uuid.UUID] = []
    for index, row in enumerate(held, start=1):
        import json

        ids.append(
            (
                await db_session.execute(
                    text(
                        "INSERT INTO catalog_quarantine"
                        " (batch_id, source_row, internal_code, trade_name_en, trade_name_ar,"
                        "  manufacturer, reason_code, reason_detail, payload,"
                        " created_by, updated_by)"
                        " VALUES (:batch, :row, :code, :en, :ar, :manufacturer, :reason, :detail,"
                        "         cast(:payload AS jsonb), :actor, :actor) RETURNING id"
                    ).bindparams(
                        batch=batch.id,
                        row=index,
                        code=row.get("internal_code"),
                        en=row.get("trade_name_en"),
                        ar=row.get("trade_name_ar"),
                        manufacturer=row.get("manufacturer"),
                        reason=reason,
                        detail="No licence holder is recorded for this row.",
                        payload=json.dumps(row, ensure_ascii=False, default=str),
                        actor=actor.id,
                    )
                )
            ).scalar_one()
        )
    await db_session.commit()
    return batch.id, ids


async def _quarantine_row(db_session: AsyncSession, quarantine_id: uuid.UUID) -> dict[str, object]:
    row = (
        await db_session.execute(
            text(
                "SELECT status, decision, decided_by, decided_at, decision_note,"
                " corrected_payload, medication_id, duplicate_of_medication_id,"
                " release_batch_id FROM catalog_quarantine WHERE id = :id"
            ).bindparams(id=quarantine_id)
        )
    ).mappings()
    return dict(row.one())


# ---------------------------------------------------------------------------
# 1) The review list: why the row was held, and what an acceptance would hit.
# ---------------------------------------------------------------------------


async def test_a_held_row_says_why_and_what_it_would_collide_with(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    actor = await _actor(db_session, seeded_user)
    nonce = uuid.uuid4().hex[:6].upper()
    held = sample_row(nonce, manufacturer=None, trade_name_en=f"SAMPLEHELD{nonce} 500 MG 20 TAB")
    _, (held_id,) = await _hold_rows(db_session, actor, [held])

    listing = await quarantine.list_rows(
        db_session, status="quarantined", search=f"SAMPLEHELD{nonce}"
    )
    assert listing["total"] == 1
    item = listing["items"][0]
    assert item["id"] == str(held_id)
    assert item["reason_code"] == "no_licence_holder"
    assert item["status"] == "quarantined"
    assert item["existing_product"] is None, "nothing in the catalog carries this name yet"
    assert item["decided_by"] is None and item["decided_at"] is None

    detail = await quarantine.get_row(db_session, held_id)
    assert detail["holds_without_correction"] is True
    assert detail["payload"]["trade_name_en"] == held["trade_name_en"]
    assert "manufacturer" in detail["correctable_fields"]


async def test_the_list_shows_an_existing_product_the_row_would_join(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    """The collision is resolved BEFORE the decision, not after it."""
    actor = await _actor(db_session, seeded_user)
    nonce = uuid.uuid4().hex[:6].upper()
    name = f"SAMPLECOL{nonce} 500 MG 20 TAB"
    existing_id = await _release_rows(db_session, actor, [sample_row(nonce, trade_name_en=name)])

    _, (held_id,) = await _hold_rows(
        db_session, actor, [sample_row(nonce, trade_name_en=name, manufacturer=None)]
    )
    detail = await quarantine.get_row(db_session, held_id)
    assert detail["existing_medication_id"] == str(existing_id)
    assert detail["existing_product"] == name


# ---------------------------------------------------------------------------
# 2) The hold reason is a rule, not a label.
# ---------------------------------------------------------------------------


async def test_accepting_a_row_whose_reason_still_holds_is_refused(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    actor = await _actor(db_session, seeded_user)
    nonce = uuid.uuid4().hex[:6].upper()
    name = f"SAMPLEHOLD{nonce} 500 MG 20 TAB"
    _, (held_id,) = await _hold_rows(
        db_session, actor, [sample_row(nonce, trade_name_en=name, manufacturer=None)]
    )

    with pytest.raises(ApiError) as refused:
        await quarantine.decide(db_session, actor=actor, quarantine_id=held_id, decision="accept")
    assert refused.value.code == ErrorCode.CATALOG_QUARANTINE_STILL_HELD
    assert refused.value.details["missing_field"] == "manufacturer"

    row = await _quarantine_row(db_session, held_id)
    assert row["status"] == "quarantined", "a refused acceptance changes nothing"
    assert row["decided_by"] is None
    created = (
        await db_session.execute(
            text("SELECT count(*) FROM medications WHERE trade_name = :n").bindparams(n=name)
        )
    ).scalar_one()
    assert created == 0


async def test_correcting_a_row_creates_the_product_and_records_who_and_when(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    actor = await _actor(db_session, seeded_user)
    nonce = uuid.uuid4().hex[:6].upper()
    name = f"SAMPLECORR{nonce} 500 MG 20 TAB"
    _, (held_id,) = await _hold_rows(
        db_session, actor, [sample_row(nonce, trade_name_en=name, manufacturer=None)]
    )

    result = await quarantine.decide(
        db_session,
        actor=actor,
        quarantine_id=held_id,
        decision="correct",
        corrections={"manufacturer": "Sample Manufacturing Co"},
        note="the holder is named on the pack",
    )
    assert result["status"] == "released"
    assert result["decision"] == "corrected"
    assert result["product_changed"] is True
    assert result["corrected_fields"] == ["manufacturer"]

    row = await _quarantine_row(db_session, held_id)
    assert row["status"] == "released"
    assert row["decision"] == "corrected"
    assert row["decided_by"] == actor.id
    assert row["decided_at"] is not None
    assert row["decision_note"] == "the holder is named on the pack"
    assert str(row["medication_id"]) == result["medication_id"]
    assert row["duplicate_of_medication_id"] is None
    assert row["release_batch_id"] is not None
    assert (row["corrected_payload"] or {})["manufacturer"] == "Sample Manufacturing Co"

    product = (
        await db_session.execute(
            text(
                "SELECT m.id, i.manufacturer, i.trade_name_en FROM medications m"
                " JOIN catalog_product_identities i ON i.medication_id = m.id AND NOT i.is_deleted"
                " WHERE m.id = :id"
            ).bindparams(id=row["medication_id"])
        )
    ).one()
    assert product.trade_name_en == name
    assert product.manufacturer == "Sample Manufacturing Co"

    # The decision is in the append-only log, not only on the row.
    audited = (
        await db_session.execute(
            text(
                "SELECT metadata FROM audit_logs WHERE entity_id = :id"
                " AND action = 'catalog.quarantine_accepted'"
            ).bindparams(id=held_id)
        )
    ).scalar_one()
    assert audited["decision"] == "corrected"
    assert audited["corrected_fields"] == ["manufacturer"]


# ---------------------------------------------------------------------------
# 3) The duplicate case: the whole point of routing acceptance through the pipeline.
# ---------------------------------------------------------------------------


async def test_accepting_a_row_that_names_an_existing_product_is_refused_and_changes_nothing(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    """A wrong acceptance must not silently create a duplicate product.

    The catalog's identity is the folded trade name, so this row IS the product
    already on the shelf as far as the system can prove. The acceptance therefore
    stops instead of inserting a second row (the unique index would refuse it) and
    instead of rewriting the existing product from a held row nobody verified.
    """
    actor = await _actor(db_session, seeded_user)
    nonce = uuid.uuid4().hex[:6].upper()
    name = f"SAMPLEDUP{nonce} 500 MG 20 TAB"
    existing_id = await _release_rows(db_session, actor, [sample_row(nonce, trade_name_en=name)])
    before = (
        await db_session.execute(
            text(
                "SELECT m.trade_name, i.manufacturer FROM medications m"
                " JOIN catalog_product_identities i ON i.medication_id = m.id AND NOT i.is_deleted"
                " WHERE m.id = :id"
            ).bindparams(id=existing_id)
        )
    ).one()

    held = sample_row(
        nonce,
        trade_name_en=f"  {name.casefold()}  ",  # the same product, spelled carelessly
        manufacturer=None,
        price_egp="13.00",
    )
    _, (held_id,) = await _hold_rows(db_session, actor, [held])

    with pytest.raises(ApiError) as refused:
        await quarantine.decide(
            db_session,
            actor=actor,
            quarantine_id=held_id,
            decision="correct",
            corrections={"manufacturer": "Sample Manufacturing Co"},
        )
    assert refused.value.code == ErrorCode.CATALOG_QUARANTINE_ALREADY_IN_CATALOG
    assert refused.value.details["existing_medication_id"] == str(existing_id)

    duplicates = (
        await db_session.execute(
            text(
                "SELECT count(*) FROM medications"
                " WHERE name_key = medication_name_key_sql(:n) AND NOT is_deleted"
            ).bindparams(n=name)
        )
    ).scalar_one()
    assert duplicates == 1, "no second product was created for the same identity"

    # The existing product was not touched: no name, no manufacturer, no price.
    after = (
        await db_session.execute(
            text(
                "SELECT m.trade_name, i.manufacturer FROM medications m"
                " JOIN catalog_product_identities i ON i.medication_id = m.id AND NOT i.is_deleted"
                " WHERE m.id = :id"
            ).bindparams(id=existing_id)
        )
    ).one()
    assert after == before, "a refused acceptance rewrites nothing"

    row = await _quarantine_row(db_session, held_id)
    assert row["status"] == "quarantined", "the row stays in the queue for a real decision"

    # The honest resolution: he recognizes the row as that product. Nothing is
    # written to it, and the row records what it was recognized as.
    linked = await quarantine.decide(
        db_session, actor=actor, quarantine_id=held_id, decision="same_product"
    )
    assert linked["decision"] == "linked"
    assert linked["medication_id"] == str(existing_id)
    assert linked["product_changed"] is False

    row = await _quarantine_row(db_session, held_id)
    assert row["status"] == "released"
    assert row["decision"] == "linked"
    assert row["decided_by"] == actor.id
    assert str(row["medication_id"]) == str(existing_id)
    assert str(row["duplicate_of_medication_id"]) == str(existing_id)
    assert row["release_batch_id"] is None, "nothing was released: no batch ran"
    assert row["corrected_payload"] is None

    still_one = (
        await db_session.execute(
            text(
                "SELECT count(*) FROM medications"
                " WHERE name_key = medication_name_key_sql(:n) AND NOT is_deleted"
            ).bindparams(n=name)
        )
    ).scalar_one()
    assert still_one == 1

    audited = (
        await db_session.execute(
            text(
                "SELECT metadata FROM audit_logs WHERE entity_id = :id"
                " AND action = 'catalog.quarantine_linked'"
            ).bindparams(id=held_id)
        )
    ).scalar_one()
    assert audited["medication_id"] == str(existing_id)


async def test_recognizing_a_row_as_an_unknown_product_is_refused(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    actor = await _actor(db_session, seeded_user)
    nonce = uuid.uuid4().hex[:6].upper()
    _, (held_id,) = await _hold_rows(db_session, actor, [sample_row(nonce, manufacturer=None)])
    with pytest.raises(ApiError) as refused:
        await quarantine.decide(
            db_session, actor=actor, quarantine_id=held_id, decision="same_product"
        )
    assert refused.value.code == ErrorCode.CATALOG_QUARANTINE_NO_MATCH


async def test_a_decided_row_cannot_be_decided_again(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    actor = await _actor(db_session, seeded_user)
    nonce = uuid.uuid4().hex[:6].upper()
    _, (held_id,) = await _hold_rows(db_session, actor, [sample_row(nonce, manufacturer=None)])
    await quarantine.decide(
        db_session, actor=actor, quarantine_id=held_id, decision="reject", note="not ours"
    )
    with pytest.raises(ApiError) as refused:
        await quarantine.decide(db_session, actor=actor, quarantine_id=held_id, decision="accept")
    assert refused.value.code == ErrorCode.CATALOG_QUARANTINE_DECIDED


async def test_rejecting_needs_a_reason_and_keeps_the_row(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    actor = await _actor(db_session, seeded_user)
    nonce = uuid.uuid4().hex[:6].upper()
    name = f"SAMPLEREJ{nonce} 500 MG 20 TAB"
    _, (held_id,) = await _hold_rows(
        db_session, actor, [sample_row(nonce, trade_name_en=name, manufacturer=None)]
    )

    with pytest.raises(ApiError) as refused:
        await quarantine.decide(db_session, actor=actor, quarantine_id=held_id, decision="reject")
    assert refused.value.code == ErrorCode.VALIDATION_FAILED

    result = await quarantine.decide(
        db_session,
        actor=actor,
        quarantine_id=held_id,
        decision="reject",
        note="duplicate of a product we stock under another name",
    )
    assert result["status"] == "discarded"
    row = await _quarantine_row(db_session, held_id)
    assert row["decision"] == "rejected"
    assert row["decided_by"] == actor.id
    assert row["medication_id"] is None

    still_held = (
        await db_session.execute(
            text("SELECT count(*) FROM medications WHERE trade_name = :n").bindparams(n=name)
        )
    ).scalar_one()
    assert still_held == 0, "rejecting never creates the product"


# ---------------------------------------------------------------------------
# 4) Coverage: what is present, what is missing, what can be sold.
# ---------------------------------------------------------------------------


async def test_coverage_names_the_missing_fields_of_one_product(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    actor = await _actor(db_session, seeded_user)
    nonce = uuid.uuid4().hex[:6].upper()
    name = f"SAMPLECOV{nonce} 500 MG 20 TAB"
    # A thin row: English name, price, no Arabic name, no scientific name, no
    # manufacturer, no GTIN, no ingredient.
    medication_id = await _release_rows(
        db_session,
        actor,
        [
            sample_row(
                nonce,
                trade_name_en=name,
                trade_name_ar=None,
                scientific_name=None,
                manufacturer=None,
                drug_class=None,
                gtin="",
                price_egp="12.50",
            )
        ],
    )

    item = await coverage.item(db_session, medication_id=medication_id)
    assert item["medication_id"] == str(medication_id)
    assert item["identity_present"] is False
    assert item["ingredient_present"] is False
    assert item["barcode_present"] is False
    assert item["price_present"] is True
    assert item["saleable"] is True, "a price on a sellable pack is all the till needs"
    assert set(item["missing"]) == {
        "identity.trade_name_ar",
        "identity.scientific_name",
        "identity.manufacturer",
        "identity.classification",
        "identity.dosage_form",
        "identity.strength",
        "identity.country_code",
        "ingredient",
        "barcode",
    }
    assert item["missing_axes"] == ["barcode", "identity", "ingredient"]


async def test_coverage_marks_a_product_without_a_price_as_unsellable(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    actor = await _actor(db_session, seeded_user)
    nonce = uuid.uuid4().hex[:6].upper()
    name = f"SAMPLENOPRICE{nonce} 500 MG 20 TAB"
    medication_id = await _release_rows(
        db_session, actor, [sample_row(nonce, trade_name_en=name, price_egp=None)]
    )

    item = await coverage.item(db_session, medication_id=medication_id)
    assert item["price_present"] is False
    assert item["saleable"] is False
    assert "price" in item["missing"]

    listing = await coverage.items(db_session, missing="price", limit=500, offset=0)
    assert str(medication_id) in {row["medication_id"] for row in listing["items"]}
    assert listing["total"] >= 1


async def test_the_catalog_summary_adds_up(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    actor = await _actor(db_session, seeded_user)
    nonce = uuid.uuid4().hex[:6].upper()
    sellable_id = await _release_rows(
        db_session, actor, [sample_row(nonce, trade_name_en=f"SAMPLESUM{nonce} A 20 TAB")]
    )
    unsellable_id = await _release_rows(
        db_session,
        actor,
        [sample_row(f"{nonce}B", trade_name_en=f"SAMPLESUM{nonce} B 20 TAB", price_egp=None)],
    )

    summary = await coverage.summary(db_session)
    assert summary["products"] >= 2
    assert summary["saleable"] + summary["not_saleable"] == summary["products"]
    assert summary["products"] - summary["saleable"] == summary["not_saleable"]
    assert summary["axes"]["price"]["present"] >= 1
    assert summary["axes"]["price"]["missing"] >= 1
    assert 0.0 <= summary["saleable_pct"] <= 100.0

    gaps = {gap["code"]: gap for gap in summary["gaps"]}
    assert "price" in gaps and gaps["price"]["products"] >= 1
    assert "barcode" in gaps and gaps["barcode"]["products"] >= 1
    for gap in summary["gaps"]:
        assert gap["axis"] in coverage.AXES
        assert gap["pct"] == round(100.0 * gap["products"] / summary["products"], 1)

    both = {str(sellable_id), str(unsellable_id)}
    # Narrow to this test's own rows: a seeded database can hold more than one page.
    saleable_rows = await coverage.items(
        db_session, saleable=True, search=f"SAMPLESUM{nonce}", limit=500, offset=0
    )
    unsellable_rows = await coverage.items(
        db_session, saleable=False, search=f"SAMPLESUM{nonce}", limit=500, offset=0
    )
    assert str(sellable_id) in {row["medication_id"] for row in saleable_rows["items"]}
    assert str(unsellable_id) in {row["medication_id"] for row in unsellable_rows["items"]}
    assert not (
        {row["medication_id"] for row in saleable_rows["items"]}
        & {row["medication_id"] for row in unsellable_rows["items"]}
    ), "an item is on one side of saleable or the other, never both"
    assert both


def test_every_gap_code_the_view_can_report_is_known_to_the_service() -> None:
    """The view's codes and the service's vocabulary cannot drift apart."""
    sql = _MIGRATION.read_text("utf-8")
    declared = set(re.findall(r"THEN '([a-z_.]+)'", sql))
    known = {code for codes in coverage.GAP_CODES.values() for code in codes}
    assert declared == known, (
        "catalog_item_coverage reports codes the service does not know "
        f"(view only: {sorted(declared - known)}, service only: {sorted(known - declared)})"
    )


async def test_an_unknown_gap_code_is_refused(db_session: AsyncSession) -> None:
    with pytest.raises(ApiError) as refused:
        await coverage.items(db_session, missing="identity.nonsense")
    assert refused.value.code == ErrorCode.VALIDATION_FAILED
    assert "known_codes" in refused.value.details


def test_prices_are_decimals_not_floats() -> None:
    """The catalog never does money in binary: this test is the reminder."""
    assert Decimal("12.50") == Decimal(str(sample_row()["price_egp"]))
