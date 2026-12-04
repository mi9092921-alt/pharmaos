-- 20261204000200_po_item_unit_cost_precision.sql
-- Purchase-order line unit_cost keeps 4 decimals, like medication_batches.purchase_price
-- (20261202000100). Receiving a PO divides unit_cost by the packaging factor to get the
-- per-smallest-unit batch price (4 dp); a 2-dp unit_cost silently lost precision before the
-- batch was ever created, and shortage-to-PO read the 4-dp batch price into a 2-dp column.
-- Widening DECIMAL(12,2) -> NUMERIC(14,4) is lossless for every stored value.
-- Line totals / PO subtotal / tax / total stay at 2 decimals (rounded once, per line).

ALTER TABLE purchase_items
    ALTER COLUMN unit_cost TYPE NUMERIC(14, 4);
