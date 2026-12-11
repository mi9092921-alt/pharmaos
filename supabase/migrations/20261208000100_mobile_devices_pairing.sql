-- 20261208000100_mobile_devices_pairing.sql
-- Mobile R1 (plan Rev 5.9 §5.1, §5.2, §5.4): device pairing, device sessions,
-- nonce store, mobile audit trail, and the independent mobile token version.
--
-- Pairing is the ONLY way a device becomes trusted, and it needs two proofs:
-- the device key (this table's public_key) and a human decision on the desktop
-- (mobile_pairing_requests.decided_by). Nothing here stores a secret: pairing
-- codes, status tokens and nonces are stored hashed.

ALTER TABLE users ADD COLUMN IF NOT EXISTS mobile_token_version BIGINT NOT NULL DEFAULT 0;

CREATE TABLE mobile_devices (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    public_key          BYTEA NOT NULL,              -- SPKI DER, ECDSA P-256
    key_algorithm       VARCHAR(20) NOT NULL DEFAULT 'ECDSA_P256',
    key_thumbprint      VARCHAR(64) NOT NULL,        -- hex SHA-256 of the SPKI DER
    state               VARCHAR(20) NOT NULL DEFAULT 'pending',
    label               VARCHAR(100),
    platform            VARCHAR(20),
    model               VARCHAR(100),
    approved_by         UUID REFERENCES users(id),
    approved_at         TIMESTAMPTZ,
    last_seen_at        TIMESTAMPTZ,
    revoked_at          TIMESTAMPTZ,
    reapprove_code_hash TEXT,
    reapprove_nonce_hash TEXT,
    reapprove_expires_at TIMESTAMPTZ,
    is_deleted          BOOLEAN NOT NULL DEFAULT FALSE,
    sync_version        BIGINT NOT NULL DEFAULT 0,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT chk_mobile_device_state
        CHECK (state IN ('pending', 'approved', 'revoked', 'pending_reapproval'))
);
CREATE UNIQUE INDEX uq_mobile_devices_thumbprint
    ON mobile_devices (key_thumbprint) WHERE NOT is_deleted;
CREATE TRIGGER trg_mobile_devices_touch BEFORE UPDATE ON mobile_devices
    FOR EACH ROW EXECUTE FUNCTION touch_row();

CREATE TABLE mobile_pairing_requests (
    id                     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    created_by_user_id     UUID NOT NULL REFERENCES users(id),
    pair_code_hash         TEXT NOT NULL,
    device_public_key      BYTEA NOT NULL,
    key_thumbprint         VARCHAR(64) NOT NULL,
    platform               VARCHAR(20),
    model                  VARCHAR(100),
    state                  VARCHAR(15) NOT NULL DEFAULT 'pending',
    attempts               INTEGER NOT NULL DEFAULT 0,
    expires_at             TIMESTAMPTZ NOT NULL,
    client_attempt_id      UUID,
    consumed_at            TIMESTAMPTZ,
    decided_by             UUID REFERENCES users(id),
    decided_at             TIMESTAMPTZ,
    status_token_hash      TEXT,
    status_token_expires_at TIMESTAMPTZ,
    device_id              UUID REFERENCES mobile_devices(id),
    is_deleted             BOOLEAN NOT NULL DEFAULT FALSE,
    sync_version           BIGINT NOT NULL DEFAULT 0,
    created_at             TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at             TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT chk_mobile_pairing_state
        CHECK (state IN ('pending', 'approved', 'rejected', 'expired'))
);
-- One live request per user (plan §5.2): expiry is handled by STATE, because a
-- partial index may not use now().
CREATE UNIQUE INDEX uq_mobile_pairing_pending_per_user
    ON mobile_pairing_requests (created_by_user_id)
    WHERE state = 'pending' AND consumed_at IS NULL;
CREATE INDEX ix_mobile_pairing_thumbprint ON mobile_pairing_requests (key_thumbprint);
CREATE TRIGGER trg_mobile_pairing_touch BEFORE UPDATE ON mobile_pairing_requests
    FOR EACH ROW EXECUTE FUNCTION touch_row();

CREATE TABLE auth_nonces (
    nonce_hash      TEXT PRIMARY KEY,
    key_thumbprint  VARCHAR(64) NOT NULL,
    purpose         VARCHAR(20) NOT NULL,
    context_id      TEXT NOT NULL,
    expires_at      TIMESTAMPTZ NOT NULL,
    consumed_at     TIMESTAMPTZ,
    max_uses        INTEGER NOT NULL DEFAULT 1,
    uses            INTEGER NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT chk_auth_nonce_purpose
        CHECK (purpose IN ('login', 'refresh', 'pair_status', 'reapprove'))
);

CREATE TABLE device_sessions (
    session_id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id                UUID NOT NULL REFERENCES users(id),
    device_id              UUID NOT NULL REFERENCES mobile_devices(id),
    platform               VARCHAR(20),
    app_version            VARCHAR(30),
    family_id              UUID NOT NULL,
    refresh_jti_hash       TEXT NOT NULL UNIQUE,
    state                  VARCHAR(15) NOT NULL DEFAULT 'active',
    superseded_at          TIMESTAMPTZ,
    replaced_by_session_id UUID,
    grace_token_enc        BYTEA,
    grace_until            TIMESTAMPTZ,
    issued_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at             TIMESTAMPTZ NOT NULL,
    last_seen_at           TIMESTAMPTZ,
    revoked_at             TIMESTAMPTZ,
    created_at             TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at             TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT chk_device_session_state CHECK (state IN ('active', 'superseded', 'revoked'))
);
-- One active session per family AND per device (plan §5.1: the family constraint
-- alone does not stop two families being active on the same device).
CREATE UNIQUE INDEX uq_device_session_active_family ON device_sessions (family_id)
    WHERE state = 'active';
CREATE UNIQUE INDEX uq_device_session_active_device ON device_sessions (device_id)
    WHERE state = 'active';

CREATE TABLE mobile_audit_events (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ts            TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    event_type    VARCHAR(40) NOT NULL,
    actor_user_id UUID REFERENCES users(id),
    device_id     UUID REFERENCES mobile_devices(id),
    pairing_id    UUID REFERENCES mobile_pairing_requests(id),
    client_ip     INET,
    result        VARCHAR(10) NOT NULL,
    detail        JSONB NOT NULL DEFAULT '{}'::jsonb,
    CONSTRAINT chk_mobile_audit_result CHECK (result IN ('ok', 'denied', 'error'))
);
CREATE INDEX ix_mobile_audit_ts ON mobile_audit_events (ts DESC);
