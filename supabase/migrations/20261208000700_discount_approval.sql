-- 20261208000700_discount_approval.sql
-- WAVE 2 (D-05 / B-13): manual sale discount with manager approval.
--
-- * invoices.manual_discount_percent: the % the cashier asked for (NULL = none).
--   invoices.discount_amount stays THE total discount (manual + loyalty), so
--   returns, reports and the high_discount alert need no change.
-- * invoices.discount_approved_by: the manager whose credentials approved a
--   discount above the requester's own authority (NULL = within own authority).
-- * discount_approvals: single-use, short-lived approvals. The raw token is never
--   stored (SHA-256 only). Bound to branch + requesting user + exact percent so
--   an approval for 5% cannot be replayed for 30% or by another cashier.

ALTER TABLE invoices
    ADD COLUMN IF NOT EXISTS manual_discount_percent DECIMAL(5,2),
    ADD COLUMN IF NOT EXISTS discount_approved_by UUID REFERENCES users(id);
ALTER TABLE invoices
    ADD CONSTRAINT chk_invoices_manual_discount
    CHECK (manual_discount_percent IS NULL OR (manual_discount_percent > 0 AND manual_discount_percent <= 100));

CREATE TABLE discount_approvals (
    id                   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    branch_id            UUID NOT NULL REFERENCES branches(id),
    token_hash           VARCHAR(64) NOT NULL UNIQUE,
    requested_by         UUID NOT NULL REFERENCES users(id),
    approved_by          UUID NOT NULL REFERENCES users(id),
    discount_percent     DECIMAL(5,2) NOT NULL,
    expires_at           TIMESTAMPTZ NOT NULL,
    consumed_invoice_id  UUID UNIQUE REFERENCES invoices(id),
    consumed_at          TIMESTAMPTZ,

    is_deleted      BOOLEAN NOT NULL DEFAULT FALSE,
    sync_version    BIGINT NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by      UUID REFERENCES users(id),
    updated_by      UUID REFERENCES users(id),

    CONSTRAINT chk_discount_approval_percent CHECK (discount_percent > 0 AND discount_percent <= 100),
    CONSTRAINT chk_discount_approval_consume CHECK (
        (consumed_at IS NULL AND consumed_invoice_id IS NULL)
        OR (consumed_at IS NOT NULL AND consumed_invoice_id IS NOT NULL)
    )
);
CREATE INDEX idx_discount_approvals_open ON discount_approvals(token_hash) WHERE consumed_at IS NULL;
