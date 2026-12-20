-- 20261210000500_parked_resumed_by_down.sql
-- Drops the claimant column. The carts themselves are untouched: the claim is
-- still recoverable from resumed_at + the audit trail (parked_sale.resumed).

ALTER TABLE parked_sales
    DROP COLUMN IF EXISTS resumed_by;
