-- 20261209000100_drawer_cash_movements.sql
-- WAVE 2 (B-16): cash paid IN to / OUT of the drawer outside any sale.
--
-- Until now the drawer's expected cash was opening_float + net cash payments -
-- cash expenses. A safe drop to the bank, a top-up of change, or the owner
-- adding cash had nowhere to go, so each showed up as a phantom shortage or
-- overage at close. cash_movements is that missing leg: signed (+ in, - out),
-- append-only, always tied to the open drawer session that held the cash.
-- expected_cash = opening_float + cash payments - cash expenses + SUM(movements).

CREATE TABLE cash_movements (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    branch_id       UUID NOT NULL REFERENCES branches(id),
    cash_session_id UUID NOT NULL REFERENCES cash_sessions(id),
    direction       VARCHAR(3) NOT NULL,
    amount          DECIMAL(12,2) NOT NULL,        -- signed: + in, - out
    reason_code     VARCHAR(30) NOT NULL,
    note            VARCHAR(300),

    is_deleted      BOOLEAN NOT NULL DEFAULT FALSE,
    sync_version    BIGINT NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by      UUID REFERENCES users(id),
    updated_by      UUID REFERENCES users(id),

    CONSTRAINT chk_cash_movement_direction CHECK (direction IN ('in', 'out')),
    CONSTRAINT chk_cash_movement_sign CHECK (
        (direction = 'in' AND amount > 0) OR (direction = 'out' AND amount < 0)
    ),
    CONSTRAINT chk_cash_movement_reason CHECK (
        (direction = 'in'  AND reason_code IN ('float_topup', 'owner_deposit', 'other_in'))
        OR (direction = 'out' AND reason_code IN ('safe_drop', 'change_purchase', 'other_out'))
    ),
    -- "other" has no meaning without a note.
    CONSTRAINT chk_cash_movement_note CHECK (
        reason_code NOT IN ('other_in', 'other_out') OR COALESCE(BTRIM(note), '') <> ''
    )
);
CREATE INDEX idx_cash_movements_session ON cash_movements(cash_session_id, created_at);
CREATE INDEX idx_cash_movements_day ON cash_movements(branch_id, created_at);

-- Corrections are compensating movements, never edits (same rule as the ledgers).
CREATE TRIGGER trg_cash_movements_immutable
    BEFORE UPDATE OR DELETE ON cash_movements
    FOR EACH ROW EXECUTE FUNCTION forbid_ledger_mutation();
