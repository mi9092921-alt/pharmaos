"""Stage 4 — validate: refuse facts that cannot be true, flag the ones that cannot
be trusted.

The difference matters. A fact is INVALID when it contradicts the schema or the
catalog's own rules (a negative price, a name that is 400 characters long, an
unknown unit code); it can never be released. A fact is READY WITH A WARNING when
it is structurally fine but suspect (a price of 1, a name with no pack, an
enrichment value with no source); the reviewer sees the warning and decides.

Nothing here writes to the catalog. Validation is a statement about the batch.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.models import CatalogBatch, CatalogBatchFact, User
from pharmaos_api.services.catalog_pipeline import support
from pharmaos_api.services.catalog_pipeline.types import (
    ENTITY_IDENTITY,
    ENTITY_PACK,
    ENTITY_PRICE,
    FACT_ABSENT,
    FACT_DUPLICATE,
    FACT_INVALID,
    FACT_READY,
    Issue,
)

_MAX_TEXT = 255
_MAX_PRICE = Decimal("100000000")
_VALID_ROUTES = frozenset(
    {
        "oral",
        "topical",
        "injectable",
        "rectal",
        "otic",
        "nasal",
        "ophthalmic",
        "vaginal",
        "inhalation",
        "sublingual",
        "transdermal",
    }
)
_IDENTITY_REQUIRED = {"trade_name_en"}


async def _valid_unit_codes(session: AsyncSession) -> set[str]:
    rows = (await session.execute(text("SELECT code FROM catalog_unit_codes"))).all()
    return {str(row[0]) for row in rows}


def _check_identity(fact: CatalogBatchFact, valid_units: set[str]) -> list[Issue]:
    issues: list[Issue] = []
    value = fact.value_json
    if fact.field in _IDENTITY_REQUIRED and (value is None or str(value).strip() == ""):
        issues.append(
            Issue(
                code="required_field_empty",
                message=f"{fact.field} is required for a product identity.",
                field=fact.field,
            )
        )
    if isinstance(value, str) and len(value) > _MAX_TEXT:
        issues.append(
            Issue(
                code="text_too_long",
                message=f"{fact.field} is longer than {_MAX_TEXT} characters.",
                field=fact.field,
            )
        )
    if (
        fact.field == "country_code"
        and isinstance(value, str)
        and value
        and (len(value) != 2 or not value.isalpha())
    ):
        issues.append(
            Issue(
                code="country_code_invalid",
                message="A country code is two letters (ISO 3166-1 alpha-2).",
                field=fact.field,
            )
        )
    if (
        fact.field == "route"
        and isinstance(value, str)
        and value
        and value.strip().casefold() not in _VALID_ROUTES
    ):
        issues.append(
            Issue(
                code="route_unknown",
                message=f"Route {value!r} is not one of the allowed terms.",
                field=fact.field,
                severity="warning",
            )
        )
    if fact.field == "classification" and isinstance(value, str) and len(value) > 100:
        issues.append(
            Issue(
                code="classification_too_long",
                message="The classification is longer than the column.",
                field=fact.field,
            )
        )
    _ = valid_units
    return issues


def _check_pack(fact: CatalogBatchFact, valid_units: set[str]) -> list[Issue]:
    issues: list[Issue] = []
    value = fact.value_json
    if fact.field == "pack_unit" and isinstance(value, str) and value not in valid_units:
        issues.append(
            Issue(
                code="pack_unit_unknown",
                message=f"Pack unit {value!r} is not in the unit dictionary.",
                field=fact.field,
            )
        )
    if fact.field == "pack_size" and value is not None:
        try:
            size = Decimal(str(value))
        except InvalidOperation:
            issues.append(
                Issue(
                    code="pack_size_unreadable",
                    message="Pack size is not a number.",
                    field=fact.field,
                )
            )
        else:
            if size <= 0:
                issues.append(
                    Issue(
                        code="pack_size_invalid",
                        message="Pack size must be positive.",
                        field=fact.field,
                    )
                )
            elif size != size.to_integral_value():
                issues.append(
                    Issue(
                        code="pack_size_fractional",
                        message="A pack size is a whole number of units.",
                        field=fact.field,
                        severity="warning",
                    )
                )
    if (
        fact.field == "gtin"
        and isinstance(value, str)
        and not (8 <= len(value) <= 14 and value.isdigit())
    ):
        issues.append(
            Issue(code="gtin_malformed", message="A GTIN is 8 to 14 digits.", field=fact.field)
        )
    return issues


def _check_price(fact: CatalogBatchFact) -> list[Issue]:
    issues: list[Issue] = []
    if fact.value_json is None:
        issues.append(
            Issue(
                code="price_missing",
                message="A sellable pack needs a price.",
                field=fact.field,
                severity="warning",
            )
        )
        return issues
    try:
        amount = Decimal(str(fact.value_json))
    except InvalidOperation:
        issues.append(
            Issue(code="price_unreadable", message="Price is not a number.", field=fact.field)
        )
        return issues
    if amount < 0:
        issues.append(
            Issue(code="price_negative", message="Price cannot be negative.", field=fact.field)
        )
    if amount > _MAX_PRICE:
        issues.append(
            Issue(code="price_out_of_range", message="Price is out of range.", field=fact.field)
        )
    if amount != amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP):
        issues.append(
            Issue(
                code="price_precision",
                message="Price has more than two decimals.",
                field=fact.field,
            )
        )
    return issues


def _check_fact(fact: CatalogBatchFact, valid_units: set[str]) -> list[Issue]:
    if fact.entity_kind == ENTITY_IDENTITY:
        return _check_identity(fact, valid_units)
    if fact.entity_kind == ENTITY_PACK:
        return _check_pack(fact, valid_units)
    if fact.entity_kind == ENTITY_PRICE:
        return _check_price(fact)
    return []


async def stage_validate(
    session: AsyncSession, *, actor: User | None, batch: CatalogBatch, commit: bool = True
) -> dict[str, int]:
    support.require_status(batch, "deduped")
    facts = list(
        (
            await session.execute(
                select(CatalogBatchFact).where(CatalogBatchFact.batch_id == batch.id)
            )
        )
        .scalars()
        .all()
    )
    valid_units = await _valid_unit_codes(session)

    invalid = 0
    absent = 0
    ready = 0
    warnings = 0
    for fact in facts:
        if fact.status in {FACT_DUPLICATE, FACT_INVALID}:
            continue
        issues = _check_fact(fact, valid_units)
        blocking = [issue for issue in issues if issue.severity == "error"]
        if issues:
            fact.issues = [*fact.issues, *[issue.as_dict() for issue in issues]]
            warnings += len([issue for issue in issues if issue.severity != "error"])
        if fact.value_json is None:
            # Nothing to review: the row did not carry this field, or it carried a
            # placeholder. It stays visible in the ledger as absence, and it can
            # never be released as a value.
            fact.status = FACT_ABSENT
            absent += 1
        elif blocking:
            fact.status = FACT_INVALID
            invalid += 1
        else:
            fact.status = FACT_READY
            ready += 1
    await session.flush()

    batch.issue_count = sum(len(fact.issues) for fact in facts)
    await support.advance(
        session,
        batch=batch,
        actor=actor,
        to_status="validated",
        detail={"ready": ready, "invalid": invalid, "absent": absent, "warnings": warnings},
    )
    if commit:
        await session.commit()
    return {"ready": ready, "invalid": invalid, "absent": absent, "warnings": warnings}


def summary_of(facts: list[CatalogBatchFact]) -> dict[str, Any]:
    """Counts the review screen shows: what can be released, and what cannot."""
    by_status: dict[str, int] = {}
    for fact in facts:
        by_status[fact.status] = by_status.get(fact.status, 0) + 1
    return by_status
