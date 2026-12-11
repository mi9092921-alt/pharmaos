-- 20261208000600_customer_store_credit.sql
-- WAVE 2 (D-04 / B-14): store credit ("رصيد متجر") the customer can spend later.
--
-- A return refunded as store_credit used to book a negative payment row and
-- nothing else, so the credit belonged to nobody and could not be spent.
-- customer_store_credit_entries is the owner: signed, append-only, balance =
-- SUM(amount). + issue (a return refunded as store credit), - spend (a sale
-- tendered with store credit). Spending is a `store_credit` tender line in
-- `payments` (chk_payment_method already allows it), so invoices still
-- reconcile and neither the drawer nor the card terminal moves.

CREATE TABLE customer_store_credit_entries (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    branch_id       UUID NOT NULL REFERENCES branches(id),
    customer_id     UUID NOT NULL REFERENCES customers(id),
    entry_type      VARCHAR(20) NOT NULL,
    amount          DECIMAL(12,2) NOT NULL,        -- signed: + issue, - spend
    invoice_id      UUID REFERENCES invoices(id),  -- spend: the sale paid with it
    return_id       UUID REFERENCES returns(id),   -- issue: the return that created it

    is_deleted      BOOLEAN NOT NULL DEFAULT FALSE,
    sync_version    BIGINT NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by      UUID REFERENCES users(id),
    updated_by      UUID REFERENCES users(id),

    CONSTRAINT chk_store_credit_type CHECK (entry_type IN ('issue', 'spend')),
    CONSTRAINT chk_store_credit_shape CHECK (
        (entry_type = 'issue' AND amount > 0 AND return_id IS NOT NULL)
        OR (entry_type = 'spend' AND amount < 0 AND invoice_id IS NOT NULL)
    )
);
CREATE INDEX idx_store_credit_customer ON customer_store_credit_entries(customer_id, created_at DESC);

-- Same rule as the receivables ledger: corrections are compensating entries.
CREATE TRIGGER trg_store_credit_immutable
    BEFORE UPDATE OR DELETE ON customer_store_credit_entries
    FOR EACH ROW EXECUTE FUNCTION forbid_ledger_mutation();
