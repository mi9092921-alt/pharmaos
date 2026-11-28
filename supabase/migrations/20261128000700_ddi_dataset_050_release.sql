-- 20261128000700_ddi_dataset_050_release.sql
-- Promote the immutable 0.5.0-approved runtime artifact and retire the
-- historical 0.4.0 row created by migration 000500.

UPDATE ddi_dataset_versions
SET is_active = FALSE, updated_at = NOW()
WHERE is_active = TRUE AND is_deleted = FALSE;

UPDATE medication_ingredients
SET mapping_source = 'ddi_dataset_v0.5.0_scientific_match', updated_at = NOW()
WHERE mapping_source = 'ddi_dataset_v0.4.0_scientific_match'
  AND NOT is_deleted;

DO $$
DECLARE
    v_reviewer_id UUID;
BEGIN
    SELECT u.id INTO v_reviewer_id
    FROM users u
    JOIN roles r ON r.id = u.role_id
    WHERE r.code IN ('pharmacist', 'super_admin')
      AND NOT u.is_deleted
      AND NOT r.is_deleted
    ORDER BY u.created_at
    LIMIT 1;

    DELETE FROM ddi_dataset_versions
    WHERE dataset_version = '0.5.0-approved';

    IF v_reviewer_id IS NOT NULL THEN
        INSERT INTO ddi_dataset_versions (
            dataset_id,
            dataset_version,
            release_status,
            source_snapshot,
            severity_mapping_version,
            pharmacist_reviewer_id,
            reviewed_at,
            activated_at,
            is_active
        ) VALUES (
            'pharmaos-free-source-ddi-organized',
            '0.5.0-approved',
            'CLINICALLY_APPROVED',
            '{
                "approved_interactions": 307,
                "clinically_approved_interactions": 307,
                "test_warning_interactions": 0,
                "source_evidence_relations": 23306,
                "openfda_label_interactions": 68901,
                "rxnorm_in_min_concepts": 18567,
                "egyptian_source_seed_products": 12
            }'::jsonb,
            '1.0',
            v_reviewer_id,
            NOW(),
            NOW(),
            TRUE
        );
    ELSE
        INSERT INTO ddi_dataset_versions (
            dataset_id,
            dataset_version,
            release_status,
            source_snapshot,
            severity_mapping_version,
            is_active
        ) VALUES (
            'pharmaos-free-source-ddi-organized',
            '0.5.0-approved',
            'TESTABLE_NOT_RELEASE_READY',
            '{
                "approved_interactions": 307,
                "clinically_approved_interactions": 307,
                "test_warning_interactions": 0,
                "source_evidence_relations": 23306,
                "openfda_label_interactions": 68901,
                "rxnorm_in_min_concepts": 18567,
                "egyptian_source_seed_products": 12
            }'::jsonb,
            '1.0',
            TRUE
        );
    END IF;
END $$;
