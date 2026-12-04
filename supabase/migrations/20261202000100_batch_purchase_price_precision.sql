-- 20261202000100_batch_purchase_price_precision.sql
-- Unit purchase price of a batch (price of the SMALLEST unit) keeps 4 decimals.
-- A 25.00 box of 14 strips is 1.7857 per strip; storing 1.79 skewed COGS and
-- stock valuation for cheap, high-count units (error up to 0.005 per unit).
-- Widening DECIMAL(12,2) -> NUMERIC(14,4) is lossless for every stored value.
-- Money TOTALS (invoices, returns, refunds) stay at 2 decimals; only this
-- per-unit cost basis gains precision.

ALTER TABLE medication_batches
    ALTER COLUMN purchase_price TYPE NUMERIC(14, 4);
