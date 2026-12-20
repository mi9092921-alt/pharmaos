-- Down for 20261210001300_catalog_quarantine_review.sql

DROP VIEW IF EXISTS catalog_quarantine_review;

DROP INDEX IF EXISTS idx_catalog_quarantine_review;

ALTER TABLE catalog_quarantine
    DROP CONSTRAINT IF EXISTS chk_catalog_quarantine_corrected_payload,
    DROP CONSTRAINT IF EXISTS chk_catalog_quarantine_decision_complete,
    DROP CONSTRAINT IF EXISTS chk_catalog_quarantine_decision;

ALTER TABLE catalog_quarantine
    DROP COLUMN IF EXISTS release_batch_id,
    DROP COLUMN IF EXISTS duplicate_of_medication_id,
    DROP COLUMN IF EXISTS medication_id,
    DROP COLUMN IF EXISTS corrected_payload,
    DROP COLUMN IF EXISTS decision_note,
    DROP COLUMN IF EXISTS decided_at,
    DROP COLUMN IF EXISTS decided_by,
    DROP COLUMN IF EXISTS decision;
