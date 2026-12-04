-- 20261204000300_invoice_idempotency_key.sql
-- F-004: a client may send an Idempotency-Key with POST /pos/sale. A retry after a
-- timeout / lost response then returns the ORIGINAL invoice instead of selling twice.
-- Unique per (branch, cashier, key); NULL (no key) is unconstrained, so existing rows
-- and clients that send no key are unaffected.

ALTER TABLE invoices
    ADD COLUMN idempotency_key VARCHAR(80);

CREATE UNIQUE INDEX uq_invoices_idempotency_key
    ON invoices (branch_id, created_by, idempotency_key)
    WHERE idempotency_key IS NOT NULL;
