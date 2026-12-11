-- ============================================================================
-- WAVE 3 / slice 2 — the workbook import: quarantine, and demo stock that is
-- not stock.
--
-- Two things the pipeline cannot express by itself:
--
--   1) A row can be REAL and still not belong in the active catalog: nobody can
--      name the licence holder, so nobody can claim an Egyptian registration for
--      it. Such a row is kept (nothing is thrown away) in catalog_quarantine with
--      its source payload and the reason, and it is out of every catalog read.
--
--   2) The workbook's quantity / batch / expiry / shelf columns are DEMO values.
--      They must be importable so the pharmacy sees a populated system, and they
--      must never count as stock: they are not in medication_batches, so the
--      inventory cache, stock valuation and financial reports cannot see them.
--      They live in catalog_demo_stock, are marked, and one command purges them.
-- ============================================================================

-- ----------------------------------------------------------------------------
-- 1) Quarantine — real rows held out of the catalog, with the reason.
-- ----------------------------------------------------------------------------
CREATE TABLE catalog_quarantine (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    batch_id            UUID NOT NULL REFERENCES catalog_batches(id),
    source_row          INTEGER NOT NULL,
    internal_code       VARCHAR(64),
    trade_name_en       VARCHAR(255),
    trade_name_ar       VARCHAR(255),
    manufacturer        VARCHAR(255),
    reason_code         VARCHAR(40) NOT NULL,
    reason_detail       TEXT,
    payload             JSONB NOT NULL,
    status              VARCHAR(20) NOT NULL DEFAULT 'quarantined',

    is_deleted          BOOLEAN NOT NULL DEFAULT FALSE,
    sync_version        BIGINT NOT NULL DEFAULT 0,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by          UUID REFERENCES users(id),
    updated_by          UUID REFERENCES users(id),

    CONSTRAINT uq_catalog_quarantine_row UNIQUE (batch_id, source_row),
    CONSTRAINT chk_catalog_quarantine_reason CHECK (
        reason_code IN ('no_licence_holder', 'licence_holder_unregistered',
                        'source_error', 'manual')
    ),
    CONSTRAINT chk_catalog_quarantine_status CHECK (
        status IN ('quarantined', 'released', 'discarded')
    )
);
CREATE INDEX idx_catalog_quarantine_batch ON catalog_quarantine(batch_id, source_row);
CREATE INDEX idx_catalog_quarantine_reason ON catalog_quarantine(reason_code);
CREATE TRIGGER trg_catalog_quarantine_touch BEFORE UPDATE ON catalog_quarantine
    FOR EACH ROW EXECUTE FUNCTION touch_row();

COMMENT ON TABLE catalog_quarantine IS
    'Rows that are real source data but cannot enter the active catalog (no identifiable '
    'licence holder). Kept with their payload so a later registry check can release them.';

-- ----------------------------------------------------------------------------
-- 2) Demo stock — visible, marked, purgeable, and invisible to inventory.
--
--    Deliberately NOT medication_batches: a batch row feeds cached_quantity, and
--    cached_quantity feeds stock valuation, the POS and the financial reports. A
--    demo quantity written there would be a lie with money attached. This table is
--    read only by the catalog screens that say "demo".
-- ----------------------------------------------------------------------------
CREATE TABLE catalog_demo_stock (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    batch_id            UUID NOT NULL REFERENCES catalog_batches(id),
    source_row          INTEGER NOT NULL,
    medication_id       UUID NOT NULL REFERENCES medications(id),
    branch_name         VARCHAR(255),
    batch_number        VARCHAR(100),
    expiry_date         DATE,
    quantity            NUMERIC(12, 3) NOT NULL DEFAULT 0,
    purchase_price      NUMERIC(12, 2),
    shelf_location      VARCHAR(50),
    is_demo             BOOLEAN NOT NULL DEFAULT TRUE,

    is_deleted          BOOLEAN NOT NULL DEFAULT FALSE,
    sync_version        BIGINT NOT NULL DEFAULT 0,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by          UUID REFERENCES users(id),
    updated_by          UUID REFERENCES users(id),

    CONSTRAINT uq_catalog_demo_stock_row UNIQUE (batch_id, source_row),
    CONSTRAINT chk_catalog_demo_stock_demo CHECK (is_demo),
    CONSTRAINT chk_catalog_demo_stock_qty CHECK (quantity >= 0)
);
CREATE INDEX idx_catalog_demo_stock_batch ON catalog_demo_stock(batch_id);
CREATE INDEX idx_catalog_demo_stock_medication ON catalog_demo_stock(medication_id);

COMMENT ON TABLE catalog_demo_stock IS
    'DEMO quantities from an import workbook. Never stock: excluded from the inventory '
    'cache, valuation and financial reports by construction. Purge with '
    '`pharmaos catalog-workbook --purge-demo --file <workbook>` or '
    'SELECT catalog_demo_stock_purge(<batch_id>).';

-- One documented purge: deletes the demo rows of one import batch and nothing else.
-- This is the only place in the schema where a hard DELETE is allowed, and it is
-- allowed because the rows are demo data by construction (chk_catalog_demo_stock_demo).
CREATE OR REPLACE FUNCTION catalog_demo_stock_purge(p_batch_id UUID)
RETURNS INTEGER AS $$
DECLARE
    removed INTEGER;
BEGIN
    DELETE FROM catalog_demo_stock WHERE batch_id = p_batch_id;
    GET DIAGNOSTICS removed = ROW_COUNT;
    RETURN removed;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION catalog_demo_stock_purge(UUID) IS
    'Remove the demo stock rows of one import batch. Catalog data is untouched.';

-- The same purge for every batch at once: what an installer runs before go-live.
CREATE OR REPLACE FUNCTION catalog_demo_stock_purge_all()
RETURNS INTEGER AS $$
DECLARE
    removed INTEGER;
BEGIN
    DELETE FROM catalog_demo_stock;
    GET DIAGNOSTICS removed = ROW_COUNT;
    RETURN removed;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION catalog_demo_stock_purge_all() IS
    'Remove every demo stock row. Catalog, prices and batches are untouched.';
