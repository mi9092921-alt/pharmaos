-- 20261208000700_discount_approval_down.sql
-- Drops discount approvals and the invoice discount-audit columns. DESTRUCTIVE
-- for the audit trail: who approved which discount is LOST (the amounts stay in
-- invoices.discount_amount). Export first if the trail matters.

DROP TABLE IF EXISTS discount_approvals;
ALTER TABLE invoices DROP CONSTRAINT IF EXISTS chk_invoices_manual_discount;
ALTER TABLE invoices DROP COLUMN IF EXISTS discount_approved_by;
ALTER TABLE invoices DROP COLUMN IF EXISTS manual_discount_percent;
