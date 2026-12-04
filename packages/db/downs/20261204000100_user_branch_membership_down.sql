-- 20261204000100_user_branch_membership_down.sql
-- Drops the membership table. Re-applying the up migration re-runs the backfill
-- (single-branch installs); custom multi-branch assignments are LOST by this down step.

DROP TABLE IF EXISTS user_branches;
