DROP TRIGGER IF EXISTS trg_permissions_iam_catalog ON permissions;
DROP FUNCTION IF EXISTS iam_touch_permission_catalog();
DROP TABLE IF EXISTS user_permission_overrides;

ALTER TABLE permissions
    DROP COLUMN IF EXISTS module,
    DROP COLUMN IF EXISTS resource,
    DROP COLUMN IF EXISTS action,
    DROP COLUMN IF EXISTS name_ar,
    DROP COLUMN IF EXISTS name_en,
    DROP COLUMN IF EXISTS description,
    DROP COLUMN IF EXISTS risk_level,
    DROP COLUMN IF EXISTS delegable,
    DROP COLUMN IF EXISTS requires_step_up,
    DROP COLUMN IF EXISTS scope,
    DROP COLUMN IF EXISTS status;

ALTER TABLE users DROP CONSTRAINT IF EXISTS ck_users_account_status;
ALTER TABLE users
    DROP COLUMN IF EXISTS status_reason;
ALTER TABLE users
    DROP COLUMN IF EXISTS last_login_at;
ALTER TABLE users
    DROP COLUMN IF EXISTS password_change_required;
ALTER TABLE users
    DROP COLUMN IF EXISTS account_status;
ALTER TABLE users DROP COLUMN IF EXISTS access_version;
ALTER TABLE roles DROP COLUMN IF EXISTS description;
