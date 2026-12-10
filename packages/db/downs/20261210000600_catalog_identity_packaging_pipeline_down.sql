-- 20261210000600_catalog_identity_packaging_pipeline_down.sql
-- Removes the catalog identity / packaging / commercial separation and the batch
-- pipeline. DESTRUCTIVE for the new records only:
--   * catalog_price_versions history (every recorded price change) is LOST;
--   * catalog_batches / rows / facts / events (the import review ledger) is LOST;
--   * product identities, active ingredients, pack identities and the per-field
--     provenance of the new records are LOST.
-- Nothing that existed before this migration is removed: medications,
-- medication_packaging, medication_barcodes and medication_price_history keep
-- their rows and their values, and medication_packaging.selling_price keeps the
-- price the open version last wrote (that column is the mirror, not new data).

-- Guards on tables this migration did not create.
DROP TRIGGER IF EXISTS trg_medications_identity_mirror ON medications;
DROP TRIGGER IF EXISTS trg_medication_packaging_price_mirror ON medication_packaging;

-- Views.
DROP VIEW IF EXISTS catalog_batch_review_ledger;
DROP VIEW IF EXISTS catalog_item_completeness;

-- Records that point at the pipeline tables go first.
DROP TABLE IF EXISTS catalog_field_provenance;
DROP TABLE IF EXISTS catalog_price_versions;
DROP TABLE IF EXISTS catalog_external_codes;

-- Pipeline, children first.
DROP TABLE IF EXISTS catalog_batch_events;
DROP TABLE IF EXISTS catalog_batch_facts;
DROP TABLE IF EXISTS catalog_batch_rows;
DROP TABLE IF EXISTS catalog_batches;

-- Identity, packaging identity, unit vocabulary.
DROP TABLE IF EXISTS catalog_pack_identities;
DROP TABLE IF EXISTS catalog_active_ingredients;
DROP TABLE IF EXISTS catalog_product_identities;
DROP TABLE IF EXISTS catalog_unit_synonyms;
DROP TABLE IF EXISTS catalog_unit_codes;

-- Trigger functions (dropping a table drops its triggers, not the functions).
DROP FUNCTION IF EXISTS catalog_field_provenance_open();
DROP FUNCTION IF EXISTS catalog_price_mirror_sync();
DROP FUNCTION IF EXISTS catalog_price_mirror_guard();
DROP FUNCTION IF EXISTS catalog_identity_mirror_guard();
DROP FUNCTION IF EXISTS catalog_price_version_open();
DROP FUNCTION IF EXISTS catalog_price_version_immutable();
DROP FUNCTION IF EXISTS catalog_identity_bump_version();
DROP FUNCTION IF EXISTS catalog_fact_guard();
DROP FUNCTION IF EXISTS catalog_batch_transition_guard();
DROP FUNCTION IF EXISTS catalog_gtin_valid(TEXT);
DROP FUNCTION IF EXISTS catalog_forbid_mutation();
DROP FUNCTION IF EXISTS catalog_batch_row_guard();
