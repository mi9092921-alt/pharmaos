"""Stage 2 — normalize: turn each raw row into facts, with a source for each one.

What "normalize" means here, concretely:

  * text: Arabic and Latin names are folded the same way the medication name key
    folds them (the DB function normalize_arabic, called once for the whole batch
    so Python cannot drift from the index), and whitespace is collapsed;
  * "no value" markers ("غير معرفة", "N/A", "-") become ABSENT, not text;
  * a GTIN is either a valid GS1 number or absent: an 8-digit placeholder such as
    the workbook's 12345678 is stored as absent with the placeholder state, which
    is a fact about the source, not a barcode;
  * a price is parsed as a decimal (never a float) and a price of exactly 1 is
    flagged as a possible placeholder rather than trusted;
  * pack size and unit are read out of the product name ("24 tablets", "100 مل")
    as a rule-derived hint, because the workbook has no pack columns. A hint is
    never a verified value;
  * the nine inventory columns are recognised and NOT turned into facts: the
    pipeline takes catalog data without taking stock.

Every fact carries provenance (source kind, reference, row, column, capture time,
and the source URL when the QA_Audit sheet gave one).
"""

from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.medication_names import medication_name_key
from pharmaos_api.models import CatalogBatch, CatalogBatchFact, CatalogBatchRow, User
from pharmaos_api.services.catalog_pipeline import support
from pharmaos_api.services.catalog_pipeline.types import (
    ABSENT_MARKERS,
    ENTITY_IDENTITY,
    ENTITY_PACK,
    ENTITY_PRICE,
    FACT_INVALID,
    FACT_NORMALIZED,
    INVENTORY_COLUMNS,
    MATCH_LEVEL_FROM_QA,
    QA_MATCH_LEVEL_COLUMN,
    QA_SOURCE_URL_COLUMNS,
    QA_STATUS_COLUMNS,
    STATE_FROM_QA,
    FactDraft,
    Issue,
    provenance,
)

_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_WHITESPACE = re.compile(r"\s+")
_PACK_HINT = re.compile(r"(?<!\d)(\d{1,4}(?:[.,]\d{1,2})?)\s*([^\W\d_]{1,20})", re.UNICODE)


def clean_text(value: Any) -> str | None:
    """Trim, collapse whitespace, and treat a "no value" marker as absent."""
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    raw = str(value).replace("\u200f", "").replace("\u200e", "")
    collapsed = _WHITESPACE.sub(" ", raw).strip()
    if collapsed.casefold() in ABSENT_MARKERS:
        return None
    return collapsed


def to_ascii_digits(value: str) -> str:
    return value.translate(_ARABIC_DIGITS)


def parse_price(value: Any) -> tuple[Decimal | None, Issue | None]:
    """Parse a money cell as a decimal with at most two places."""
    raw = clean_text(value)
    if raw is None:
        return None, Issue(
            code="price_missing",
            message="The row carries no selling price.",
            field="price_egp",
            severity="warning",
        )
    candidate = to_ascii_digits(raw).replace(",", ".")
    candidate = re.sub(r"[^\d.]", "", candidate)
    if candidate.count(".") > 1 or candidate in {"", "."}:
        return None, Issue(
            code="price_unreadable",
            message=f"The price cell {raw!r} is not a number.",
            field="price_egp",
        )
    try:
        amount = Decimal(candidate)
    except InvalidOperation:
        return None, Issue(
            code="price_unreadable",
            message=f"The price cell {raw!r} is not a number.",
            field="price_egp",
        )
    if amount != amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP):
        return amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), Issue(
            code="price_rounded",
            message=f"The price {raw!r} has more than two decimals and was rounded.",
            field="price_egp",
            severity="warning",
        )
    if amount == 1:
        return amount, Issue(
            code="possible_placeholder_price",
            message="A price of exactly 1 is often a placeholder; confirm it.",
            field="price_egp",
            severity="warning",
        )
    return amount, None


def extract_pack_hint(
    name: str | None,
    unit_synonyms: dict[str, str],
    count_units: set[str] | None = None,
) -> tuple[Decimal, str] | None:
    """Read "24 tablets" / "100 مل" out of a product name.

    Returns (size, canonical unit code) or None. Deliberately conservative: the
    first number immediately followed by a known unit wins, and a name with two
    different unit mentions is left alone rather than guessed.
    """
    if not name:
        return None
    candidate = to_ascii_digits(name).casefold()
    matches: list[tuple[Decimal, str]] = []
    for match in _PACK_HINT.finditer(candidate):
        amount_raw, word = match.group(1), match.group(2).strip()
        code = unit_synonyms.get(word) or unit_synonyms.get(medication_name_key(word))
        if code is None:
            continue
        try:
            amount = Decimal(amount_raw.replace(",", "."))
        except InvalidOperation:
            continue
        if amount <= 0:
            continue
        matches.append((amount, code))
    if not matches:
        return None
    # A mass or volume in the name ("500 MG") is a STRENGTH, not a pack: when a
    # count unit is present too ("20 TAB"), the count is the pack.
    counts = [match for match in matches if count_units is None or match[1] in count_units]
    if not counts:
        return None
    if len({code for _, code in counts}) > 1:
        return None
    return counts[0]


