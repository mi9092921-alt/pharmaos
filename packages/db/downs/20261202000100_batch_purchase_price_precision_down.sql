-- 20261202000100_batch_purchase_price_precision_down.sql
-- Back to 2 decimals. NOT lossless: sub-cent unit prices are ROUNDED by the cast
-- (e.g. 1.7857 -> 1.79). Restore from backup if exact values must survive.

ALTER TABLE medication_batches
    ALTER COLUMN purchase_price TYPE DECIMAL(12, 2);
