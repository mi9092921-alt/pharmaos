-- 20261208000500_customer_credit_ledger_down.sql
-- Removes the receivables ledger. DESTRUCTIVE: every credit sale / collection
-- entry and the credit_limit values are LOST, and 'credit' / collection payment
-- rows are deleted so the older constraints can be restored. Only run this on a
-- database that never used credit sales (or after exporting the ledger).

DELETE FROM payments WHERE method = 'credit' OR ledger_entry_id IS NOT NULL;
DROP INDEX IF EXISTS idx_payments_ledger_entry;
ALTER TABLE payments DROP CONSTRAINT IF EXISTS chk_payment_source;
ALTER TABLE payments ADD CONSTRAINT chk_payment_source
    CHECK (invoice_id IS NOT NULL OR return_id IS NOT NULL);
ALTER TABLE payments DROP CONSTRAINT IF EXISTS chk_payment_method;
ALTER TABLE payments ADD CONSTRAINT chk_payment_method
    CHECK (method IN ('cash', 'card', 'store_credit'));
ALTER TABLE payments DROP COLUMN IF EXISTS ledger_entry_id;

DROP TRIGGER IF EXISTS trg_ledger_immutable ON customer_ledger_entries;
DROP FUNCTION IF EXISTS forbid_ledger_mutation();
DROP TABLE IF EXISTS customer_ledger_entries;

ALTER TABLE customers DROP CONSTRAINT IF EXISTS chk_customers_credit_limit;
ALTER TABLE customers DROP COLUMN IF EXISTS credit_limit;
