-- 20261128000200_ddi_dataset_versions.sql
-- سجل إصدارات dataset: يربط كل إصدار بالصيدلاني المراجع وتاريخ التفعيل.
-- شرط: نسخة واحدة نشطة (is_active = TRUE) في كل وقت.

CREATE TABLE ddi_dataset_versions (
    id                       UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    dataset_id               VARCHAR(120) NOT NULL,
    dataset_version          VARCHAR(80)  NOT NULL UNIQUE,
    release_status           VARCHAR(50)  NOT NULL
        CHECK (release_status IN (
            'TESTABLE_NOT_RELEASE_READY',
            'CLINICALLY_APPROVED',
            'DEPRECATED'
        )),
    source_snapshot          JSONB        NOT NULL DEFAULT '{}',
    severity_mapping_version VARCHAR(80),
    pharmacist_reviewer_id   UUID         REFERENCES users(id),
    reviewed_at              TIMESTAMPTZ,
    activated_at             TIMESTAMPTZ,
    is_active                BOOLEAN      NOT NULL DEFAULT FALSE,
    is_deleted               BOOLEAN      NOT NULL DEFAULT FALSE,
    sync_version             BIGINT       NOT NULL DEFAULT 0,
    created_at               TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at               TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    created_by               UUID         REFERENCES users(id),
    updated_by               UUID         REFERENCES users(id),

    CONSTRAINT chk_approved_has_reviewer CHECK (
        release_status <> 'CLINICALLY_APPROVED'
        OR (pharmacist_reviewer_id IS NOT NULL AND reviewed_at IS NOT NULL)
    )
);
CREATE TRIGGER trg_ddi_dataset_versions_touch BEFORE UPDATE ON ddi_dataset_versions
    FOR EACH ROW EXECUTE FUNCTION touch_row();

-- يسمح بنسخة نشطة واحدة فقط في أي وقت
CREATE UNIQUE INDEX idx_ddi_dataset_active ON ddi_dataset_versions(is_active)
    WHERE is_active = TRUE AND is_deleted = FALSE;

CREATE INDEX idx_ddi_dataset_version ON ddi_dataset_versions(dataset_version);
CREATE INDEX idx_ddi_dataset_status  ON ddi_dataset_versions(release_status, is_active);

-- تسجيل الإصدار الحالي (review-ready، بانتظار اعتماد صيدلاني)
INSERT INTO ddi_dataset_versions (
    dataset_id, dataset_version, release_status,
    source_snapshot, is_active
) VALUES (
    'pharmaos-free-source-ddi-organized',
    '0.4.0-review-ready',
    'TESTABLE_NOT_RELEASE_READY',
    '{"openfda_label_interactions": 68901, "rxnorm_in_min_concepts": 18567, "egyptian_source_seed_products": 12}'::jsonb,
    TRUE
);
