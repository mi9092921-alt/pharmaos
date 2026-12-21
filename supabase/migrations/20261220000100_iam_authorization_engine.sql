-- IAM foundation: permission catalog metadata, individual overrides, and
-- optimistic concurrency for access changes. Existing RBAC remains compatible.

ALTER TABLE users
    ADD COLUMN IF NOT EXISTS access_version INTEGER NOT NULL DEFAULT 0;

ALTER TABLE users
    ADD COLUMN IF NOT EXISTS account_status VARCHAR(20) NOT NULL DEFAULT 'active';
ALTER TABLE users
    ADD COLUMN IF NOT EXISTS password_change_required BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE users
    ADD COLUMN IF NOT EXISTS last_login_at TIMESTAMPTZ;
ALTER TABLE users
    ADD COLUMN IF NOT EXISTS status_reason TEXT;

UPDATE users
SET account_status = CASE WHEN is_active THEN 'active' ELSE 'deactivated' END
WHERE account_status = 'active' AND NOT is_active;

ALTER TABLE users
    DROP CONSTRAINT IF EXISTS ck_users_account_status;
ALTER TABLE users
    ADD CONSTRAINT ck_users_account_status
    CHECK (account_status IN ('pending', 'active', 'suspended', 'deactivated'));

ALTER TABLE roles
    ADD COLUMN IF NOT EXISTS description VARCHAR(255);

ALTER TABLE permissions
    ADD COLUMN IF NOT EXISTS module VARCHAR(80),
    ADD COLUMN IF NOT EXISTS resource VARCHAR(120),
    ADD COLUMN IF NOT EXISTS action VARCHAR(40),
    ADD COLUMN IF NOT EXISTS name_ar VARCHAR(160),
    ADD COLUMN IF NOT EXISTS name_en VARCHAR(160),
    ADD COLUMN IF NOT EXISTS description TEXT,
    ADD COLUMN IF NOT EXISTS risk_level VARCHAR(10) NOT NULL DEFAULT 'low',
    ADD COLUMN IF NOT EXISTS delegable BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS requires_step_up BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS scope VARCHAR(20) NOT NULL DEFAULT 'branch',
    ADD COLUMN IF NOT EXISTS status VARCHAR(20) NOT NULL DEFAULT 'active';

UPDATE permissions
SET module = INITCAP(split_part(code, '.', 1)),
    resource = split_part(code, '.', 1),
    action = split_part(code, '.', 2),
    name_en = replace(code, '.', ' '),
    description = COALESCE(description, 'Permission for ' || code)
WHERE module IS NULL OR resource IS NULL OR action IS NULL OR name_en IS NULL;

CREATE TABLE user_permission_overrides (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         UUID NOT NULL REFERENCES users(id),
    permission_id   UUID NOT NULL REFERENCES permissions(id),
    effect          VARCHAR(10) NOT NULL,
    reason          TEXT NOT NULL,
    expires_at      TIMESTAMPTZ,
    revoked_by      UUID REFERENCES users(id),
    revoked_at      TIMESTAMPTZ,
    version         INTEGER NOT NULL DEFAULT 1,

    is_deleted      BOOLEAN NOT NULL DEFAULT FALSE,
    sync_version    BIGINT NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by      UUID REFERENCES users(id),
    updated_by      UUID REFERENCES users(id),

    CONSTRAINT ck_user_permission_override_effect CHECK (effect IN ('allow', 'deny')),
    CONSTRAINT ck_user_permission_override_reason CHECK (length(btrim(reason)) > 0),
    CONSTRAINT ck_user_permission_override_expiry CHECK (expires_at IS NULL OR expires_at > created_at)
);

CREATE TRIGGER trg_user_permission_overrides_touch
    BEFORE UPDATE ON user_permission_overrides
    FOR EACH ROW EXECUTE FUNCTION touch_row();

CREATE UNIQUE INDEX uq_user_permission_overrides_active
    ON user_permission_overrides (user_id, permission_id)
    WHERE NOT is_deleted AND revoked_at IS NULL;
CREATE INDEX idx_user_permission_overrides_user
    ON user_permission_overrides (user_id, permission_id)
    WHERE NOT is_deleted;

CREATE OR REPLACE FUNCTION iam_touch_permission_catalog()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    NEW.module := COALESCE(NEW.module, INITCAP(split_part(NEW.code, '.', 1)));
    NEW.resource := COALESCE(NEW.resource, split_part(NEW.code, '.', 1));
    NEW.action := COALESCE(NEW.action, split_part(NEW.code, '.', 2));
    NEW.name_en := COALESCE(NEW.name_en, replace(NEW.code, '.', ' '));
    NEW.description := COALESCE(NEW.description, 'Permission for ' || NEW.code);
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_permissions_iam_catalog ON permissions;
CREATE TRIGGER trg_permissions_iam_catalog
    BEFORE INSERT OR UPDATE ON permissions
    FOR EACH ROW EXECUTE FUNCTION iam_touch_permission_catalog();
