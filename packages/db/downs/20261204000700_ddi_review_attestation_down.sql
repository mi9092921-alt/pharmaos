-- 20261204000700_ddi_review_attestation_down.sql
-- Removes the attestation columns/constraints. Any 'attested' marks are LOST.

ALTER TABLE ddi_dataset_versions
    DROP CONSTRAINT IF EXISTS chk_ddi_attested_has_evidence,
    DROP CONSTRAINT IF EXISTS chk_ddi_review_attestation;

ALTER TABLE ddi_dataset_versions
    DROP COLUMN IF EXISTS review_evidence_ref,
    DROP COLUMN IF EXISTS review_attestation;
