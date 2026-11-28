-- 20261128000600_ddi_catalog_scientific_and_pattern_match_down.sql
-- يتراجع عن migration 000600: يُزيل فقط الربط التلقائي الصادر عن هذا الـ migration.

DELETE FROM medication_ingredients
WHERE mapping_source = 'ddi_dataset_v0.4.0_scientific_match';
