"""Shared vocabulary for the catalog batch pipeline.

The column names are not invented here: they are the contract of the inventory
workbook the pharmacy actually produced (Inventory_Import sheet, 18 columns, plus
the QA_Audit sheet that carries a status, a source and a match level per enriched
field). Keeping the names in one place means the parser, the review ledger and the
documentation cannot drift apart.

Three groups matter, and the split is the point:

  SOURCE_COLUMNS      what the workbook has
  ENRICHMENT_COLUMNS  the four fields the QA_Audit sheet tracks per row
  INVENTORY_COLUMNS   stock columns that are NOT catalog facts. The pipeline
                      records them as ignored; it never turns them into batches,
                      because a demo quantity in a spreadsheet is not stock.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from dataclasses import field as dc_field
from typing import Any

SOURCE_COLUMNS: tuple[str, ...] = (
    "internal_code",
    "trade_name_en",
    "trade_name_ar",
    "scientific_name",
    "manufacturer",
    "drug_class",
    "route",
    "gtin",
    "price_egp",
    "branch",
    "batch_number",
    "expiry_date",
    "quantity",
    "purchase_price",
    "reorder_point",
    "min_stock_level",
    "max_stock_level",
    "shelf_location",
)

ENRICHMENT_COLUMNS: tuple[str, ...] = ("scientific_name", "drug_class", "route", "gtin")

#: Columns of the same workbook that describe STOCK, not the product. They are
#: accepted (so the file imports without editing) and deliberately not applied.
INVENTORY_COLUMNS: tuple[str, ...] = (
    "branch",
    "batch_number",
    "expiry_date",
    "quantity",
    "purchase_price",
    "reorder_point",
    "min_stock_level",
    "max_stock_level",
    "shelf_location",
)

#: QA_Audit companion columns, when the file carries them.
QA_STATUS_COLUMNS: dict[str, str] = {
    "scientific_name": "scientific_name_status",
    "drug_class": "drug_class_status",
    "route": "route_status",
    "gtin": "gtin_status",
}
QA_SOURCE_URL_COLUMNS: dict[str, str] = {
    "scientific_name": "scientific_source_url",
    "drug_class": "scientific_source_url",
    "route": "scientific_source_url",
    "gtin": "barcode_source_url",
}
QA_MATCH_LEVEL_COLUMN = "match_level"

#: The workbook's per-field status vocabulary -> the value state we store.
STATE_FROM_QA: dict[str, str] = {
    "VERIFIED": "verified",
    "PARTIAL": "partial",
    "UNVERIFIED": "unverified",
    "UNVERIFIED_PLACEHOLDER": "placeholder",
    "CONFLICT": "conflict",
}

#: The workbook's match levels -> ours. A level we do not know becomes "low",
#: which the schema already refuses to treat as a value.
MATCH_LEVEL_FROM_QA: dict[str, str] = {
    "EXACT": "exact",
    "STRONG": "strong",
    "BRAND_STRENGTH": "brand_strength",
    "BRAND_BILINGUAL": "brand_bilingual",
    "BRAND_EN": "brand_en",
    "BRAND_FUZZY": "brand_fuzzy",
    "GENERIC_NAME": "generic_name",
    "D2_EXACT": "d2_exact",
    "LOW": "low",
    "NO_MATCH": "no_match",
}

#: The values a spreadsheet uses to mean "there is nothing here". They are stored
#: as ABSENT (JSON null with the placeholder state), never as text: a manufacturer
#: called "غير معرفة" is not a manufacturer.
ABSENT_MARKERS: frozenset[str] = frozenset(
    {
        "",
        "-",
        "--",
        "n/a",
        "na",
        "none",
        "null",
        "unknown",
        "غير معرفة",
        "غير معروف",
        "غير محدد",
    }
)

STAGE_SOURCE = "source"
STAGE_NORMALIZE = "normalize"
STAGE_DEDUPE = "dedupe"
STAGE_VALIDATE = "validate"
STAGE_REVIEW = "review"
STAGE_APPROVE = "approve"
STAGE_RELEASE = "release"
STAGE_ROLLBACK = "rollback"

ENTITY_IDENTITY = "product_identity"
ENTITY_INGREDIENT = "active_ingredient"
ENTITY_PACK = "pack_identity"
ENTITY_PRICE = "price"

#: Fact status values (mirror of chk_catalog_facts_status).
FACT_STAGED = "staged"
FACT_NORMALIZED = "normalized"
FACT_DUPLICATE = "duplicate"
FACT_INVALID = "invalid"
#: The cell carried no value (empty, a placeholder, or a name the workbook marks as
#: unknown). It is not a value to review and it is not an error: it is absence.
FACT_ABSENT = "absent"
FACT_READY = "ready"
FACT_REJECTED = "rejected"
FACT_APPROVED = "approved"
FACT_APPLIED = "applied"
FACT_ROLLED_BACK = "rolled_back"

REVIEWABLE_STATUSES = frozenset({FACT_READY, FACT_NORMALIZED})


@dataclass(frozen=True)
class Issue:
    """One problem with one row or one fact, named so a reviewer can act on it."""

    code: str
    message: str
    field: str | None = None
    severity: str = "error"  # error | warning | info

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "field": self.field,
            "severity": self.severity,
        }


@dataclass
class FactDraft:
    """A fact before it is written: what was imported, and where from."""

    entity_kind: str
    field: str
    value: Any
    fact_key: str
    source_column: str
    value_state: str = "unverified"
    match_level: str = "no_match"
    normalized_value: str | None = None
    source_url: str | None = None
    issues: list[Issue] = dc_field(default_factory=list)


@dataclass(frozen=True)
class ReviewDecision:
    """A reviewer's verdict on one fact."""

    fact_id: Any
    decision: str  # accept_verified | accept_partial | reject
    reason: str | None = None


def provenance(
    *,
    source_kind: str,
    source_ref: str | None,
    source_row: int,
    source_column: str,
    captured_at: dt.datetime,
    source_url: str | None = None,
    internal_code: str | None = None,
) -> dict[str, Any]:
    """The provenance block every fact carries (four keys are NOT NULL in SQL)."""
    data: dict[str, Any] = {
        "source_kind": source_kind,
        "source_ref": source_ref,
        "source_row": source_row,
        "source_column": source_column,
        "captured_at": captured_at.isoformat(),
    }
    if source_url:
        data["source_url"] = source_url
    if internal_code:
        # The source system's own key for the row (the workbook's internal_code):
        # a later pass matches on it instead of on a name.
        data["internal_code"] = internal_code
    return data


#: A batch's source kind (where the rows came from) and a field's provenance
#: source kind (what the value rests on) are different vocabularies: a file import
#: yields "import" provenance, a seeded batch yields "backfill". One map keeps them
#: from drifting apart.
PROVENANCE_SOURCE: dict[str, str] = {
    "file": "import",
    "manual": "manual",
    "provider": "provider",
    "seed": "backfill",
}


def provenance_source(batch_source_kind: str) -> str:
    """The provenance vocabulary for a batch source kind."""
    return PROVENANCE_SOURCE.get(batch_source_kind, "import")
