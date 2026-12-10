-- 20261210001500_tills.sql
-- The till registry, first slice (docs/multi-till-lan-design-ar.md §4).
--
-- Why this table exists: until now a "till" was only an address plus a printer
-- row (till_printers, …1000). Nothing named it, nothing tied it to the branch
-- it belongs to, and a fresh install had no record of the counter the pharmacy
-- actually runs its first sale on. The first-run screen needs to create exactly
-- that record, once, without a command line.
--
-- The identity is still the address the till gateway vouched for
-- (security/client_identity.py): that is the only stable identity a browser on
-- the pharmacy LAN has today. The registry adds what the address cannot say —
-- which branch the counter belongs to, what it is called, and whether it is in
-- service. Certificate-based till authentication (phase B of the design) will
-- add the key material to this row, not replace it.
--
-- One live row per address: two counters behind one address would share one
-- identity, which is the same reason till_printers is keyed the same way.

CREATE TABLE tills (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    branch_id      UUID NOT NULL REFERENCES branches(id),
    -- Short, stable, human-typed ("T1"). Unique per branch, never reused while
    -- the row lives; a re-created till gets the next free number.
    code           VARCHAR(20) NOT NULL,
    -- What the staff call it ("كاشير 1"). Shown on screens; the address is not.
    label          VARCHAR(60) NOT NULL,
    -- The address the gateway stamped (or the loopback peer for the machine's
    -- own till). 64 chars covers IPv6 with scope.
    client_address VARCHAR(64) NOT NULL,
    -- A till taken out of service keeps its history; it just stops counting as
    -- a working counter.
    is_active      BOOLEAN NOT NULL DEFAULT TRUE,

    is_deleted     BOOLEAN NOT NULL DEFAULT FALSE,
    sync_version   BIGINT NOT NULL DEFAULT 0,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by     UUID REFERENCES users(id),
    updated_by     UUID REFERENCES users(id),

    CONSTRAINT chk_tills_code CHECK (BTRIM(code) <> ''),
    CONSTRAINT chk_tills_label CHECK (BTRIM(label) <> '')
);

CREATE UNIQUE INDEX uq_tills_address
    ON tills (client_address) WHERE NOT is_deleted;

CREATE UNIQUE INDEX uq_tills_branch_code
    ON tills (branch_id, code) WHERE NOT is_deleted;

CREATE INDEX ix_tills_branch ON tills (branch_id) WHERE NOT is_deleted AND is_active;

CREATE TRIGGER trg_tills_touch
    BEFORE UPDATE ON tills
    FOR EACH ROW EXECUTE FUNCTION touch_row();

-- The printer row gains the registry id, exactly as …1000 said it would
-- ("When the till registry lands, this row gains the registry id and the
-- address becomes one of its attributes"). Nullable on purpose: a printer can
-- be configured for an address before anyone names that counter, and that
-- printer keeps working.
ALTER TABLE till_printers ADD COLUMN till_id UUID REFERENCES tills(id);

CREATE INDEX ix_till_printers_till
    ON till_printers (till_id) WHERE till_id IS NOT NULL;