async def load_unit_synonyms(session: AsyncSession) -> dict[str, str]:
    rows = (await session.execute(text("SELECT synonym, code FROM catalog_unit_synonyms"))).all()
    return {str(synonym): str(code) for synonym, code in rows}


async def load_count_units(session: AsyncSession) -> set[str]:
    """The unit codes that count things (a tablet, a box) rather than measure them."""
    rows = (
        await session.execute(text("SELECT code FROM catalog_unit_codes WHERE kind = 'count'"))
    ).all()
    return {str(row[0]) for row in rows}


async def normalize_many(session: AsyncSession, values: list[str]) -> list[str]:
    """Fold a list of names through the DB's own normalize_arabic, in one call."""
    if not values:
        return []
    rows = (
        await session.execute(
            text(
                "SELECT normalize_arabic(v) FROM unnest(cast(:values AS text[])) "
                "WITH ORDINALITY AS t(v, ord) ORDER BY ord"
            ).bindparams(values=values)
        )
    ).all()
    return [str(row[0]) for row in rows]


def _state_for(row: dict[str, Any], field: str) -> tuple[str, str, str | None]:
    """(value_state, match_level, source_url) for one enrichment field."""
    status_column = QA_STATUS_COLUMNS.get(field)
    raw_status = clean_text(row.get(status_column)) if status_column else None
    default_state = "own" if raw_status is None else "unverified"
    state = STATE_FROM_QA.get((raw_status or "").upper(), default_state)
    raw_match = clean_text(row.get(QA_MATCH_LEVEL_COLUMN))
    match_level = MATCH_LEVEL_FROM_QA.get((raw_match or "").upper(), "rule_derived")
    url_column = QA_SOURCE_URL_COLUMNS.get(field)
    source_url = clean_text(row.get(url_column)) if url_column else None
    if state == "verified" and not source_url:
        # The workbook's own rule, kept: no source URL, no verified state.
        state = "partial"
    return state, match_level, source_url


