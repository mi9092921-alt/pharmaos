-- 20261204000700_ddi_review_attestation.sql
-- WAVE 1 (safety, R-01): migration 20261128000700 recorded the dataset as
-- CLINICALLY_APPROVED and satisfied chk_approved_has_reviewer by attributing the
-- review to the oldest pharmacist/super_admin on the device, without any evidence
-- of a real review. That row must not be read as proof that a named pharmacist
-- reviewed the dataset.
--
-- This migration adds an explicit attestation that is separate from release_status
-- and defaults to 'unverified'. Every existing row — including the auto-attributed
-- 0.5.0-approved row — is therefore 'unverified'. Attestation requires a reviewer,
-- a review timestamp and a non-empty evidence reference (where the review is
-- recorded). Runtime warning behaviour is NOT changed by this migration: the
-- runtime still only trusts records whose own clinical_review_status is 'approved'.

ALTER TABLE ddi_dataset_versions
    ADD COLUMN IF NOT EXISTS review_attestation VARCHAR(20) NOT NULL DEFAULT 'unverified',
    ADD COLUMN IF NOT EXISTS review_evidence_ref TEXT;

ALTER TABLE ddi_dataset_versions
    ADD CONSTRAINT chk_ddi_review_attestation
        CHECK (review_attestation IN ('unverified', 'attested')),
    ADD CONSTRAINT chk_ddi_attested_has_evidence
        CHECK (
            review_attestation <> 'attested'
            OR (
                pharmacist_reviewer_id IS NOT NULL
                AND reviewed_at IS NOT NULL
                AND review_evidence_ref IS NOT NULL
                AND length(btrim(review_evidence_ref)) > 0
            )
        );

COMMENT ON COLUMN ddi_dataset_versions.review_attestation IS
    'unverified = no recorded evidence of a real clinical review (default, incl. all rows created by migrations); attested = reviewer + time + evidence reference recorded by a person.';
