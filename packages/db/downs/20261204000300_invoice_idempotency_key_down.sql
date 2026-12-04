-- 20261204000300_invoice_idempotency_key_down.sql
-- Drops the retry-protection key. Invoices are untouched; only the stored keys are lost.

DROP INDEX IF EXISTS uq_invoices_idempotency_key;
ALTER TABLE invoices DROP COLUMN IF EXISTS idempotency_key;