def _facts_for_row(
    *,
    row: dict[str, Any],
    row_number: int,
    source_kind: str,
    source_ref: str | None,
    captured_at: dt.datetime,
    unit_synonyms: dict[str, str],
    count_units: set[str],
    name_key: str,
) -> tuple[list[FactDraft], list[Issue]]:
    issues: list[Issue] = []
    drafts: list[FactDraft] = []

    trade_name_en = clean_text(row.get("trade_name_en"))
    trade_name_ar = clean_text(row.get("trade_name_ar"))
    manufacturer = clean_text(row.get("manufacturer"))
    internal_code = clean_text(row.get("internal_code"))

    identity_key = "|".join(
        part
        for part in (name_key or f"row:{row_number}", medication_name_key(manufacturer or ""))
        if part
    )
    pack_hint = extract_pack_hint(trade_name_en, unit_synonyms, count_units) or extract_pack_hint(
        trade_name_ar, unit_synonyms, count_units
    )
    pack_key = (
        f"{identity_key}|{pack_hint[0]}|{pack_hint[1]}"
        if pack_hint is not None
        else f"{identity_key}|unknown"
    )

    if trade_name_en is None:
        issues.append(
            Issue(
                code="missing_trade_name",
                message="The row has no English trade name, so it cannot become a product.",
                field="trade_name_en",
            )
        )

    def add(
        entity_kind: str,
        field: str,
        value: Any,
        *,
        column: str,
        value_state: str = "own",
        match_level: str = "rule_derived",
        source_url: str | None = None,
        fact_key: str = identity_key,
        normalized_value: str | None = None,
        extra_issues: list[Issue] | None = None,
    ) -> None:
        # A low-confidence match is a candidate, never a value (the database enforces
        # this too). The text is kept in normalized_value so a reviewer still sees
        # what the file said; it just cannot become the product's data.
        if match_level in {"low", "no_match"} and value is not None:
            normalized_value = normalized_value or (
                str(value) if not isinstance(value, str) else value
            )
            value = None
            if value_state not in {"unverified", "placeholder"}:
                value_state = "unverified"
        drafts.append(
            FactDraft(
                entity_kind=entity_kind,
                field=field,
                value=value,
                fact_key=fact_key,
                source_column=column,
                value_state=value_state,
                match_level=match_level,
                normalized_value=normalized_value,
                source_url=source_url,
                issues=extra_issues or [],
            )
        )

    # --- the definition -----------------------------------------------------
    add(
        ENTITY_IDENTITY,
        "trade_name_en",
        trade_name_en,
        column="trade_name_en",
        normalized_value=name_key or None,
    )
    add(ENTITY_IDENTITY, "trade_name_ar", trade_name_ar, column="trade_name_ar")
    add(
        ENTITY_IDENTITY,
        "manufacturer",
        manufacturer,
        column="manufacturer",
        value_state="own" if manufacturer else "placeholder",
    )
    raw_manufacturer = row.get("manufacturer")
    if manufacturer is None and raw_manufacturer not in (None, ""):
        placeholder_issue = Issue(
            code="manufacturer_placeholder",
            message="The manufacturer cell says 'not identified'; stored as absent.",
            field="manufacturer",
            severity="info",
        )
        issues.append(placeholder_issue)
        for draft in drafts:
            if draft.entity_kind == ENTITY_IDENTITY and draft.field == "manufacturer":
                draft.issues = [*draft.issues, placeholder_issue]

    for field, column in (
        ("scientific_name", "scientific_name"),
        ("classification", "drug_class"),
        ("route", "route"),
    ):
        value = clean_text(row.get(column))
        state, match_level, source_url = _state_for(row, column)
        if value is None and state != "placeholder":
            state = "unverified"
        add(
            ENTITY_IDENTITY,
            field,
            value,
            column=column,
            value_state=state,
            match_level=match_level,
            source_url=source_url,
        )
        if value is not None and state == "partial" and not source_url:
            issues.append(
                Issue(
                    code="enrichment_without_source",
                    message=f"{column} was filled without a source URL; it stays partial.",
                    field=column,
                    severity="warning",
                )
            )

    # --- the barcode --------------------------------------------------------
    raw_gtin = clean_text(row.get("gtin"))
    gtin_state, gtin_match, gtin_url = _state_for(row, "gtin")
    if raw_gtin is None:
        add(
            ENTITY_PACK,
            "gtin",
            None,
            column="gtin",
            value_state="placeholder" if gtin_state == "placeholder" else "unverified",
            match_level=gtin_match,
            source_url=gtin_url,
            fact_key=pack_key,
        )
    else:
        digits = re.sub(r"\D", "", to_ascii_digits(raw_gtin))
        valid = _gtin_checksum_ok(digits)
        if not valid:
            barcode_issue = Issue(
                code="gtin_placeholder_or_invalid",
                message=(
                    f"The barcode {raw_gtin!r} is not a valid GTIN (check digit); "
                    "stored as absent."
                ),
                field="gtin",
                severity="warning",
            )
            issues.append(barcode_issue)
            add(
                ENTITY_PACK,
                "gtin",
                None,
                column="gtin",
                value_state="placeholder",
                match_level=gtin_match,
                source_url=gtin_url,
                fact_key=pack_key,
                extra_issues=[barcode_issue],
            )
        else:
            add(
                ENTITY_PACK,
                "gtin",
                digits,
                column="gtin",
                value_state=(
                    gtin_state if gtin_state in {"verified", "partial", "conflict"} else "partial"
                ),
                match_level=gtin_match,
                source_url=gtin_url,
                fact_key=pack_key,
                extra_issues=[] if gtin_state == "partial" else [],
            )
            if gtin_state != "verified":
                issues.append(
                    Issue(
                        code="barcode_not_verified",
                        message="The barcode comes from a third-party dataset and is not verified.",
                        field="gtin",
                        severity="info",
                    )
                )

    # --- the packaging identity (a hint read out of the name) ---------------
    if pack_hint is not None:
        size, unit_code = pack_hint
        add(
            ENTITY_PACK,
            "pack_size",
            str(size),
            column="trade_name_en",
            value_state="partial",
            match_level="rule_derived",
            fact_key=pack_key,
        )
        add(
            ENTITY_PACK,
            "pack_unit",
            unit_code,
            column="trade_name_en",
            value_state="partial",
            match_level="rule_derived",
            fact_key=pack_key,
        )
    else:
        issues.append(
            Issue(
                code="pack_unknown",
                message=(
                    "No pack size and unit could be read from the name; "
                    "the item is not complete."
                ),
                field="trade_name_en",
                severity="warning",
            )
        )

    # --- the money ----------------------------------------------------------
    amount, price_issue = parse_price(row.get("price_egp"))
    if price_issue is not None:
        issues.append(price_issue)
    add(
        ENTITY_PRICE,
        "selling_price",
        str(amount) if amount is not None else None,
        column="price_egp",
        value_state="own" if amount is not None else "unverified",
        match_level="rule_derived",
        fact_key=pack_key,
        extra_issues=[price_issue] if price_issue is not None else None,
    )

    # --- what this stage deliberately does not take -------------------------
    ignored = [column for column in INVENTORY_COLUMNS if row.get(column) not in (None, "")]
    if ignored:
        issues.append(
            Issue(
                code="inventory_columns_not_imported",
                message=(
                    "Stock columns were present and were not imported as stock: "
                    + ", ".join(ignored)
                ),
                severity="info",
            )
        )
    if internal_code is None:
        issues.append(
            Issue(
                code="missing_internal_code",
                message="The row has no source key; a later pass cannot match it.",
                field="internal_code",
                severity="warning",
            )
        )
    return drafts, issues


