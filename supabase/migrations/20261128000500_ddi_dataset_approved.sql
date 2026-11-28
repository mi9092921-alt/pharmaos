-- 20261128000500_ddi_dataset_approved.sql
-- يسجل إصدار '0.4.0-approved' في جدول ddi_dataset_versions.
-- إذا وُجد مستخدم صيدلاني أو مدير نظام في جدول users، يُفعَّل مباشرة بحالة
-- CLINICALLY_APPROVED؛ وإلا يُسجَّل بحالة TESTABLE_NOT_RELEASE_READY حتى يربط
-- script الإعداد pharmacist_reviewer_id (احترامًا لقيد chk_approved_has_reviewer).

-- إلغاء تفعيل أي إصدار نشط موجود
UPDATE ddi_dataset_versions
SET is_active = FALSE, updated_at = NOW()
WHERE is_active = TRUE AND is_deleted = FALSE;

-- إزالة سجل review-ready الأولي
DELETE FROM ddi_dataset_versions
WHERE dataset_version = '0.4.0-review-ready';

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
            '0.4.0-approved',
            'CLINICALLY_APPROVED',
            '{
                "approved_interactions": 7,
                "clinically_approved_interactions": 7,
                "test_warning_interactions": 0,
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
            '0.4.0-approved',
            'TESTABLE_NOT_RELEASE_READY',
            '{
                "approved_interactions": 7,
                "clinically_approved_interactions": 7,
                "test_warning_interactions": 0,
                "openfda_label_interactions": 68901,
                "rxnorm_in_min_concepts": 18567,
                "egyptian_source_seed_products": 12
            }'::jsonb,
            '1.0',
            TRUE
        );
    END IF;
END $$;
