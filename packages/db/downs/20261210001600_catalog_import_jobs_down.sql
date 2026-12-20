-- 20261210001600_catalog_import_jobs_down.sql — reverse of
-- 20261210001600_catalog_import_jobs.sql.
--
-- The job rows are the history of imports the catalog itself already holds;
-- dropping this table does not touch the catalog, the batches or the quarantine
-- rows those imports created.

DROP TRIGGER IF EXISTS trg_catalog_import_jobs_touch ON catalog_import_jobs;
DROP INDEX IF EXISTS ix_catalog_import_jobs_sha;
DROP INDEX IF EXISTS uq_catalog_import_jobs_active;
DROP TABLE IF EXISTS catalog_import_jobs;
