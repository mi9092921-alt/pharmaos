-- 20261208000600_customer_store_credit_down.sql
-- Removes the store-credit ledger. DESTRUCTIVE: all issued/spent store credit
-- is LOST (customers' balances disappear). store_credit payment rows are kept
-- (they are plain money-ledger rows). Export balances first if any were issued.

DROP TRIGGER IF EXISTS trg_store_credit_immutable ON customer_store_credit_entries;
DROP TABLE IF EXISTS customer_store_credit_entries;
