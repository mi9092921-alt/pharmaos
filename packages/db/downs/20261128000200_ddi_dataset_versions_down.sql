-- 20261128000200_ddi_dataset_versions_down.sql
DROP INDEX  IF EXISTS idx_ddi_dataset_status;
DROP INDEX  IF EXISTS idx_ddi_dataset_version;
DROP INDEX  IF EXISTS idx_ddi_dataset_active;
DROP TRIGGER IF EXISTS trg_ddi_dataset_versions_touch ON ddi_dataset_versions;
DROP TABLE  IF EXISTS ddi_dataset_versions;