def _gtin_checksum_ok(digits: str) -> bool:
    if not digits or len(digits) not in (8, 12, 13, 14):
        return False
    total = 0
    for index, char in enumerate(reversed(digits[:-1])):
        total += int(char) * (3 if index % 2 == 0 else 1)
    return (10 - total % 10) % 10 == int(digits[-1])


async def stage_normalize(
    session: AsyncSession, *, actor: User | None, batch: CatalogBatch, commit: bool = True
) -> dict[str, int]:
    """Parse every staged row into facts. Idempotent only in the sense that the
    stage refuses to run twice: a second normalize on a normalized batch is an
    error, not a silent re-parse."""
    support.require_status(batch, "staged")
    rows = list(
        (
            await session.execute(
                select(CatalogBatchRow)
                .where(CatalogBatchRow.batch_id == batch.id)
                .order_by(CatalogBatchRow.row_number)
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        from pharmaos_api.errors import ApiError, ErrorCode

        raise ApiError(ErrorCode.CATALOG_BATCH_STAGE, 409, message="The batch has no rows.")

    unit_synonyms = await load_unit_synonyms(session)
    count_units = await load_count_units(session)
    captured_at = dt.datetime.now(dt.UTC)
    names = [clean_text(row.raw_payload.get("trade_name_en")) or "" for row in rows]
    folded = await normalize_many(session, names)

    fact_total = 0
    issue_total = 0
    rejected_rows = 0
    for row, folded_name in zip(rows, folded, strict=True):
        name_key = medication_name_key(folded_name) if folded_name else ""
        drafts, row_issues = _facts_for_row(
            row=dict(row.raw_payload),
            row_number=row.row_number,
            source_kind=batch.source_kind,
            source_ref=batch.source_ref,
            captured_at=captured_at,
            unit_synonyms=unit_synonyms,
            count_units=count_units,
            name_key=name_key,
        )
        fatal = any(issue.code == "missing_trade_name" for issue in row_issues)
        if fatal:
            rejected_rows += 1
            row.status = "rejected"
        else:
            row.status = "normalized"
        row.issues = [issue.as_dict() for issue in row_issues]
        issue_total += len(row_issues)

        for draft in drafts:
            fact_issues = [issue.as_dict() for issue in draft.issues]
            session.add(
                CatalogBatchFact(
                    batch_id=batch.id,
                    row_id=row.id,
                    entity_kind=draft.entity_kind,
                    fact_key=draft.fact_key,
                    field=draft.field,
                    value_json=None if draft.value is None else draft.value,
                    normalized_value=draft.normalized_value,
                    provenance=provenance(
                        source_kind=batch.source_kind,
                        source_ref=batch.source_ref,
                        source_row=row.row_number,
                        source_column=draft.source_column,
                        captured_at=captured_at,
                        source_url=draft.source_url,
                        internal_code=clean_text(row.raw_payload.get("internal_code")),
                    ),
                    status=FACT_INVALID if fatal else FACT_NORMALIZED,
                    value_state=(
                        "placeholder"
                        if draft.value is None and draft.value_state == "placeholder"
                        else ("unverified" if fatal else draft.value_state)
                    ),
                    match_level=draft.match_level,
                    issues=fact_issues,
                    created_by=actor.id if actor is not None else None,
                    updated_by=actor.id if actor is not None else None,
                )
            )
            fact_total += 1
    await session.flush()

    batch.fact_count = fact_total
    batch.issue_count = issue_total
    await support.advance(
        session,
        batch=batch,
        actor=actor,
        to_status="normalized",
        detail={
            "rows": len(rows),
            "rejected_rows": rejected_rows,
            "facts": fact_total,
            "issues": issue_total,
        },
    )
    if commit:
        await session.commit()
    return {
        "rows": len(rows),
        "rejected_rows": rejected_rows,
        "facts": fact_total,
        "issues": issue_total,
    }
