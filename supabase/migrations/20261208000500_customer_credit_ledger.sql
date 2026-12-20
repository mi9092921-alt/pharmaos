-- 20261208000500_customer_credit_ledger.sql
-- WAVE 2 (D-03 / B-12): credit sales ("آجل") and a customer receivables ledger.
--
-- * customers.credit_limit: NULL = the customer may NOT buy on credit (default,
--   so no existing customer silently gains credit); >= 0 = ceiling for the
--   outstanding balance.
-- * customer_ledger_entries: signed, append-only sub-ledger of what a customer
--   owes. + credit_sale (debt created by a sale), - collection (customer paid
--   money in), - return_relief (a return cancelled debt instead of paying cash).
--   Balance = SUM(amount). It is a customer sub-ledger, not a general ledger.
-- * payments: method 'credit' = the part of a sale left on account (a tender
--   line like cash/card, so invoice totals still reconcile); a collection also
--   books its money (cash|card) in payments via ledger_entry_id so the drawer
--   and Z-report see it.

ALTER TABLE customers
    ADD COLUMN IF NOT EXISTS credit_limit DECIMAL(12,2);
ALTER TABLE customers
    ADD CONSTRAINT chk_customers_credit_limit CHECK (credit_limit IS NULL OR credit_limit >= 0);

CREATE TABLE customer_ledger_entries (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    branch_id       UUID NOT NULL REFERENCES branches(id),
    customer_id     UUID NOT NULL REFERENCES customers(id),
    entry_type      VARCHAR(20) NOT NULL,
    amount          DECIMAL(12,2) NOT NULL,        -- signed: + debt, - relief/collection
    invoice_id      UUID REFERENCES invoices(id),  -- the credit sale (credit_sale / return_relief)
    return_id       UUID REFERENCES returns(id),   -- return_relief
    cash_session_id UUID REFERENCES cash_sessions(id),
    method          VARCHAR(20),                   -- collection: cash | card
    note            VARCHAR(200),

    is_deleted      BOOLEAN NOT NULL DEFAULT FALSE,
    sync_version    BIGINT NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by      UUID REFERENCES users(id),
    updated_by      UUID REFERENCES users(id),

    CONSTRAINT chk_ledger_entry_type CHECK (entry_type IN ('credit_sale', 'collection', 'return_relief')),
    CONSTRAINT chk_ledger_entry_sign CHECK (
        (entry_type = 'credit_sale' AND amount > 0)
        OR (entry_type IN ('collection', 'return_relief') AND amount < 0)
    ),
    CONSTRAINT chk_ledger_entry_source CHECK (
        (entry_type = 'credit_sale' AND invoice_id IS NOT NULL)
        OR (entry_type = 'return_relief' AND invoice_id IS NOT NULL AND return_id IS NOT NULL)
        OR (entry_type = 'collection' AND method IN ('cash', 'card'))
    )
);
CREATE INDEX idx_ledger_customer ON customer_ledger_entries(customer_id, created_at DESC);
CREATE INDEX idx_ledger_invoice ON customer_ledger_entries(invoice_id) WHERE invoice_id IS NOT NULL;
CREATE INDEX idx_ledger_branch ON customer_ledger_entries(branch_id, created_at DESC);

-- A receivable that can be edited is not a receivable: entries are append-only
-- (a mistake is fixed by a compensating entry, never by UPDATE/DELETE).
CREATE OR REPLACE FUNCTION forbid_ledger_mutation() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'customer_ledger_entries is append-only';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER trg_ledger_immutable
    BEFORE UPDATE OR DELETE ON customer_ledger_entries
    FOR EACH ROW EXECUTE FUNCTION forbid_ledger_mutation();

ALTER TABLE payments
    ADD COLUMN IF NOT EXISTS ledger_entry_id UUID REFERENCES customer_ledger_entries(id);
ALTER TABLE payments DROP CONSTRAINT chk_payment_method;
ALTER TABLE payments ADD CONSTRAINT chk_payment_method
    CHECK (method IN ('cash', 'card', 'store_credit', 'credit'));
ALTER TABLE payments DROP CONSTRAINT chk_payment_source;
ALTER TABLE payments ADD CONSTRAINT chk_payment_source
    CHECK (invoice_id IS NOT NULL OR return_id IS NOT NULL OR ledger_entry_id IS NOT NULL);
CREATE INDEX idx_payments_ledger_entry ON payments(ledger_entry_id) WHERE ledger_entry_id IS NOT NULL;
