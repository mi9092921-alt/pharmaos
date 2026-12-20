-- 20261210000300_parked_sales_down.sql
-- Removes the parked-sales table. DESTRUCTIVE: every held cart that has not been
-- rung up yet is LOST (a resumed/cancelled row is only history). Parked carts
-- carry no money and no stock — nothing else in the schema depends on them.

DROP TABLE IF EXISTS parked_sales;
