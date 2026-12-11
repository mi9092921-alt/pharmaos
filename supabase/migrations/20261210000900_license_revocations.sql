-- 20261210000900_license_revocations.sql
-- Licence revocation (launch audit): a refunded or abandoned licence has to stop
-- before its term ends.
--
-- The device is offline-first, so revocation cannot be a server check. It is a
-- small notice the owner SIGNS with the same issuer key that signs a licence
-- (apps/api/src/pharmaos_api/licensing/revocation.py) and sends through the
-- channel a licence file already travels (WhatsApp, email, USB). This table is
-- the device's record of the notices it accepted; a durable copy also lives in
-- pgdata (.license-revocations) so restoring an older backup cannot un-revoke a
-- licence — the same reasoning as the high-water mirror in licensing/highwater.py.
--
-- Append-only: a revocation is evidence, never an edit. Re-importing the same
-- notice is a no-op (the partial unique index), and a NEW licence id is not
-- affected — a fresh file is the only way back, which is the point.

CREATE TABLE license_revocations (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    license_id   VARCHAR(32) NOT NULL,
    hwid         VARCHAR(32) NOT NULL,
    revoked_at   TIMESTAMPTZ NOT NULL,
    reason       VARCHAR(20) NOT NULL,
    note         VARCHAR(200),
    kid          VARCHAR(16) NOT NULL,

    is_deleted   BOOLEAN NOT NULL DEFAULT FALSE,
    sync_version BIGINT NOT NULL DEFAULT 0,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by   UUID REFERENCES users(id),
    updated_by   UUID REFERENCES users(id),

    CONSTRAINT chk_license_revocation_reason CHECK (
        reason IN ('refund', 'chargeback', 'fraud', 'terminated', 'other')
    )
);

-- One live revocation per licence id.
CREATE UNIQUE INDEX uq_license_revocations_license_id
    ON license_revocations (license_id) WHERE NOT is_deleted;

CREATE TRIGGER trg_license_revocations_immutable
    BEFORE UPDATE OR DELETE ON license_revocations
    FOR EACH ROW EXECUTE FUNCTION forbid_ledger_mutation();

-- The status vocabulary gains 'revoked'. A revoked licence is read-only, not
-- wiped: the pharmacy keeps reading and exporting its own data, and a NEW
-- licence file (a different license_id) is the documented way back.
ALTER TABLE license_state DROP CONSTRAINT IF EXISTS chk_license_state_status;
ALTER TABLE license_state ADD CONSTRAINT chk_license_state_status CHECK (
    status IN (
        'unlicensed', 'active', 'grace', 'read_only', 'revoked',
        'clock_error', 'key_lost', 'error', 'tamper'
    )
);
