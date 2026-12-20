-- 20261210001600_catalog_import_jobs.sql
-- Catalog workbook import, run from the app instead of the command line.
--
-- The import itself already exists and keeps its guarantees (idempotent by
-- source checksum, a retry abandons the interrupted twin, quarantined rows stay
-- out of the active catalog). What it did not have is a way to survive being
-- started from a browser: a 33,000-row workbook takes minutes, the request
-- cannot wait for it, and the owner needs to see what happened after the tab is
-- closed or the till restarts.
--
-- So the job row is the durable record of one import attempt:
--   * the uploaded file is kept on the device, so a retry re-reads the SAME
--     bytes (and therefore hits the same source checksum) instead of asking the
--     owner to find the file again;
--   * the status is what the screen shows, and it only says 'succeeded' when
--     the import returned a completed result;
--   * the counts are the report the CLI prints, stored rather than scrolled
--     away.
--
-- One active job at a time: the import stages a batch and releases it, and two
-- concurrent releases of overlapping products would fight over the same rows.

CREATE TABLE catalog_import_jobs (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    -- The name the owner's file had, shown back to them ("أصناف.xlsx").
    file_name     VARCHAR(255) NOT NULL,
    -- Where the device keeps the bytes for a retry (under the data dir).
    stored_path   VARCHAR(500) NOT NULL,
    -- sha256 of the uploaded bytes: the same file uploaded twice is one import.
    file_sha256   CHAR(64) NOT NULL,
    status        VARCHAR(20) NOT NULL DEFAULT 'queued',
    -- What the run is doing now, in the importer's own words (read/normalize/
    -- dedupe/validate/release). Coarse on purpose: it is progress, not a log.
    stage         VARCHAR(40),
    -- ImportCounts as reported by the importer (rows read, quarantined, deduped,
    -- conflicts, demo stock). Empty until the run reports.
    counts        JSONB NOT NULL DEFAULT '{}'::jsonb,
    -- The pipeline batch the run released, so the screen can link to it.
    batch_code    VARCHAR(40),
    error_code    VARCHAR(60),
    error_detail  TEXT,
    started_at    TIMESTAMPTZ,
    finished_at   TIMESTAMPTZ,

    is_deleted    BOOLEAN NOT NULL DEFAULT FALSE,
    sync_version  BIGINT NOT NULL DEFAULT 0,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by    UUID REFERENCES users(id),
    updated_by    UUID REFERENCES users(id),

    CONSTRAINT chk_catalog_import_jobs_status CHECK (
        status IN ('queued', 'running', 'succeeded', 'already_imported', 'failed')
    ),
    CONSTRAINT chk_catalog_import_jobs_sha CHECK (file_sha256 ~ '^[0-9a-f]{64}$')
);

-- At most one import in flight on the device.
CREATE UNIQUE INDEX uq_catalog_import_jobs_active
    ON catalog_import_jobs ((TRUE)) WHERE status IN ('queued', 'running');

CREATE INDEX ix_catalog_import_jobs_sha
    ON catalog_import_jobs (file_sha256, created_at DESC) WHERE NOT is_deleted;

CREATE TRIGGER trg_catalog_import_jobs_touch
    BEFORE UPDATE ON catalog_import_jobs
    FOR EACH ROW EXECUTE FUNCTION touch_row();
