-- 20261210000200_exchange.sql
-- WAVE 2 (B19): exchange — "الاستبدال": a return and its replacement in ONE movement.
--
-- Today an exchange is a manual return (money out of the drawer) followed by a
-- new sale (money back in). Two things go wrong: the customer walks out with a
-- cash refund in hand and pays it back, and the drawer count depends on both
-- halves having been rung up. This migration gives the exchange a first-class
-- shape:
--
--   * returns.exchange_credit — how much of a credit note was NOT paid out but
--     applied to the replacement sale. `returns.total` stays the full credit, so
--     every existing refund report keeps its meaning; the part that left the
--     drawer is `total - exchange_credit` (minus any debt relief).
--   * payments.method gains 'exchange': the trade-in value is a tender line on
--     the replacement invoice (+exchange_credit) and a refund line on the credit
--     note (-exchange_credit). The pair nets to zero, so no cash is invented;
--     only the difference moves.
--   * exchanges — the link between the credit note and the replacement invoice,
--     with both totals, the applied credit and the signed difference. One row per
--     return and per replacement invoice (UNIQUE), so neither half can be reused.
--
-- Why a payment line instead of a "no payment" exchange: invoices must reconcile
-- (invoice.total = SUM(payments)), and the money ledger must show how the
-- replacement was actually paid. A trade-in worth 60 against a 100 sale is
-- 60 exchange + 40 cash, not an unexplained 100.

ALTER TABLE payments DROP CONSTRAINT chk_payment_method;
ALTER TABLE payments ADD CONSTRAINT chk_payment_method
    CHECK (method IN ('cash', 'card', 'store_credit', 'credit', 'exchange'));

ALTER TABLE returns ADD COLUMN IF NOT EXISTS exchange_credit DECIMAL(12,2) NOT NULL DEFAULT 0;
ALTER TABLE returns ADD CONSTRAINT chk_return_exchange_credit
    CHECK (exchange_credit >= 0 AND exchange_credit <= total);

CREATE TABLE exchanges (
    id                    UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    branch_id             UUID NOT NULL REFERENCES branches(id),
    original_invoice_id   UUID NOT NULL REFERENCES invoices(id),
    return_id             UUID NOT NULL REFERENCES returns(id),
    new_invoice_id        UUID NOT NULL REFERENCES invoices(id),
    return_total          DECIMAL(12,2) NOT NULL,
    new_total             DECIMAL(12,2) NOT NULL,
    exchange_credit       DECIMAL(12,2) NOT NULL,
    difference            DECIMAL(12,2) NOT NULL,   -- signed: new_total - return_total
    settlement_method     VARCHAR(20) NOT NULL,     -- how the difference was settled
    cash_session_id       UUID REFERENCES cash_sessions(id),
    reason                VARCHAR(500),

    is_deleted            BOOLEAN NOT NULL DEFAULT FALSE,
    sync_version          BIGINT NOT NULL DEFAULT 0,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at            TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by            UUID REFERENCES users(id),
    updated_by            UUID REFERENCES users(id),

    CONSTRAINT uq_exchange_return UNIQUE (return_id),
    CONSTRAINT uq_exchange_new_invoice UNIQUE (new_invoice_id),
    CONSTRAINT chk_exchange_amounts CHECK (
        return_total >= 0 AND new_total >= 0
        AND exchange_credit >= 0
        AND exchange_credit = LEAST(return_total, new_total)
        AND difference = new_total - return_total
    ),
    CONSTRAINT chk_exchange_settlement CHECK (
        settlement_method IN ('cash', 'card', 'store_credit', 'none')
    )
);
CREATE INDEX idx_exchanges_branch ON exchanges(branch_id, created_at DESC);
CREATE INDEX idx_exchanges_original ON exchanges(original_invoice_id);
