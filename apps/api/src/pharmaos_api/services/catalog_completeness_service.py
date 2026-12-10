"""Completeness — four separate answers per item, and one number per branch.

"25,000 items imported" says nothing about whether a pharmacist can sell them. An
item is complete for a purpose, not in general, so this module answers four
questions separately:

  identity    is the definition there (names, scientific name, manufacturer,
              country, classification, form, strength, an ingredient with a strength)?
  packaging   does every sellable level have a pack identity with a conversion?
  barcode     does every sellable level have a barcode or a valid GTIN?
  price       does every sellable level have an open price that somebody verified?

The `*_verified` columns answer a harder question: is a human-backed source behind
the values, rather than a third-party dataset? A partial value makes that false.

The branch number is deliberately not an average of everything: the dashboard
reports each axis over the items the branch actually stocks, plus one headline
number, `overall_pct`, defined as the mean of the four axis percentages. A shop
that has every name and no barcode sees 100% identity and 0% barcode, which is the
truth the single number must not hide.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

AXES: tuple[str, ...] = ("identity", "packaging", "barcode", "price")


def _pct(part: int, whole: int) -> float:
    if whole <= 0:
        return 0.0
    return round(100.0 * part / whole, 1)


def _row_to_dict(row: Any) -> dict[str, Any]:
    return {
        "medication_id": str(row[0]),
        "trade_name": row[1],
        "sellable_levels": int(row[2] or 0),
        "identity_complete": bool(row[3]),
        "packaging_complete": bool(row[4]),
        "barcode_complete": bool(row[5]),
        "price_complete": bool(row[6]),
        "identity_verified": bool(row[7]),
        "packaging_verified": bool(row[8]),
        "barcode_verified": bool(row[9]),
        "price_verified": bool(row[10]),
    }


# Two whole statements, not one template: the hardening guard forbids building a
# text() argument with .format(), and a `{where}` slot is exactly that shape. The
# duplicated SELECT line buys an argument that is a literal at the call site.
_ITEM_SELECT = """
SELECT medication_id, trade_name, sellable_levels,
       identity_complete, packaging_complete, barcode_complete, price_complete,
       identity_verified, packaging_verified, barcode_verified, price_verified
FROM catalog_item_completeness
"""

_ITEM_SQL_ONE = _ITEM_SELECT + "WHERE medication_id = :medication_id"

_ITEM_SQL_ALL = _ITEM_SELECT + "ORDER BY trade_name\nLIMIT :limit OFFSET :offset"


async def item_completeness(
    session: AsyncSession, *, medication_id: uuid.UUID
) -> dict[str, Any] | None:
    row = (
        await session.execute(text(_ITEM_SQL_ONE).bindparams(medication_id=medication_id))
    ).first()
    return _row_to_dict(row) if row is not None else None


async def branch_dashboard(
    session: AsyncSession, *, branch_id: uuid.UUID, limit: int = 0
) -> dict[str, Any]:
    """Completeness over the items the branch stocks.

    `limit` > 0 also returns that many worst-first item rows, which is what a
    manager needs to fix something rather than admire a percentage.
    """
    counts = (await session.execute(text("""
                SELECT COUNT(*),
                       COUNT(*) FILTER (WHERE c.identity_complete),
                       COUNT(*) FILTER (WHERE c.packaging_complete),
                       COUNT(*) FILTER (WHERE c.barcode_complete),
                       COUNT(*) FILTER (WHERE c.price_complete),
                       COUNT(*) FILTER (WHERE c.identity_verified),
                       COUNT(*) FILTER (WHERE c.packaging_verified),
                       COUNT(*) FILTER (WHERE c.barcode_verified),
                       COUNT(*) FILTER (WHERE c.price_verified),
                       COUNT(*) FILTER (
                           WHERE c.identity_complete AND c.packaging_complete
                             AND c.barcode_complete AND c.price_complete
                       )
                FROM catalog_item_completeness c
                JOIN branch_inventory bi
                  ON bi.medication_id = c.medication_id
                 AND bi.branch_id = :branch_id
                 AND NOT bi.is_deleted
                """).bindparams(branch_id=branch_id))).one()

    total = int(counts[0])
    complete = {
        "identity": int(counts[1]),
        "packaging": int(counts[2]),
        "barcode": int(counts[3]),
        "price": int(counts[4]),
    }
    verified = {
        "identity": int(counts[5]),
        "packaging": int(counts[6]),
        "barcode": int(counts[7]),
        "price": int(counts[8]),
    }
    fully_complete = int(counts[9])
    axis_pct = {axis: _pct(complete[axis], total) for axis in AXES}
    overall = round(sum(axis_pct.values()) / len(AXES), 1) if total else 0.0

    worst: list[dict[str, Any]] = []
    if limit > 0 and total:
        rows = (await session.execute(text("""
                    SELECT c.medication_id, c.trade_name, c.sellable_levels,
                           c.identity_complete, c.packaging_complete,
                           c.barcode_complete, c.price_complete,
                           c.identity_verified, c.packaging_verified,
                           c.barcode_verified, c.price_verified
                    FROM catalog_item_completeness c
                    JOIN branch_inventory bi
                      ON bi.medication_id = c.medication_id
                     AND bi.branch_id = :branch_id
                     AND NOT bi.is_deleted
                    ORDER BY (c.identity_complete::int + c.packaging_complete::int
                              + c.barcode_complete::int + c.price_complete::int) ASC,
                             c.trade_name
                    LIMIT :limit
                    """).bindparams(branch_id=branch_id, limit=limit))).all()
        worst = [_row_to_dict(row) for row in rows]

    return {
        "branch_id": str(branch_id),
        "items_total": total,
        "items_fully_complete": fully_complete,
        "fully_complete_pct": _pct(fully_complete, total),
        "axes": {
            axis: {
                "complete": complete[axis],
                "verified": verified[axis],
                "complete_pct": axis_pct[axis],
                "verified_pct": _pct(verified[axis], total),
            }
            for axis in AXES
        },
        "overall_pct": overall,
        "worst_items": worst,
    }


async def item_rows(
    session: AsyncSession, *, limit: int = 50, offset: int = 0
) -> list[dict[str, Any]]:
    rows = (await session.execute(text(_ITEM_SQL_ALL).bindparams(limit=limit, offset=offset))).all()
    return [_row_to_dict(row) for row in rows]


def mean_price(values: list[Decimal]) -> Decimal:
    """Kept tiny and typed: the dashboard never averages money in the UI."""
    if not values:
        return Decimal("0")
    return sum(values, Decimal("0")) / Decimal(len(values))
