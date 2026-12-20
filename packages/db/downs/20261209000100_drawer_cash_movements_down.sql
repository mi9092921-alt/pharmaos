-- 20261209000100_drawer_cash_movements_down.sql
-- Drops the drawer cash in/out ledger. DESTRUCTIVE: every pay-in/pay-out record
-- is LOST, and the expected cash of already-closed sessions (frozen on the row)
-- will no longer be explainable from the data. Export first if that matters.

DROP TABLE IF EXISTS cash_movements;
