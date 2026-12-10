"""Stage 3 — dedupe: decide which facts describe a product that already exists.

Three kinds of duplicate are looked for, and they are different problems:

  1. the same product spelled differently in the same batch
     ("Panadol Extra" / "panadol  extra" / "بنادول إكسترا" vs "بنادول اكسترا"),
     caught by the folded name key (the same key the unique index uses);
  2. near-duplicates that differ only in spelling noise
     ("PANADOL-EXTRA" vs "PANADOL EXTRA"), caught by a trigram similarity pass
     inside the batch (PostgreSQL pg_trgm, the extension the catalog search
     already uses) and reported as a warning, never auto-merged;
  3. the same name with a different pack: the pharmacy's own workbook has 1,331
     (English name + manufacturer) groups covering 3,950 rows, mostly cosmetics
     differing by shade or size, so a name alone is not a product. Pack identity
     (size + unit, when the name states it) is part of the key, and a group whose
     pack is unknown is flagged rather than merged.

A conflicting scientific name for one product is recorded as a conflict: the value
stays reviewable but can never be released as verified.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.models import CatalogBatch, CatalogBatchFact, CatalogExternalCode, User
from pharmaos_api.services.catalog_pipeline import support
from pharmaos_api.services.catalog_pipeline.types import (
    ENTITY_IDENTITY,
    ENTITY_PACK,
    FACT_DUPLICATE,
    FACT_INVALID,
    FACT_READY,
    Issue,
)

_SIMILARITY_THRESHOLD = 0.85


async def _existing_medication_id(
    session: AsyncSession, *, source_kind: str, internal_code: str | None, name: str | None
) -> Any:
    """Resolve an existing product by the source's own key first, then by name."""
    if internal_code:
        mapped = (
            await session.execute(
                select(CatalogExternalCode.medication_id).where(
                    CatalogExternalCode.source_kind == source_kind,
                    CatalogExternalCode.external_code == internal_code,
                    CatalogExternalCode.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if mapped is not None:
            return mapped
    if name:
        found = (
            await session.execute(
                text(
                    "SELECT medication_id FROM catalog_product_identities "
                    "WHERE medication_name_key_sql(trade_name_en) = "
                    "medication_name_key_sql(:name) AND NOT is_deleted LIMIT 1"
                ).bindparams(name=name)
            )
        ).scalar_one_or_none()
        if found is not None:
            return found
    return None


async def _near_duplicate_keys(session: AsyncSession, keys: list[str]) -> dict[str, list[str]]:
    """In-batch keys whose names are >= 0.85 similar, sharing their first token."""
    if not keys:
        return {}
    rows = (await session.execute(text("""
                WITH k AS (
                    SELECT DISTINCT value AS key FROM unnest(cast(:keys AS text[])) AS value
                )
                SELECT a.key, b.key
                FROM k a JOIN k b
                  ON a.key < b.key
                 AND split_part(a.key, ' ', 1) = split_part(b.key, ' ', 1)
                WHERE similarity(a.key, b.key) >= :threshold
                """).bindparams(keys=keys, threshold=_SIMILARITY_THRESHOLD))).all()
    pairs: dict[str, list[str]] = defaultdict(list)
    for left, right in rows:
        pairs[str(left)].append(str(right))
        pairs[str(right)].append(str(left))
    return dict(pairs)


def _append_issue(fact: CatalogBatchFact, issue: Issue) -> None:
    fact.issues = [*fact.issues, issue.as_dict()]


async def stage_dedupe(
    session: AsyncSession, *, actor: User | None, batch: CatalogBatch, commit: bool = True
) -> dict[str, int]:
    support.require_status(batch, "normalized")
    facts = list(
        (
            await session.execute(
                select(CatalogBatchFact)
                .where(CatalogBatchFact.batch_id == batch.id)
                .order_by(CatalogBatchFact.created_at, CatalogBatchFact.id)
            )
        )
        .scalars()
        .all()
    )

    # 1) A second fact for the same (entity, field, key) in the batch: the first
    #    one wins, the rest are reported with the row that already carried it.
    seen: dict[tuple[str, str, str], CatalogBatchFact] = {}
    duplicates = 0
    for fact in facts:
        if fact.status == FACT_INVALID:
            continue
        marker = (fact.entity_kind, fact.field, fact.fact_key)
        first = seen.get(marker)
        if first is not None:
            fact.status = FACT_DUPLICATE
            _append_issue(
                fact,
                Issue(
                    code="duplicate_in_batch",
                    message=f"Row {first.provenance.get('source_row')} already carries this value.",
                    field=fact.field,
                ),
            )
            duplicates += 1
            continue
        seen[marker] = fact

    # 2) Near-duplicate spellings inside the batch (reported, never merged).
    identity_keys = sorted({fact.fact_key for fact in facts if fact.entity_kind == ENTITY_IDENTITY})
    near = await _near_duplicate_keys(session, identity_keys)
    spelling_flags = 0
    for fact in facts:
        others = near.get(fact.fact_key)
        if not others or fact.status in {FACT_DUPLICATE, FACT_INVALID}:
            continue
        _append_issue(
            fact,
            Issue(
                code="possible_spelling_duplicate",
                message="A similar name is also in this batch: " + ", ".join(sorted(others)[:3]),
                field=fact.field,
                severity="warning",
            ),
        )
        spelling_flags += 1

    # 3) Conflicting scientific names for one product, in the batch and against
    #    the product the batch would update.
    names_by_key: dict[str, set[str]] = defaultdict(set)
    for fact in facts:
        if fact.entity_kind != ENTITY_IDENTITY or fact.field != "scientific_name":
            continue
        value = fact.value_json
        if isinstance(value, str) and value.strip():
            names_by_key[fact.fact_key].add(value.strip().casefold())
    conflicts = 0
    for fact in facts:
        if fact.entity_kind != ENTITY_IDENTITY or fact.field != "scientific_name":
            continue
        if fact.value_json is None:
            continue
        if len(names_by_key.get(fact.fact_key, set())) > 1:
            fact.value_state = "conflict"
            fact.status = FACT_READY
            _append_issue(
                fact,
                Issue(
                    code="scientific_name_conflict",
                    message="This product carries more than one scientific name in the batch.",
                    field="scientific_name",
                ),
            )
            conflicts += 1

    # 4) Pack-unit consistency: one product claimed at one size in two units is a
    #    data problem, not a second pack.
    sizes_by_identity: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    units_by_identity: dict[str, set[str]] = defaultdict(set)
    for fact in facts:
        if fact.entity_kind != ENTITY_PACK:
            continue
        identity_key = fact.fact_key.rsplit("|", 2)[0]
        if fact.field == "pack_size" and fact.value_json is not None:
            units_by_identity[identity_key].add(f"size:{fact.value_json}")
            sizes_by_identity[identity_key][str(fact.value_json)].add("size")
        if fact.field == "pack_unit" and fact.value_json is not None:
            units_by_identity[identity_key].add(f"unit:{fact.value_json}")
            sizes_by_identity[identity_key].setdefault(str(fact.value_json), set())
    unit_conflicts = 0
    for fact in facts:
        if fact.entity_kind != ENTITY_PACK or fact.field != "pack_unit":
            continue
        identity_key = fact.fact_key.rsplit("|", 2)[0]
        sizes = {
            size
            for size, marks in sizes_by_identity.get(identity_key, {}).items()
            if "size" in marks
        }
        units = {
            marker.split(":", 1)[1]
            for marker in units_by_identity.get(identity_key, set())
            if marker.startswith("unit:")
        }
        if len(sizes) == 1 and len(units) > 1:
            fact.value_state = "conflict"
            _append_issue(
                fact,
                Issue(
                    code="pack_unit_conflict",
                    message="The same product is claimed at one size in more than one unit.",
                    field="pack_unit",
                ),
            )
            unit_conflicts += 1

    # 5) Point every fact at the product it would update, so release knows
    #    whether it creates or corrects.
    resolved = 0
    for fact in facts:
        if fact.status in {FACT_DUPLICATE, FACT_INVALID}:
            continue
        provenance = fact.provenance or {}
        internal_code = provenance.get("internal_code")
        name = (
            fact.value_json
            if fact.entity_kind == ENTITY_IDENTITY
            and fact.field == "trade_name_en"
            and isinstance(fact.value_json, str)
            else None
        )
        target = await _existing_medication_id(
            session,
            source_kind=batch.source_kind,
            internal_code=internal_code if isinstance(internal_code, str) else None,
            name=name,
        )
        if target is not None:
            fact.target_id = target
            resolved += 1

    conflicts += await _flag_live_scientific_conflicts(session, facts)

    await session.flush()
    batch.issue_count = sum(len(fact.issues) for fact in facts)
    await support.advance(
        session,
        batch=batch,
        actor=actor,
        to_status="deduped",
        detail={
            "duplicates": duplicates,
            "spelling_flags": spelling_flags,
            "scientific_conflicts": conflicts,
            "pack_unit_conflicts": unit_conflicts,
            "resolved_targets": resolved,
        },
    )
    if commit:
        await session.commit()
    return {
        "duplicates": duplicates,
        "spelling_flags": spelling_flags,
        "scientific_conflicts": conflicts,
        "pack_unit_conflicts": unit_conflicts,
        "resolved_targets": resolved,
    }


async def _flag_live_scientific_conflicts(
    session: AsyncSession, facts: list[CatalogBatchFact]
) -> int:
    """A second scientific name for a product that already has one is a conflict.

    The file alone cannot say which name is right, so the fact goes to a reviewer
    marked as a conflict instead of quietly overwriting the definition.
    """
    flagged = 0
    for fact in facts:
        if fact.entity_kind != ENTITY_IDENTITY or fact.field != "scientific_name":
            continue
        if fact.target_id is None or not isinstance(fact.value_json, str):
            continue
        existing = (
            await session.execute(
                text(
                    "SELECT scientific_name FROM catalog_product_identities"
                    " WHERE medication_id = :m AND NOT is_deleted LIMIT 1"
                ).bindparams(m=fact.target_id)
            )
        ).scalar_one_or_none()
        if not isinstance(existing, str) or not existing.strip():
            continue
        if existing.strip().casefold() == fact.value_json.strip().casefold():
            continue
        fact.value_state = "conflict"
        fact.status = FACT_READY
        _append_issue(
            fact,
            Issue(
                code="scientific_name_conflict",
                message=(
                    "The product already carries a different scientific name; "
                    "a reviewer must decide which one is right."
                ),
                field="scientific_name",
            ),
        )
        flagged += 1
    return flagged
