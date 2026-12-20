-- 20261210001500_tills_down.sql — reverse of 20261210001500_tills.sql.
--
-- Order matters: the column on till_printers points at tills, so it goes first.
-- Nothing is dropped that existed before this migration, so a down + up round
-- trip restores the schema the previous build expects (the printer settings
-- themselves are untouched).

DROP INDEX IF EXISTS ix_till_printers_till;
ALTER TABLE till_printers DROP COLUMN IF EXISTS till_id;

DROP TRIGGER IF EXISTS trg_tills_touch ON tills;
DROP INDEX IF EXISTS ix_tills_branch;
DROP INDEX IF EXISTS uq_tills_branch_code;
DROP INDEX IF EXISTS uq_tills_address;
DROP TABLE IF EXISTS tills;
