-- 20261204000200_po_item_unit_cost_precision_down.sql
-- Back to 2 decimals. NOT lossless: sub-cent unit costs are ROUNDED by the cast
-- (e.g. 1.7857 -> 1.79). Restore from backup if exact values must survive.

ALTER TABLE purchase_items
    ALTER COLUMN unit_cost TYPE DECIMAL(12, 2);
