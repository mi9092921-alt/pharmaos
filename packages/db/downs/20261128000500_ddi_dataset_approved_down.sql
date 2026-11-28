-- 20261128000500_ddi_dataset_approved_down.sql
-- يتراجع عن migration 000500: يُزيل السجل المُعتمد ويُعيد سجل review-ready.

DELETE FROM ddi_dataset_versions
WHERE dataset_version = '0.4.0-approved';

INSERT INTO ddi_dataset_versions (
    dataset_id,
    dataset_version,
    release_status,
    source_snapshot,
    is_active
) VALUES (
    'pharmaos-free-source-ddi-organized',
    '0.4.0-review-ready',
    'TESTABLE_NOT_RELEASE_READY',
    '{"openfda_label_interactions": 68901, "rxnorm_in_min_concepts": 18567, "egyptian_source_seed_products": 12}'::jsonb,
    TRUE
);
