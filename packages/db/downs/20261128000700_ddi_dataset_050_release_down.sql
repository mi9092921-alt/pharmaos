-- 20261128000700_ddi_dataset_050_release_down.sql
-- Restore the 0.4.0 runtime metadata and mapping provenance.

DELETE FROM ddi_dataset_versions
WHERE dataset_version = '0.5.0-approved';

UPDATE medication_ingredients
SET mapping_source = 'ddi_dataset_v0.4.0_scientific_match', updated_at = NOW()
WHERE mapping_source = 'ddi_dataset_v0.5.0_scientific_match'
  AND NOT is_deleted;

UPDATE ddi_dataset_versions
SET is_active = TRUE, updated_at = NOW()
WHERE dataset_version = '0.4.0-approved'
  AND NOT is_deleted;
