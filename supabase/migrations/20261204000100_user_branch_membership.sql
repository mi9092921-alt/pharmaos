-- 20261204000100_user_branch_membership.sql
-- F-001 branch isolation: explicit user -> branch membership.
-- Rule enforced by the API (apps/api/src/pharmaos_api/branch_access.py):
--   * super_admin is global (all branches);
--   * every other role may only read/write branches it is a MEMBER of.
-- Backfill (so an existing install keeps working after the upgrade):
--   * exactly ONE live branch (the single-pharmacy case): every live user becomes a
--     member of it;
--   * several branches: NO backfill for non-super_admin users (fail closed) - the
--     owner assigns branches under Users before staff can work.

CREATE TABLE user_branches (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         UUID NOT NULL REFERENCES users(id),
    branch_id       UUID NOT NULL REFERENCES branches(id),

    is_deleted      BOOLEAN NOT NULL DEFAULT FALSE,
    sync_version    BIGINT NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by      UUID REFERENCES users(id),
    updated_by      UUID REFERENCES users(id),

    CONSTRAINT uq_user_branches UNIQUE (user_id, branch_id)
);
CREATE TRIGGER trg_user_branches_touch BEFORE UPDATE ON user_branches
    FOR EACH ROW EXECUTE FUNCTION touch_row();

CREATE INDEX idx_user_branches_user ON user_branches(user_id) WHERE NOT is_deleted;
CREATE INDEX idx_user_branches_branch ON user_branches(branch_id) WHERE NOT is_deleted;

INSERT INTO user_branches (user_id, branch_id)
SELECT u.id, b.id
FROM users u
CROSS JOIN branches b
WHERE NOT u.is_deleted
  AND NOT b.is_deleted
  AND (SELECT COUNT(*) FROM branches WHERE NOT is_deleted) = 1;
