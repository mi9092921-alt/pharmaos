"""G: money in the cost path is 4 decimals end to end; imports REJECT, never round."""

from decimal import Decimal

import pytest
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.routers.purchases import PurchaseLineIn
from pharmaos_api.services.catalog_io_service import MAX_IMPORT_PRICE, _parse_price


def test_import_purchase_price_accepts_up_to_four_decimals() -> None:
    assert _parse_price("1.7857", places=4) == Decimal("1.7857")
    assert _parse_price("25", places=4) == Decimal("25.0000")


@pytest.mark.parametrize("raw", ["1.78571", "-1", "abc", "NaN", "Infinity", "1000000.01"])
def test_import_purchase_price_rejects_instead_of_rounding(raw: str) -> None:
    assert _parse_price(raw, places=4) is None


def test_import_selling_price_is_two_decimals_and_bounded() -> None:
    assert _parse_price("12.50") == Decimal("12.50")
    assert _parse_price("12.505") is None  # would have been silently rounded before
    assert _parse_price(str(MAX_IMPORT_PRICE)) == MAX_IMPORT_PRICE
    assert _parse_price("1000001") is None


def test_po_line_unit_cost_validation() -> None:
    ok = PurchaseLineIn(
        medication_id="00000000-0000-0000-0000-000000000001",
        packaging_id="00000000-0000-0000-0000-000000000002",
        qty_ordered=Decimal(3),
        unit_cost=Decimal("1.7857"),
    )
    assert ok.unit_cost == Decimal("1.7857")
    with pytest.raises(ValidationError):
        PurchaseLineIn(
            medication_id="00000000-0000-0000-0000-000000000001",
            packaging_id="00000000-0000-0000-0000-000000000002",
            qty_ordered=Decimal(3),
            unit_cost=Decimal("1.78571"),
        )


async def test_db_columns_keep_four_decimals(db_session: AsyncSession) -> None:
    rows = (
        await db_session.execute(
            text(
                "SELECT table_name, numeric_scale FROM information_schema.columns "
                "WHERE (table_name, column_name) IN "
                "(('purchase_items','unit_cost'), ('medication_batches','purchase_price'))"
            )
        )
    ).all()
    assert {(r[0], r[1]) for r in rows} == {("purchase_items", 4), ("medication_batches", 4)}
