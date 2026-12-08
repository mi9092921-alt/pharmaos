-- 20261207000100_sale_line_unit_cost_snapshot_down.sql
-- Drops the per-line cost snapshot. After this, COGS is read from the batch's
-- CURRENT purchase_price again (the pre-snapshot behaviour).

ALTER TABLE return_items  DROP CONSTRAINT IF EXISTS chk_return_items_unit_cost_nonneg;
ALTER TABLE invoice_items DROP CONSTRAINT IF EXISTS chk_invoice_items_unit_cost_nonneg;
ALTER TABLE return_items  DROP COLUMN IF EXISTS unit_cost;
ALTER TABLE invoice_items DROP COLUMN IF EXISTS unit_cost;
