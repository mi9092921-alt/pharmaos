"""Coverage: what each product has, what it lacks, and how much of the catalog can
be sold today.

The catalog says "24,949 products". That number is true and useless on its own: a
product with no Arabic name cannot be found at the counter, one with no barcode
cannot be scanned, and one with no price cannot be sold at all. This module answers
those questions per product and then once for the whole catalog, from one view
(catalog_item_coverage) so a screen and a report cannot disagree.

The five things a pharmacist is told about, each either present or missing:

  identity    the definition: both names, scientific name, manufacturer (the
              licence holder), classification, dosage form, strength, country
  ingredient  an active ingredient is recorded
  barcode     a REAL barcode: the till's own scan table, or a GTIN on a pack. The
              import stores a placeholder as absence, so a placeholder never counts
  price       a sellable pack carries a price the till would charge
  packaging   there is a sellable pack at all

`saleable` is the one number that combines them, and it is deliberately narrow: a
sellable pack with a positive price is exactly what the POS needs. An item that is
missing its Arabic name is still saleable, and telling the pharmacist otherwise
would push him to fix the wrong thing first.

Missing gaps are stable CODES ('identity.trade_name_ar', 'barcode', ...), never
sentences: the API layer carries no Arabic or English prose (CLAUDE.md), and the
screen translates them. That also makes the gaps countable, which is what the
catalog-level summary is.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.errors import ApiError, ErrorCode

#: The axes a screen shows, in the order it shows them.
AXES: tuple[str, ...] = ("identity", "ingredient", "barcode", "price", "packaging")

#: Every gap code the view can report, grouped by the axis it belongs to. Kept here
#: (and asserted against the view in the tests) so a screen can label the axis of a
#: code it does not recognise instead of printing the raw identifier.
GAP_CODES: dict[str, tuple[str, ...]] = {
    "identity": (
        "identity.trade_name_en",
        "identity.trade_name_ar",
        "identity.scientific_name",
        "identity.manufacturer",
        "identity.classification",
        "identity.dosage_form",
        "identity.strength",
        "identity.country_code",
    ),
    "ingredient": ("ingredient",),
    "barcode": ("barcode",),
    "price": ("price",),
    "packaging": ("packaging",),
}

_ITEM_COLUMNS = (
    "medication_id, trade_name, trade_name_ar, sellable_levels, identity_present, "
    "ingredient_present, barcode_present, price_present, packaging_present, saleable, missing"
)
_ITEM_FIELDS = tuple(column.strip() for column in _ITEM_COLUMNS.split(","))


def _pct(part: int, whole: int) -> float:
    if whole <= 0:
        return 0.0
    return round(100.0 * part / whole, 1)


def _item_out(row: Any) -> dict[str, Any]:
    item: dict[str, Any] = {field: getattr(row, field, None) for field in _ITEM_FIELDS}
    item["medication_id"] = str(item["medication_id"])
    missing = list(item.get("missing") or [])
    item["missing"] = missing
    item["missing_axes"] = sorted({code.split(".", 1)[0] for code in missing})
    return item


async def summary(session: AsyncSession) -> dict[str, Any]:
    """The catalog in one screen: how many products, how many sellable, what is missing."""
    totals = (
        await session.execute(
            text(
                "SELECT count(*),"
                " count(*) FILTER (WHERE saleable),"
                " count(*) FILTER (WHERE NOT saleable),"
                " count(*) FILTER (WHERE identity_present),"
                " count(*) FILTER (WHERE ingredient_present),"
                " count(*) FILTER (WHERE barcode_present),"
                " count(*) FILTER (WHERE price_present),"
                " count(*) FILTER (WHERE packaging_present)"
                " FROM catalog_item_coverage"
            )
        )
    ).one()
    products = int(totals[0])
    saleable = int(totals[1])
    present = {
        "identity": int(totals[3]),
        "ingredient": int(totals[4]),
        "barcode": int(totals[5]),
        "price": int(totals[6]),
        "packaging": int(totals[7]),
    }
    gaps = [
        {
            "code": str(code),
            "axis": str(code).split(".", 1)[0],
            "products": int(count),
            "pct": _pct(int(count), products),
        }
        for code, count in (
            await session.execute(
                text(
                    "SELECT code, count(*) FROM catalog_item_coverage,"
                    " unnest(missing) AS code GROUP BY code ORDER BY 2 DESC, 1"
                )
            )
        ).all()
    ]
    return {
        "products": products,
        "saleable": saleable,
        "not_saleable": products - saleable,
        "saleable_pct": _pct(saleable, products),
        "axes": {
            axis: {
                "present": present[axis],
                "missing": products - present[axis],
                "present_pct": _pct(present[axis], products),
            }
            for axis in AXES
        },
        "gaps": gaps,
    }


async def items(
    session: AsyncSession,
    *,
    missing: str | None = None,
    saleable: bool | None = None,
    search: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    """Products, worst first: the ones that cannot be sold lead, then by name.

    `missing` narrows to one gap code (the "show me everything with no barcode"
    question), `saleable` to one side of the headline number.
    """
    where = ["TRUE"]
    params: dict[str, Any] = {"limit": limit, "offset": offset}
    if missing:
        known = {code for codes in GAP_CODES.values() for code in codes}
        if missing not in known:
            raise ApiError(
                ErrorCode.VALIDATION_FAILED,
                422,
                message="Unknown gap code.",
                details={"code": missing, "known_codes": sorted(known)},
            )
        where.append(":missing = ANY(missing)")
        params["missing"] = missing
    if saleable is not None:
        where.append("saleable = :saleable")
        params["saleable"] = saleable
    if search:
        where.append("(trade_name ILIKE :search OR trade_name_ar ILIKE :search)")
        params["search"] = f"%{search}%"
    clause = " AND ".join(where)

    rows = (
        await session.execute(
            text(
                f"SELECT {_ITEM_COLUMNS} FROM catalog_item_coverage"  # noqa: S608 - literal columns
                f" WHERE {clause}"
                " ORDER BY saleable, array_length(missing, 1) DESC NULLS LAST, trade_name"
                " LIMIT :limit OFFSET :offset"
            ).bindparams(**params)
        )
    ).all()
    total = (
        await session.execute(
            text(
                "SELECT count(*) FROM catalog_item_coverage"  # noqa: S608 - literal clause
                f" WHERE {clause}"
            ).bindparams(
                **{key: value for key, value in params.items() if key not in {"limit", "offset"}}
            )
        )
    ).scalar_one()
    return {"items": [_item_out(row) for row in rows], "total": int(total)}


async def item(session: AsyncSession, *, medication_id: uuid.UUID) -> dict[str, Any]:
    row = (
        await session.execute(
            text(
                f"SELECT {_ITEM_COLUMNS} FROM catalog_item_coverage"  # noqa: S608 - literal columns
                " WHERE medication_id = :medication_id"
            ).bindparams(medication_id=medication_id)
        )
    ).first()
    if row is None:
        raise ApiError(ErrorCode.NOT_FOUND, 404, message="No coverage row for this product.")
    return _item_out(row)
