-- down for 20261208000300_ledger_subtotal_invariant.sql
DROP TRIGGER IF EXISTS trg_invoices_subtotal_check ON invoices;
DROP TRIGGER IF EXISTS trg_invoice_items_subtotal_check ON invoice_items;
DROP TRIGGER IF EXISTS trg_returns_subtotal_check ON returns;
DROP TRIGGER IF EXISTS trg_return_items_subtotal_check ON return_items;
DROP FUNCTION IF EXISTS ledger_subtotal_mismatches();
DROP FUNCTION IF EXISTS trg_invoices_subtotal();
DROP FUNCTION IF EXISTS trg_invoice_items_subtotal();
DROP FUNCTION IF EXISTS trg_returns_subtotal();
DROP FUNCTION IF EXISTS trg_return_items_subtotal();
DROP FUNCTION IF EXISTS check_invoice_subtotal(UUID);
DROP FUNCTION IF EXISTS check_return_subtotal(UUID);
