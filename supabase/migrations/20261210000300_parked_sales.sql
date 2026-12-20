-- 20261210000300_parked_sales.sql
-- WAVE 2 (B18): park / hold a sale — "تعليق البيع".
--
-- A counter queue is normal: a customer goes back for the second half of the
-- list, someone asks for a price on something else, a card does not read. The
-- cart has to wait somewhere. Without a parked sale the cashier either holds the
-- queue (and the next customer waits) or voids the cart and rebuilds it later —
-- with a real chance of pricing it differently the second time.
--
-- Design:
--   * the cart is stored as JSONB exactly as the POS built it (lines, customer,
--     discount intent). Parking books NOTHING: no stock is reserved, no money
--     moves, no invoice exists — so a parked sale can never make the drawer or
--     the Z report disagree with reality;
--   * status is the lifecycle: parked -> resumed (taken back to the counter) or
--     parked -> cancelled (abandoned). A row is never deleted;
--   * resumed_invoice_id records which invoice the cart actually became, when
--     the POS knows it — the audit trail from "held cart" to "sale" is otherwise
--     lost;
--   * this table is NOT append-only (unlike the money ledgers): it is a
--     work-in-progress cart, and its status must move. Every transition is
--     audited instead (parked_sale.parked / .resumed / .cancelled).

CREATE TABLE parked_sales (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    branch_id           UUID NOT NULL REFERENCES branches(id),
    cash_session_id     UUID REFERENCES cash_sessions(id),
    customer_id         UUID REFERENCES customers(id),
    label               VARCHAR(120),
    cart                JSONB NOT NULL,
    line_count          INTEGER NOT NULL,
    expected_total      DECIMAL(12,2),
    currency_code       VARCHAR(3),
    status              VARCHAR(10) NOT NULL DEFAULT 'parked',
    parked_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    resumed_at          TIMESTAMPTZ,
    cancelled_at        TIMESTAMPTZ,
    resumed_invoice_id  UUID REFERENCES invoices(id),

    is_deleted          BOOLEAN NOT NULL DEFAULT FALSE,
    sync_version        BIGINT NOT NULL DEFAULT 0,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by          UUID REFERENCES users(id),
    updated_by          UUID REFERENCES users(id),

    CONSTRAINT chk_parked_sale_status CHECK (status IN ('parked', 'resumed', 'cancelled')),
    CONSTRAINT chk_parked_sale_line_count CHECK (line_count > 0),
    CONSTRAINT chk_parked_sale_cart CHECK (jsonb_typeof(cart) = 'object'),
    CONSTRAINT chk_parked_sale_expected_total CHECK (expected_total IS NULL OR expected_total >= 0),
    -- A row's lifecycle must match its status: the timestamps are the evidence.
    CONSTRAINT chk_parked_sale_lifecycle CHECK (
        (status = 'parked' AND resumed_at IS NULL AND cancelled_at IS NULL
            AND resumed_invoice_id IS NULL)
        OR (status = 'resumed' AND resumed_at IS NOT NULL AND cancelled_at IS NULL)
        OR (status = 'cancelled' AND cancelled_at IS NOT NULL AND resumed_at IS NULL)
    )
);

-- The POS lists the branch's open parked carts newest first, and the manager
-- review looks at one day's worth.
CREATE INDEX idx_parked_sales_open
    ON parked_sales(branch_id, parked_at DESC)
    WHERE status = 'parked' AND NOT is_deleted;
CREATE INDEX idx_parked_sales_branch
    ON parked_sales(branch_id, parked_at DESC);
