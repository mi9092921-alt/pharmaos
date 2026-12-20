-- 20261210000600_catalog_identity_packaging_pipeline.sql
-- WAVE 3 / slice 1 — product identity, packaging identity and commercial data as
-- SEPARATE records, plus the catalog batch pipeline that fills them.
--
-- Why the split (the complaint behind it): today a drug's definition (names,
-- scientific name, strength, form, manufacturer) and its money (selling price)
-- live on the same rows — medications and medication_packaging. That makes two
-- different mistakes possible:
--   * a price update that rewrites a name or a strength (or a bug that does),
--   * a name correction that silently moves a price, because the row carrying
--     the name also carries the price and one UPDATE statement touches both.
-- Nothing in the old shape forbids either: it is a convention, not a rule.
--
-- The new shape is three record families with disjoint columns:
--   1. catalog_product_identities (+ catalog_active_ingredients)
--        the drug definition: trade name ar/en, scientific name, ingredients
--        with strength, dosage form, manufacturer, country, classification.
--        No money column exists here, so a name correction cannot touch a price.
--   2. catalog_pack_identities
--        the packaging identity per packaging level: pack size, unit, the
--        conversion to the base unit, the primary barcode and the GTIN.
--        No money column exists here either.
--   3. catalog_price_versions
--        the commercial data: purchase / public / selling price, supplier,
--        price source, effective date, last verified, who approved it. No
--        identity column exists here, so a price update cannot touch a
--        definition.
--
-- Enforcement is in the schema, not in a code review:
--   * medication_packaging.selling_price and the identity columns on medications
--     stay as MIRRORS for the POS, search and the generated tsvector. Two guard
--     triggers reject any write that would make a mirror disagree with its
--     record (E-CAT-005 identity, E-CAT-006 price).
--   * catalog_price_versions is append-only: a version can be closed
--     (superseded_at/superseded_by) and never edited or deleted, so a price
--     change is always a new row with old value, new value, source, effective
--     date and approver.
--   * the pipeline's stage transitions are a table of legal edges in a trigger,
--     and catalog_batch_events is append-only.
--
-- The mirrors are only guarded once a record exists for the row (the migration
-- backfills one identity row per live medication and one price version per
-- packaging row). A row created outside the catalog services has no record yet
-- and stays writable, which is what keeps the existing POS/purchase paths and
-- their tests working; docs/competitive-program/wave3/01-catalog-identity-process-ar.md
-- records that residual honestly.
--
-- No drug data is created here. The only rows this migration writes are
-- DERIVED from rows already in the database (identity backfill, price version
-- backfill), plus the unit vocabulary (علبة/شريط/قرص and their synonyms), which
-- is a unit dictionary, not product data.

-- ============================================================================
-- 0) Append-only helper for the pipeline's own logs.
--    (forbid_ledger_mutation() exists but its message names the customer
--    ledger; a second generic function keeps each message truthful.)
-- ============================================================================
CREATE OR REPLACE FUNCTION catalog_forbid_mutation() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION '% is append-only: write a new row instead of changing history',
        TG_TABLE_NAME
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;

-- ============================================================================
-- 0b) GTIN validity (GS1 mod-10 check digit, 8/12/13/14 digits).
--     A barcode is either a valid GTIN or it is absent — there is no third
--     state, which is what makes "placeholder stored as absent" structural.
-- ============================================================================
CREATE OR REPLACE FUNCTION catalog_gtin_valid(raw TEXT) RETURNS BOOLEAN
LANGUAGE plpgsql IMMUTABLE STRICT AS $$
DECLARE
    digits TEXT := btrim(coalesce(raw, ''));
    total  INTEGER := 0;
    i      INTEGER;
    weight INTEGER;
    check_digit INTEGER;
BEGIN
    IF digits !~ '^[0-9]{8,14}$' THEN
        RETURN FALSE;
    END IF;
    check_digit := (substring(digits FROM length(digits)) )::INTEGER;
    -- Weights run 3,1,3,1... from the digit immediately left of the check digit.
    FOR i IN 1 .. length(digits) - 1 LOOP
        weight := CASE WHEN i % 2 = 1 THEN 3 ELSE 1 END;
        total := total + (substring(digits FROM length(digits) - i FOR 1))::INTEGER * weight;
    END LOOP;
    RETURN (10 - (total % 10)) % 10 = check_digit;
END;
$$;

-- ============================================================================
-- 1) Unit vocabulary — the canonical pack units and the spellings the pipeline
--    must fold onto them. A dictionary, not product data: it says "شريط" and
--    "strip" are the same unit, never what a product contains.
-- ============================================================================
CREATE TABLE catalog_unit_codes (
    code        VARCHAR(20) PRIMARY KEY,
    name_ar     VARCHAR(50) NOT NULL,
    name_en     VARCHAR(50) NOT NULL,
    kind        VARCHAR(10) NOT NULL,          -- count | volume | mass
    is_base     BOOLEAN NOT NULL DEFAULT FALSE,
    CONSTRAINT chk_unit_kind CHECK (kind IN ('count', 'volume', 'mass')),
    CONSTRAINT chk_unit_code CHECK (code ~ '^[a-z][a-z0-9_]*$')
);

CREATE TABLE catalog_unit_synonyms (
    synonym     VARCHAR(50) PRIMARY KEY,       -- normalized: lower + trim + Arabic folding
    code        VARCHAR(20) NOT NULL REFERENCES catalog_unit_codes(code)
);

INSERT INTO catalog_unit_codes (code, name_ar, name_en, kind, is_base) VALUES
    ('tablet',  'قرص',    'Tablet',   'count',  TRUE),
    ('capsule', 'كبسولة', 'Capsule',  'count',  TRUE),
    ('strip',   'شريط',   'Strip',    'count',  FALSE),
    ('box',     'علبة',   'Box',      'count',  FALSE),
    ('blister', 'بليستر', 'Blister',  'count',  FALSE),
    ('bottle',  'زجاجة',  'Bottle',   'count',  FALSE),
    ('vial',    'فيال',   'Vial',     'count',  FALSE),
    ('ampoule', 'أمبولة', 'Ampoule',  'count',  FALSE),
    ('sachet',  'أكياس',  'Sachet',   'count',  FALSE),
    ('tube',    'أنبوب',  'Tube',     'count',  FALSE),
    ('piece',   'قطعة',   'Piece',    'count',  TRUE),
    ('ml',      'مل',     'Millilitre','volume', TRUE),
    ('l',       'لتر',    'Litre',    'volume', FALSE),
    ('mg',      'مج',     'Milligram','mass',   TRUE),
    ('g',       'جم',     'Gram',     'mass',   FALSE);

INSERT INTO catalog_unit_synonyms (synonym, code) VALUES
    ('tablet', 'tablet'), ('tablets', 'tablet'), ('tab', 'tablet'), ('tabs', 'tablet'),
    ('قرص', 'tablet'), ('اقراص', 'tablet'), ('أقراص', 'tablet'), ('قرصا', 'tablet'),
    ('capsule', 'capsule'), ('capsules', 'capsule'), ('cap', 'capsule'),
    ('كبسولة', 'capsule'), ('كبسولات', 'capsule'), ('كبسوله', 'capsule'),
    ('strip', 'strip'), ('strips', 'strip'), ('شريط', 'strip'), ('شرايط', 'strip'),
    ('شرائط', 'strip'), ('شرائح', 'strip'),
    ('box', 'box'), ('boxes', 'box'), ('pack', 'box'), ('علبة', 'box'), ('علبه', 'box'),
    ('علب', 'box'), ('عبوة', 'box'),
    ('blister', 'blister'), ('بليستر', 'blister'), ('بلاستر', 'blister'),
    ('bottle', 'bottle'), ('زجاجة', 'bottle'), ('زجاجه', 'bottle'),
    ('vial', 'vial'), ('فيال', 'vial'), ('فيالة', 'vial'),
    ('ampoule', 'ampoule'), ('amp', 'ampoule'), ('أمبولة', 'ampoule'), ('امبولة', 'ampoule'),
    ('sachet', 'sachet'), ('sachets', 'sachet'), ('كيس', 'sachet'), ('اكياس', 'sachet'),
    ('أكياس', 'sachet'),
    ('tube', 'tube'), ('أنبوب', 'tube'), ('انبوب', 'tube'), ('مرهم', 'tube'),
    ('piece', 'piece'), ('pcs', 'piece'), ('قطعة', 'piece'), ('قطعه', 'piece'),
    ('ml', 'ml'), ('مل', 'ml'), ('ملل', 'ml'),
    ('l', 'l'), ('liter', 'l'), ('litre', 'l'), ('لتر', 'l'),
    ('mg', 'mg'), ('مج', 'mg'),
    ('g', 'g'), ('gram', 'g'), ('جم', 'g');

-- ============================================================================
-- 2) Catalog batches — one import run, from the raw source to release.
--    status is the stage reached; the legal edges live in the trigger below.
-- ============================================================================
CREATE TABLE catalog_batches (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    batch_code          VARCHAR(40) NOT NULL,
    source_kind         VARCHAR(20) NOT NULL,
    source_ref          VARCHAR(255),
    source_checksum     VARCHAR(64),
    status              VARCHAR(20) NOT NULL DEFAULT 'staged',
    row_count           INTEGER NOT NULL DEFAULT 0,
    fact_count          INTEGER NOT NULL DEFAULT 0,
    issue_count         INTEGER NOT NULL DEFAULT 0,
    staged_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    normalized_at       TIMESTAMPTZ,
    deduped_at          TIMESTAMPTZ,
    validated_at        TIMESTAMPTZ,
    reviewed_at         TIMESTAMPTZ,
    approved_at         TIMESTAMPTZ,
    released_at         TIMESTAMPTZ,
    rolled_back_at      TIMESTAMPTZ,
    submitted_by        UUID REFERENCES users(id),
    reviewed_by         UUID REFERENCES users(id),
    approved_by         UUID REFERENCES users(id),
    released_by         UUID REFERENCES users(id),
    rolled_back_by      UUID REFERENCES users(id),
    rollback_reason     VARCHAR(500),
    note                VARCHAR(500),

    is_deleted          BOOLEAN NOT NULL DEFAULT FALSE,
    sync_version        BIGINT NOT NULL DEFAULT 0,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by          UUID REFERENCES users(id),
    updated_by          UUID REFERENCES users(id),

    CONSTRAINT uq_catalog_batches_code UNIQUE (batch_code),
    CONSTRAINT chk_catalog_batches_source CHECK (
        source_kind IN ('file', 'manual', 'provider', 'seed')
    ),
    CONSTRAINT chk_catalog_batches_status CHECK (
        status IN ('staged', 'normalized', 'deduped', 'validated', 'reviewed',
                   'approved', 'released', 'rolled_back', 'abandoned')
    ),
    CONSTRAINT chk_catalog_batches_counts CHECK (
        row_count >= 0 AND fact_count >= 0 AND issue_count >= 0
    )
);
CREATE TRIGGER trg_catalog_batches_touch BEFORE UPDATE ON catalog_batches
    FOR EACH ROW EXECUTE FUNCTION touch_row();
CREATE INDEX idx_catalog_batches_status ON catalog_batches(status, staged_at DESC);

-- The stage machine, in the database. A release that skips review is not a
-- mistake the service can make.
CREATE OR REPLACE FUNCTION catalog_batch_transition_guard() RETURNS trigger AS $$
DECLARE
    allowed BOOLEAN;
BEGIN
    IF NEW.status IS NOT DISTINCT FROM OLD.status THEN
        RETURN NEW;
    END IF;

    allowed := (OLD.status, NEW.status) IN (
        ('staged', 'normalized'),
        ('normalized', 'deduped'),
        ('deduped', 'validated'),
        ('validated', 'reviewed'),
        ('reviewed', 'approved'),
        ('approved', 'released'),
        ('released', 'rolled_back')
    ) OR (
        NEW.status = 'abandoned'
        AND OLD.status IN ('staged', 'normalized', 'deduped', 'validated', 'reviewed', 'approved')
    );

    IF NOT allowed THEN
        RAISE EXCEPTION 'E-CAT-007: illegal catalog batch transition % -> %',
            OLD.status, NEW.status
            USING ERRCODE = 'check_violation';
    END IF;

    -- What the batch was imported FROM never changes after staging: a batch
    -- whose source can be edited is not evidence of anything.
    IF NEW.source_kind IS DISTINCT FROM OLD.source_kind
       OR NEW.source_ref IS DISTINCT FROM OLD.source_ref
       OR NEW.source_checksum IS DISTINCT FROM OLD.source_checksum THEN
        RAISE EXCEPTION 'E-CAT-007: the source of a catalog batch is immutable'
            USING ERRCODE = 'check_violation';
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER trg_catalog_batches_transition
    BEFORE UPDATE ON catalog_batches
    FOR EACH ROW EXECUTE FUNCTION catalog_batch_transition_guard();

-- ============================================================================
-- 3) Raw rows, exactly as the source delivered them (normalize never rewrites
--    this table: the raw payload is the evidence the fact came from).
-- ============================================================================
CREATE TABLE catalog_batch_rows (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    batch_id        UUID NOT NULL REFERENCES catalog_batches(id),
    row_number      INTEGER NOT NULL,
    raw_payload     JSONB NOT NULL,
    row_checksum    VARCHAR(64) NOT NULL,
    status          VARCHAR(20) NOT NULL DEFAULT 'staged',
    issues          JSONB NOT NULL DEFAULT '[]'::jsonb,

    is_deleted      BOOLEAN NOT NULL DEFAULT FALSE,
    sync_version    BIGINT NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by      UUID REFERENCES users(id),
    updated_by      UUID REFERENCES users(id),

    CONSTRAINT uq_catalog_batch_rows UNIQUE (batch_id, row_number),
    CONSTRAINT chk_catalog_batch_rows_status CHECK (
        status IN ('staged', 'normalized', 'rejected')
    ),
    CONSTRAINT chk_catalog_batch_rows_payload CHECK (jsonb_typeof(raw_payload) = 'object'),
    CONSTRAINT chk_catalog_batch_rows_number CHECK (row_number >= 1)
);
-- The source is evidence: a row may change status (staged -> normalized) and carry
-- issues, but the payload that arrived and its checksum are immutable. Without this
-- an import could be "corrected" after the fact and the audit trail would lie.
CREATE OR REPLACE FUNCTION catalog_batch_row_guard() RETURNS trigger AS $$
BEGIN
    IF NEW.batch_id <> OLD.batch_id
       OR NEW.row_number <> OLD.row_number
       OR NEW.raw_payload IS DISTINCT FROM OLD.raw_payload
       OR NEW.row_checksum IS DISTINCT FROM OLD.row_checksum THEN
        RAISE EXCEPTION 'catalog_batch_rows: the source payload is immutable (batch %, row %)',
            OLD.batch_id, OLD.row_number
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_catalog_batch_rows_immutable
    BEFORE UPDATE ON catalog_batch_rows
    FOR EACH ROW EXECUTE FUNCTION catalog_batch_row_guard();

CREATE TRIGGER trg_catalog_batch_rows_touch BEFORE UPDATE ON catalog_batch_rows
    FOR EACH ROW EXECUTE FUNCTION touch_row();
CREATE INDEX idx_catalog_batch_rows_batch ON catalog_batch_rows(batch_id, row_number);

-- ============================================================================
-- 4) Facts — one row per imported piece of information, with its provenance.
--    A fact is what gets reviewed, approved and released; the value a fact
--    carries is never edited, only accepted or rejected (a corrected value is
--    a new fact in a new batch).
-- ============================================================================
CREATE TABLE catalog_batch_facts (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    batch_id        UUID NOT NULL REFERENCES catalog_batches(id),
    row_id          UUID NOT NULL REFERENCES catalog_batch_rows(id),
    entity_kind     VARCHAR(20) NOT NULL,
    target_id       UUID,
    fact_key        TEXT NOT NULL,
    field           VARCHAR(60) NOT NULL,
    value_json      JSONB NOT NULL,
    normalized_value TEXT,
    provenance      JSONB NOT NULL,
    status          VARCHAR(20) NOT NULL DEFAULT 'staged',
    -- The review state of THIS fact's value. It is the lifecycle the workbook's
    -- QA_Audit sheet already uses per field (UNVERIFIED / PARTIAL / VERIFIED /
    -- CONFLICT / placeholder), and it is what stops a third-party PARTIAL value
    -- from ever rendering as verified: the state travels with the value into
    -- catalog_field_provenance on release.
    value_state     VARCHAR(12) NOT NULL DEFAULT 'unverified',
    match_level     VARCHAR(20) NOT NULL DEFAULT 'no_match',
    decision        VARCHAR(16),
    decision_reason VARCHAR(300),
    issues          JSONB NOT NULL DEFAULT '[]'::jsonb,
    before_state    JSONB,
    applied_at      TIMESTAMPTZ,

    is_deleted      BOOLEAN NOT NULL DEFAULT FALSE,
    sync_version    BIGINT NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by      UUID REFERENCES users(id),
    updated_by      UUID REFERENCES users(id),

    CONSTRAINT chk_catalog_facts_entity CHECK (
        entity_kind IN ('product_identity', 'active_ingredient', 'pack_identity', 'price')
    ),
    CONSTRAINT chk_catalog_facts_status CHECK (
        status IN ('staged', 'normalized', 'duplicate', 'invalid', 'absent', 'ready',
                   'rejected', 'approved', 'applied', 'rolled_back')
    ),
    CONSTRAINT chk_catalog_facts_decision CHECK (
        decision IS NULL OR decision IN ('accept_verified', 'accept_partial', 'reject')
    ),
    CONSTRAINT chk_catalog_facts_value_state CHECK (
        value_state IN ('unverified', 'partial', 'verified', 'conflict', 'placeholder', 'own')
    ),
    CONSTRAINT chk_catalog_facts_match_level CHECK (
        match_level IN ('no_match', 'low', 'exact', 'strong', 'brand_strength',
                        'brand_bilingual', 'brand_en', 'brand_fuzzy', 'generic_name',
                        'd2_exact', 'rule_derived')
    ),
    -- A placeholder is ABSENT, never a value: the two cannot be confused in the
    -- row because a placeholder fact is required to carry JSON null.
    CONSTRAINT chk_catalog_facts_placeholder_is_null CHECK (
        value_state <> 'placeholder' OR value_json = 'null'::jsonb
    ),
    -- "Verified" is not a label a caller can paste on: it needs a source URL.
    CONSTRAINT chk_catalog_facts_verified_needs_source CHECK (
        value_state <> 'verified'
        OR (provenance ? 'source_url' AND btrim(coalesce(provenance ->> 'source_url', '')) <> '')
    ),
    -- A low-confidence or unmatched candidate is never a value at all.
    CONSTRAINT chk_catalog_facts_low_confidence_has_no_value CHECK (
        match_level NOT IN ('low', 'no_match')
        OR value_state IN ('unverified', 'placeholder')
    ),
    -- Provenance is not optional and is not free text: the four keys are what
    -- "where did this number come from" means.
    CONSTRAINT chk_catalog_facts_provenance CHECK (
        provenance ? 'source_kind'
        AND provenance ? 'source_row'
        AND provenance ? 'captured_at'
        AND provenance ? 'source_column'
    ),
    CONSTRAINT chk_catalog_facts_field CHECK (btrim(field) <> ''),
    CONSTRAINT chk_catalog_facts_key CHECK (btrim(fact_key) <> '')
);
CREATE TRIGGER trg_catalog_facts_touch BEFORE UPDATE ON catalog_batch_facts
    FOR EACH ROW EXECUTE FUNCTION touch_row();
CREATE INDEX idx_catalog_facts_batch ON catalog_batch_facts(batch_id, status);
CREATE INDEX idx_catalog_facts_key ON catalog_batch_facts(batch_id, fact_key);

-- A released fact carries the state it overwrote, and an applied fact can never
-- be un-applied by editing it back to 'approved'.
CREATE OR REPLACE FUNCTION catalog_fact_guard() RETURNS trigger AS $$
BEGIN
    IF OLD.status IN ('applied', 'rolled_back') THEN
        IF NEW.status IS DISTINCT FROM OLD.status
           AND NOT (OLD.status = 'applied' AND NEW.status = 'rolled_back') THEN
            RAISE EXCEPTION 'E-CAT-007: fact % is already applied; only a rollback may move it',
                OLD.id
                USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.value_json IS DISTINCT FROM OLD.value_json
           OR NEW.normalized_value IS DISTINCT FROM OLD.normalized_value
           OR NEW.provenance IS DISTINCT FROM OLD.provenance THEN
            RAISE EXCEPTION 'E-CAT-007: an applied fact is immutable'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    IF OLD.status = 'rolled_back' AND NEW.status <> 'rolled_back' THEN
        RAISE EXCEPTION 'E-CAT-007: a rolled-back fact cannot be re-applied'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER trg_catalog_facts_guard
    BEFORE UPDATE ON catalog_batch_facts
    FOR EACH ROW EXECUTE FUNCTION catalog_fact_guard();

-- ============================================================================
-- 5) The batch's own history: every stage transition, append-only.
-- ============================================================================
CREATE TABLE catalog_batch_events (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    batch_id        UUID NOT NULL REFERENCES catalog_batches(id),
    stage           VARCHAR(20) NOT NULL,
    from_status     VARCHAR(20),
    to_status       VARCHAR(20),
    actor_id        UUID REFERENCES users(id),
    detail          JSONB NOT NULL DEFAULT '{}'::jsonb,
    at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    is_deleted      BOOLEAN NOT NULL DEFAULT FALSE,
    sync_version    BIGINT NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by      UUID REFERENCES users(id),
    updated_by      UUID REFERENCES users(id),

    CONSTRAINT chk_catalog_batch_events_stage CHECK (
        stage IN ('source', 'normalize', 'dedupe', 'validate', 'review',
                  'approve', 'release', 'rollback', 'abandon')
    )
);
CREATE INDEX idx_catalog_batch_events_batch ON catalog_batch_events(batch_id, at);
CREATE TRIGGER trg_catalog_batch_events_immutable
    BEFORE UPDATE OR DELETE ON catalog_batch_events
    FOR EACH ROW EXECUTE FUNCTION catalog_forbid_mutation();

-- ============================================================================
-- 6) Product identity — the drug definition. One row per medication; the
--    medications row keeps mirror columns for POS/search and the generated
--    Arabic tsvector, guarded below so it cannot drift.
-- ============================================================================
CREATE TABLE catalog_product_identities (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    medication_id       UUID NOT NULL REFERENCES medications(id),
    trade_name_en       VARCHAR(255) NOT NULL,
    trade_name_ar       VARCHAR(255),
    scientific_name     VARCHAR(255),
    manufacturer        VARCHAR(255),
    country_code        CHAR(2),
    classification      VARCHAR(100),
    dosage_form         VARCHAR(50),
    -- Administration route (oral / topical / injectable ...). Part of the
    -- definition: a property of the drug, not of the price or the pack.
    route               VARCHAR(50),
    strength_text       VARCHAR(50),
    eda_registration_no VARCHAR(50),
    identity_source     VARCHAR(20) NOT NULL DEFAULT 'manual',
    identity_version    INTEGER NOT NULL DEFAULT 1,

    is_deleted          BOOLEAN NOT NULL DEFAULT FALSE,
    sync_version        BIGINT NOT NULL DEFAULT 0,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by          UUID REFERENCES users(id),
    updated_by          UUID REFERENCES users(id),

    CONSTRAINT uq_catalog_identity_medication UNIQUE (medication_id),
    CONSTRAINT chk_catalog_identity_name CHECK (btrim(trade_name_en) <> ''),
    CONSTRAINT chk_catalog_identity_country CHECK (
        country_code IS NULL OR country_code ~ '^[A-Z]{2}$'
    ),
    CONSTRAINT chk_catalog_identity_source CHECK (
        identity_source IN ('manual', 'import', 'provider', 'seed', 'backfill')
    ),
    CONSTRAINT chk_catalog_identity_version CHECK (identity_version >= 1)
);
CREATE INDEX idx_catalog_identity_medication ON catalog_product_identities(medication_id);
-- The one-definition-per-name index is created after the backfill (section 12):
-- building it first would turn a real collision into an anonymous unique
-- violation instead of a named, actionable error.

-- identity_version is the definition's own revision counter (sync_version is
-- the generic row counter). A definition edit is always visible as a version.
CREATE OR REPLACE FUNCTION catalog_identity_bump_version() RETURNS trigger AS $$
BEGIN
    NEW.identity_version := OLD.identity_version + 1;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER trg_catalog_identity_version
    BEFORE UPDATE ON catalog_product_identities
    FOR EACH ROW EXECUTE FUNCTION catalog_identity_bump_version();
CREATE TRIGGER trg_catalog_identity_touch
    BEFORE UPDATE ON catalog_product_identities
    FOR EACH ROW EXECUTE FUNCTION touch_row();

-- ============================================================================
-- 7) Active ingredients with strength — the part of the definition that makes
--    "same drug?" answerable. Deliberately NOT the DDI engine's tables: nothing
--    here feeds or claims clinically validated interactions.
-- ============================================================================
CREATE TABLE catalog_active_ingredients (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    identity_id     UUID NOT NULL REFERENCES catalog_product_identities(id),
    position        SMALLINT NOT NULL,
    ingredient_name VARCHAR(255) NOT NULL,
    strength_value  NUMERIC(12,4),
    strength_unit   VARCHAR(20),
    is_primary      BOOLEAN NOT NULL DEFAULT FALSE,

    is_deleted      BOOLEAN NOT NULL DEFAULT FALSE,
    sync_version    BIGINT NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by      UUID REFERENCES users(id),
    updated_by      UUID REFERENCES users(id),

    CONSTRAINT uq_active_ingredient_position UNIQUE (identity_id, position),
    CONSTRAINT chk_active_ingredient_position CHECK (position >= 1),
    CONSTRAINT chk_active_ingredient_name CHECK (btrim(ingredient_name) <> ''),
    -- A strength without a unit is not a strength.
    CONSTRAINT chk_active_ingredient_strength CHECK (
        (strength_value IS NULL AND strength_unit IS NULL)
        OR (strength_value > 0 AND btrim(coalesce(strength_unit, '')) <> '')
    )
);
CREATE TRIGGER trg_active_ingredient_touch BEFORE UPDATE ON catalog_active_ingredients
    FOR EACH ROW EXECUTE FUNCTION touch_row();
CREATE INDEX idx_active_ingredients_identity ON catalog_active_ingredients(identity_id, position);

-- ============================================================================
-- 8) Packaging identity — pack size, unit, conversion to the base unit, the
--    primary barcode and the GTIN, per packaging level. No money column.
-- ============================================================================
CREATE TABLE catalog_pack_identities (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    medication_id       UUID NOT NULL REFERENCES medications(id),
    packaging_id        UUID NOT NULL REFERENCES medication_packaging(id),
    pack_size           NUMERIC(12,3) NOT NULL,
    pack_unit           VARCHAR(20) NOT NULL REFERENCES catalog_unit_codes(code),
    base_unit           VARCHAR(20) NOT NULL REFERENCES catalog_unit_codes(code),
    base_unit_qty      NUMERIC(12,3) NOT NULL,
    primary_barcode_id  UUID REFERENCES medication_barcodes(id),
    gtin                VARCHAR(14),
    pack_source         VARCHAR(20) NOT NULL DEFAULT 'manual',

    is_deleted          BOOLEAN NOT NULL DEFAULT FALSE,
    sync_version        BIGINT NOT NULL DEFAULT 0,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by          UUID REFERENCES users(id),
    updated_by          UUID REFERENCES users(id),

    CONSTRAINT uq_catalog_pack_identity_packaging UNIQUE (packaging_id),
    CONSTRAINT chk_catalog_pack_size CHECK (pack_size > 0),
    CONSTRAINT chk_catalog_pack_conversion CHECK (base_unit_qty > 0),
    -- GTIN validity is a check digit, not a length: the workbook's 30,721
    -- placeholder values ("12345678") fail it and therefore cannot be stored as
    -- a barcode at all. Absent is NULL, and NULL is the only way to say absent.
    CONSTRAINT chk_catalog_pack_gtin CHECK (
        gtin IS NULL OR (gtin ~ '^[0-9]{8,14}$' AND catalog_gtin_valid(gtin))
    ),
    CONSTRAINT chk_catalog_pack_source CHECK (
        pack_source IN ('manual', 'import', 'provider', 'seed', 'backfill')
    )
);
CREATE TRIGGER trg_catalog_pack_identity_touch BEFORE UPDATE ON catalog_pack_identities
    FOR EACH ROW EXECUTE FUNCTION touch_row();
-- A GTIN identifies one pack, exactly like the barcode index does.
CREATE UNIQUE INDEX uq_catalog_pack_gtin
    ON catalog_pack_identities(gtin)
    WHERE gtin IS NOT NULL AND NOT is_deleted;
CREATE INDEX idx_catalog_pack_medication ON catalog_pack_identities(medication_id);

-- ============================================================================
-- 9) Commercial data — append-only price versions, per pack and (optionally)
--    per branch. A branch selling price is a version of its own: changing it
--    inserts a row, it never overwrites the catalog price or the previous
--    branch price.
-- ============================================================================
CREATE TABLE catalog_price_versions (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    packaging_id            UUID NOT NULL REFERENCES medication_packaging(id),
    branch_id               UUID REFERENCES branches(id),
    version_no              INTEGER NOT NULL,
    previous_selling_price  NUMERIC(12,2),
    purchase_price          NUMERIC(12,2),
    public_price            NUMERIC(12,2),
    selling_price           NUMERIC(12,2) NOT NULL,
    supplier_id             UUID REFERENCES suppliers(id),
    price_source            VARCHAR(20) NOT NULL,
    effective_date          DATE NOT NULL,
    last_verified_at        TIMESTAMPTZ,
    approved_by             UUID REFERENCES users(id),
    approved_kind           VARCHAR(10) NOT NULL DEFAULT 'user',
    approved_at             TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    superseded_at           TIMESTAMPTZ,
    superseded_by           UUID,
    batch_id                UUID REFERENCES catalog_batches(id),
    note                    VARCHAR(500),

    is_deleted              BOOLEAN NOT NULL DEFAULT FALSE,
    sync_version            BIGINT NOT NULL DEFAULT 0,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by              UUID REFERENCES users(id),
    updated_by              UUID REFERENCES users(id),

    CONSTRAINT chk_price_version_no CHECK (version_no >= 1),
    CONSTRAINT chk_price_amounts CHECK (
        selling_price >= 0
        AND (purchase_price IS NULL OR purchase_price >= 0)
        AND (public_price IS NULL OR public_price >= 0)
    ),
    CONSTRAINT chk_price_source CHECK (
        price_source IN ('manual', 'import', 'provider', 'public_list', 'pipeline', 'rollback')
    ),
    CONSTRAINT chk_price_approved_kind CHECK (approved_kind IN ('user', 'pipeline', 'system')),
    CONSTRAINT chk_price_supersede_pair CHECK (
        (superseded_at IS NULL) = (superseded_by IS NULL)
    )
);
CREATE UNIQUE INDEX uq_price_version_no
    ON catalog_price_versions(
        packaging_id,
        COALESCE(branch_id, '00000000-0000-0000-0000-000000000000'::uuid),
        version_no
    );
-- Exactly one open version per pack and scope.
CREATE UNIQUE INDEX uq_price_version_open
    ON catalog_price_versions(
        packaging_id,
        COALESCE(branch_id, '00000000-0000-0000-0000-000000000000'::uuid)
    )
    WHERE superseded_at IS NULL;
CREATE INDEX idx_price_versions_pack ON catalog_price_versions(packaging_id, created_at DESC);
CREATE INDEX idx_price_versions_branch ON catalog_price_versions(branch_id, created_at DESC)
    WHERE branch_id IS NOT NULL;

-- Append-only: the only permitted UPDATE is closing a version, once.
CREATE OR REPLACE FUNCTION catalog_price_version_immutable() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'catalog_price_versions is append-only: a correction is a new version'
            USING ERRCODE = 'check_violation';
    END IF;
    IF OLD.superseded_at IS NOT NULL THEN
        RAISE EXCEPTION 'catalog_price_versions: version % is already closed', OLD.version_no
            USING ERRCODE = 'check_violation';
    END IF;
    IF (to_jsonb(NEW) - 'superseded_at' - 'superseded_by' - 'updated_at' - 'sync_version')
       IS DISTINCT FROM
       (to_jsonb(OLD) - 'superseded_at' - 'superseded_by' - 'updated_at' - 'sync_version') THEN
        RAISE EXCEPTION 'catalog_price_versions is append-only: only superseded_at/superseded_by may change'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER trg_price_version_immutable
    BEFORE UPDATE OR DELETE ON catalog_price_versions
    FOR EACH ROW EXECUTE FUNCTION catalog_price_version_immutable();
CREATE TRIGGER trg_price_version_touch BEFORE UPDATE ON catalog_price_versions
    FOR EACH ROW EXECUTE FUNCTION touch_row();

-- Inserting a version closes the open one, stamps the old value and — for the
-- catalog-wide scope — moves the POS mirror to the new price.
CREATE OR REPLACE FUNCTION catalog_price_version_open() RETURNS trigger AS $$
DECLARE
    previous RECORD;
    next_no  INTEGER;
BEGIN
    SELECT * INTO previous
    FROM catalog_price_versions
    WHERE packaging_id = NEW.packaging_id
      AND COALESCE(branch_id, '00000000-0000-0000-0000-000000000000'::uuid)
          = COALESCE(NEW.branch_id, '00000000-0000-0000-0000-000000000000'::uuid)
      AND superseded_at IS NULL
    FOR UPDATE;

    IF FOUND THEN
        IF NEW.version_no IS NULL OR NEW.version_no = 0 THEN
            next_no := previous.version_no + 1;
        ELSE
            next_no := NEW.version_no;
        END IF;
        IF NEW.previous_selling_price IS NULL THEN
            NEW.previous_selling_price := previous.selling_price;
        END IF;
        UPDATE catalog_price_versions
        SET superseded_at = NOW(), superseded_by = NEW.id
        WHERE id = previous.id;
    ELSE
        -- 0 and NULL both mean "this is the first version, number it yourself".
        next_no := CASE
                       WHEN NEW.version_no IS NULL OR NEW.version_no = 0 THEN 1
                       ELSE NEW.version_no
                   END;
    END IF;

    NEW.version_no := next_no;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER trg_price_version_open
    BEFORE INSERT ON catalog_price_versions
    FOR EACH ROW EXECUTE FUNCTION catalog_price_version_open();

-- The POS mirror moves AFTER the new version exists, so the guard on
-- medication_packaging sees an open version that already carries the new price
-- (a BEFORE INSERT sync would have to write the mirror while the previous
-- version is still open, which is exactly the state the guard rejects).
CREATE OR REPLACE FUNCTION catalog_price_mirror_sync() RETURNS trigger AS $$
BEGIN
    IF NEW.branch_id IS NULL THEN
        UPDATE medication_packaging
        SET selling_price = NEW.selling_price,
            price_source = CASE
                WHEN NEW.price_source IN ('manual', 'import', 'provider') THEN NEW.price_source
                ELSE 'manual'
            END,
            price_updated_at = NOW()
        WHERE id = NEW.packaging_id;
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER trg_price_version_mirror
    AFTER INSERT ON catalog_price_versions
    FOR EACH ROW EXECUTE FUNCTION catalog_price_mirror_sync();

-- ============================================================================
-- 10) Mirror guards — the two triggers that make the separation real.
-- ============================================================================

-- 10a) A drug definition may not be rewritten behind the identity record.
--      Once a medication has a definition record, the mirror columns on
--      medications must equal it; a rename that skips the record fails here.
CREATE OR REPLACE FUNCTION catalog_identity_mirror_guard() RETURNS trigger AS $$
DECLARE
    ident RECORD;
BEGIN
    IF NEW.trade_name IS NOT DISTINCT FROM OLD.trade_name
       AND NEW.trade_name_ar IS NOT DISTINCT FROM OLD.trade_name_ar
       AND NEW.scientific_name IS NOT DISTINCT FROM OLD.scientific_name
       AND NEW.manufacturer IS NOT DISTINCT FROM OLD.manufacturer
       AND NEW.strength IS NOT DISTINCT FROM OLD.strength
       AND NEW.dosage_form IS NOT DISTINCT FROM OLD.dosage_form
       AND NEW.drug_class IS NOT DISTINCT FROM OLD.drug_class
       AND NEW.route IS NOT DISTINCT FROM OLD.route THEN
        RETURN NEW;
    END IF;

    SELECT trade_name_en, trade_name_ar, scientific_name, manufacturer,
           strength_text, dosage_form, classification, route
    INTO ident
    FROM catalog_product_identities
    WHERE medication_id = NEW.id AND NOT is_deleted;

    IF NOT FOUND THEN
        -- No definition record yet (a row created outside the catalog
        -- services, or before the backfill): the mirror is still the only
        -- copy, so there is nothing to disagree with.
        RETURN NEW;
    END IF;

    IF ident.trade_name_en IS DISTINCT FROM NEW.trade_name
       OR ident.trade_name_ar IS DISTINCT FROM NEW.trade_name_ar
       OR ident.scientific_name IS DISTINCT FROM NEW.scientific_name
       OR ident.manufacturer IS DISTINCT FROM NEW.manufacturer
       OR ident.strength_text IS DISTINCT FROM NEW.strength
       OR ident.dosage_form IS DISTINCT FROM NEW.dosage_form
       OR ident.classification IS DISTINCT FROM NEW.drug_class
       OR ident.route IS DISTINCT FROM NEW.route THEN
        RAISE EXCEPTION
            'E-CAT-005: medication % has a product identity record; change the definition there, not on medications',
            NEW.id
            USING ERRCODE = 'check_violation';
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER trg_medications_identity_mirror
    BEFORE UPDATE ON medications
    FOR EACH ROW EXECUTE FUNCTION catalog_identity_mirror_guard();

-- 10b) A price-managed pack's selling price may only hold the price of its
--      open catalog version. The POS keeps reading medication_packaging, so
--      this is what stops a silent overwrite of the number a branch sells at.
CREATE OR REPLACE FUNCTION catalog_price_mirror_guard() RETURNS trigger AS $$
DECLARE
    open_price NUMERIC(12,2);
    managed    BOOLEAN;
BEGIN
    IF NEW.selling_price IS NOT DISTINCT FROM OLD.selling_price THEN
        RETURN NEW;
    END IF;

    SELECT EXISTS (
        SELECT 1 FROM catalog_price_versions WHERE packaging_id = NEW.id
    ) INTO managed;

    IF NOT managed THEN
        -- No commercial record yet: the column is still the only price, and
        -- the legacy paths (purchase receiving, catalog editor) own it.
        RETURN NEW;
    END IF;

    SELECT selling_price INTO open_price
    FROM catalog_price_versions
    WHERE packaging_id = NEW.id AND branch_id IS NULL AND superseded_at IS NULL;

    IF open_price IS NULL THEN
        RAISE EXCEPTION
            'E-CAT-006: packaging % is price-managed but has no open catalog price version',
            NEW.id
            USING ERRCODE = 'check_violation';
    END IF;

    IF NEW.selling_price <> open_price THEN
        RAISE EXCEPTION
            'E-CAT-006: selling price of packaging % must be changed by recording a new price version (open version: %)',
            NEW.id, open_price
            USING ERRCODE = 'check_violation';
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER trg_medication_packaging_price_mirror
    BEFORE UPDATE ON medication_packaging
    FOR EACH ROW EXECUTE FUNCTION catalog_price_mirror_guard();

-- ============================================================================
-- 10c) External codes — the source system's own key for a product (the
--      workbook's internal_code). A later pass matches on this instead of on a
--      name, so a re-import updates the same product instead of creating a twin.
-- ============================================================================
CREATE TABLE catalog_external_codes (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source_kind     VARCHAR(20) NOT NULL,
    external_code   VARCHAR(64) NOT NULL,
    medication_id   UUID NOT NULL REFERENCES medications(id),
    batch_id        UUID REFERENCES catalog_batches(id),

    is_deleted      BOOLEAN NOT NULL DEFAULT FALSE,
    sync_version    BIGINT NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by      UUID REFERENCES users(id),
    updated_by      UUID REFERENCES users(id),

    CONSTRAINT uq_catalog_external_code UNIQUE (source_kind, external_code),
    CONSTRAINT chk_catalog_external_code CHECK (btrim(external_code) <> ''),
    CONSTRAINT chk_catalog_external_source CHECK (
        source_kind IN ('file', 'manual', 'provider', 'seed')
    )
);
CREATE TRIGGER trg_catalog_external_codes_touch BEFORE UPDATE ON catalog_external_codes
    FOR EACH ROW EXECUTE FUNCTION touch_row();

-- ============================================================================
-- 10d) Field provenance — the record-level answer to "where did this value come
--      from and how much is it worth". One CURRENT row per record+field
--      (superseded_at IS NULL); every new value closes the previous row instead
--      of overwriting it, so the history of a field is readable and a PARTIAL
--      value can never silently become VERIFIED.
-- ============================================================================
CREATE TABLE catalog_field_provenance (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    entity_kind     VARCHAR(20) NOT NULL,
    entity_id       UUID NOT NULL,
    field           VARCHAR(60) NOT NULL,
    value_state     VARCHAR(12) NOT NULL,
    source_kind     VARCHAR(20) NOT NULL,
    source_ref      VARCHAR(255),
    source_url      TEXT,
    match_level     VARCHAR(20),
    batch_id        UUID REFERENCES catalog_batches(id),
    fact_id         UUID REFERENCES catalog_batch_facts(id),
    approved_by     UUID REFERENCES users(id),
    approved_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    superseded_at   TIMESTAMPTZ,

    is_deleted      BOOLEAN NOT NULL DEFAULT FALSE,
    sync_version    BIGINT NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by      UUID REFERENCES users(id),
    updated_by      UUID REFERENCES users(id),

    CONSTRAINT chk_field_provenance_entity CHECK (
        entity_kind IN ('product_identity', 'active_ingredient', 'pack_identity', 'price')
    ),
    CONSTRAINT chk_field_provenance_state CHECK (
        value_state IN ('partial', 'verified', 'conflict', 'placeholder', 'own')
    ),
    CONSTRAINT chk_field_provenance_source CHECK (
        source_kind IN ('manual', 'import', 'provider', 'public_list', 'pipeline',
                        'backfill', 'rollback')
    ),
    -- Same rule as the facts: verified means a source URL exists.
    CONSTRAINT chk_field_provenance_verified_url CHECK (
        value_state <> 'verified'
        OR btrim(coalesce(source_url, '')) <> ''
    ),
    CONSTRAINT chk_field_provenance_field CHECK (btrim(field) <> '')
);
CREATE UNIQUE INDEX uq_field_provenance_current
    ON catalog_field_provenance(entity_kind, entity_id, field)
    WHERE superseded_at IS NULL AND NOT is_deleted;
CREATE INDEX idx_field_provenance_entity
    ON catalog_field_provenance(entity_kind, entity_id, field);

CREATE OR REPLACE FUNCTION catalog_field_provenance_open() RETURNS trigger AS $$
BEGIN
    UPDATE catalog_field_provenance
    SET superseded_at = NOW()
    WHERE entity_kind = NEW.entity_kind
      AND entity_id = NEW.entity_id
      AND field = NEW.field
      AND superseded_at IS NULL
      AND id <> NEW.id;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER trg_field_provenance_open
    BEFORE INSERT ON catalog_field_provenance
    FOR EACH ROW EXECUTE FUNCTION catalog_field_provenance_open();
CREATE TRIGGER trg_field_provenance_touch BEFORE UPDATE ON catalog_field_provenance
    FOR EACH ROW EXECUTE FUNCTION touch_row();

-- ============================================================================
-- 10e) The review ledger — one row per source row, one column group per
--      enriched field, exactly the shape the QA_Audit sheet already uses
--      (value, state, source, match level). The UI and the reviewer read this;
--      nothing here can present a PARTIAL value as verified because the state
--      comes from the fact, not from the screen.
-- ============================================================================
CREATE OR REPLACE VIEW catalog_batch_review_ledger AS
SELECT
    r.batch_id,
    r.id AS row_id,
    r.row_number AS source_row,
    r.raw_payload ->> 'internal_code' AS internal_code,
    r.raw_payload ->> 'trade_name_en' AS trade_name_en,
    r.raw_payload ->> 'trade_name_ar' AS trade_name_ar,
    r.status AS row_status,
    r.issues AS row_issues,
    f.field,
    f.value_json,
    f.normalized_value,
    f.value_state,
    f.match_level,
    f.status AS fact_status,
    f.decision,
    f.decision_reason,
    f.provenance ->> 'source_kind' AS source_kind,
    f.provenance ->> 'source_ref' AS source_ref,
    f.provenance ->> 'source_url' AS source_url,
    f.provenance ->> 'source_column' AS source_column,
    f.provenance ->> 'captured_at' AS captured_at,
    f.issues AS fact_issues
FROM catalog_batch_rows r
LEFT JOIN catalog_batch_facts f ON f.row_id = r.id
WHERE NOT r.is_deleted;

-- ============================================================================
-- 11) Completeness per item — four separate axes, never one headline number.
--     An item is not complete because its name exists.
-- ============================================================================
CREATE OR REPLACE VIEW catalog_item_completeness AS
WITH ingredient_state AS (
    SELECT i.medication_id,
           COUNT(ai.id) FILTER (
               WHERE NOT ai.is_deleted AND ai.strength_value IS NOT NULL
           ) AS ingredients_with_strength
    FROM catalog_product_identities i
    LEFT JOIN catalog_active_ingredients ai ON ai.identity_id = i.id
    WHERE NOT i.is_deleted
    GROUP BY i.medication_id
), sellable_packs AS (
    SELECT mp.medication_id, COUNT(*) AS sellable_levels
    FROM medication_packaging mp
    WHERE NOT mp.is_deleted AND mp.is_sellable
    GROUP BY mp.medication_id
), pack_state AS (
    SELECT pi.medication_id,
           COUNT(*) FILTER (
               WHERE NOT pi.is_deleted AND pi.pack_size > 0 AND pi.base_unit_qty > 0
           ) AS identified_packs,
           COUNT(*) FILTER (
               WHERE NOT pi.is_deleted
                 AND (pi.primary_barcode_id IS NOT NULL OR pi.gtin IS NOT NULL)
           ) AS barcoded_packs
    FROM catalog_pack_identities pi
    GROUP BY pi.medication_id
), price_state AS (
    SELECT mp.medication_id,
           COUNT(DISTINCT pv.packaging_id) FILTER (
               WHERE pv.superseded_at IS NULL
                 AND pv.branch_id IS NULL
                 AND pv.selling_price > 0
                 AND pv.last_verified_at IS NOT NULL
           ) AS verified_price_packs
    FROM medication_packaging mp
    JOIN catalog_price_versions pv ON pv.packaging_id = mp.id
    WHERE NOT mp.is_deleted AND mp.is_sellable
    GROUP BY mp.medication_id
), current_fields AS (
    SELECT entity_kind, entity_id, field, value_state
    FROM catalog_field_provenance
    WHERE superseded_at IS NULL AND NOT is_deleted
)
SELECT
    m.id AS medication_id,
    m.trade_name,
    m.is_deleted,
    COALESCE(sp.sellable_levels, 0) AS sellable_levels,
    (
        i.id IS NOT NULL
        AND btrim(COALESCE(i.trade_name_en, '')) <> ''
        AND btrim(COALESCE(i.trade_name_ar, '')) <> ''
        AND btrim(COALESCE(i.scientific_name, '')) <> ''
        AND btrim(COALESCE(i.manufacturer, '')) <> ''
        AND btrim(COALESCE(i.classification, '')) <> ''
        AND btrim(COALESCE(i.dosage_form, '')) <> ''
        AND btrim(COALESCE(i.strength_text, '')) <> ''
        AND i.country_code IS NOT NULL
        AND COALESCE(ing.ingredients_with_strength, 0) > 0
    ) AS identity_complete,
    (
        COALESCE(sp.sellable_levels, 0) > 0
        AND COALESCE(ps.identified_packs, 0) >= COALESCE(sp.sellable_levels, 0)
    ) AS packaging_complete,
    (
        COALESCE(sp.sellable_levels, 0) > 0
        AND COALESCE(ps.barcoded_packs, 0) >= COALESCE(sp.sellable_levels, 0)
    ) AS barcode_complete,
    (
        COALESCE(sp.sellable_levels, 0) > 0
        AND COALESCE(pr.verified_price_packs, 0) >= COALESCE(sp.sellable_levels, 0)
    ) AS price_complete,
    COALESCE(ing.ingredients_with_strength, 0) AS ingredients_with_strength,
    (
        EXISTS (SELECT 1 FROM current_fields f
                WHERE f.entity_kind = 'product_identity' AND f.entity_id = i.id)
        AND NOT EXISTS (SELECT 1 FROM current_fields f
                        WHERE f.entity_kind = 'product_identity' AND f.entity_id = i.id
                          AND f.value_state <> 'verified')
    ) AS identity_verified,
    (
        EXISTS (SELECT 1 FROM catalog_pack_identities pi
                JOIN current_fields f ON f.entity_kind = 'pack_identity' AND f.entity_id = pi.id
                WHERE pi.medication_id = m.id AND NOT pi.is_deleted)
        AND NOT EXISTS (SELECT 1 FROM catalog_pack_identities pi
                        JOIN current_fields f ON f.entity_kind = 'pack_identity' AND f.entity_id = pi.id
                        WHERE pi.medication_id = m.id AND NOT pi.is_deleted
                          AND f.value_state <> 'verified')
    ) AS packaging_verified,
    (
        COALESCE(sp.sellable_levels, 0) > 0
        AND NOT EXISTS (
            SELECT 1 FROM catalog_pack_identities pi
            WHERE pi.medication_id = m.id AND NOT pi.is_deleted
              AND NOT EXISTS (
                  SELECT 1 FROM current_fields f
                  WHERE f.entity_kind = 'pack_identity' AND f.entity_id = pi.id
                    AND f.field IN ('gtin', 'barcode') AND f.value_state = 'verified'
              )
        )
    ) AS barcode_verified,
    (
        COALESCE(sp.sellable_levels, 0) > 0
        AND NOT EXISTS (
            SELECT 1 FROM medication_packaging mp
            WHERE mp.medication_id = m.id AND NOT mp.is_deleted AND mp.is_sellable
              AND NOT EXISTS (
                  SELECT 1 FROM catalog_price_versions pv
                  JOIN current_fields f
                    ON f.entity_kind = 'price' AND f.entity_id = pv.id
                       AND f.field = 'selling_price' AND f.value_state = 'verified'
                  WHERE pv.packaging_id = mp.id AND pv.superseded_at IS NULL
              )
        )
    ) AS price_verified
FROM medications m
LEFT JOIN catalog_product_identities i ON i.medication_id = m.id AND NOT i.is_deleted
LEFT JOIN ingredient_state ing ON ing.medication_id = m.id
LEFT JOIN sellable_packs sp ON sp.medication_id = m.id
LEFT JOIN pack_state ps ON ps.medication_id = m.id
LEFT JOIN price_state pr ON pr.medication_id = m.id
WHERE NOT m.is_deleted;

-- ============================================================================
-- 12) Backfill — DERIVED from rows already present, never invented.
--     (On an empty database this writes nothing, which is why the existing
--     test fixtures keep their legacy write paths.)
-- ============================================================================
INSERT INTO catalog_product_identities (
    medication_id, trade_name_en, trade_name_ar, scientific_name, manufacturer,
    classification, dosage_form, route, strength_text, eda_registration_no, identity_source
)
SELECT m.id, m.trade_name, m.trade_name_ar, m.scientific_name, m.manufacturer,
       m.drug_class, m.dosage_form, m.route, m.strength, m.eda_registration_no, 'backfill'
FROM medications m
WHERE NOT m.is_deleted
ON CONFLICT (medication_id) DO NOTHING;

-- The first price version per pack is the price the pack already carries; it is
-- NOT verified (last_verified_at stays NULL), so the dashboard says so instead
-- of claiming a review nobody performed.
INSERT INTO catalog_price_versions (
    packaging_id, branch_id, version_no, previous_selling_price, selling_price,
    price_source, effective_date, approved_kind, note
)
SELECT mp.id, NULL, 1, NULL, mp.selling_price, 'manual', CURRENT_DATE, 'system',
       'backfill from medication_packaging.selling_price'
FROM medication_packaging mp
WHERE NOT mp.is_deleted
  AND mp.selling_price IS NOT NULL
ORDER BY mp.id;

-- One definition per name, using the same folding as the medication name key.
-- The pre-flight below refuses BEFORE the index is built, so a real catalog that
-- holds two spellings of one trade name fails with the rows to merge instead of
-- a raw unique violation.
DO $$
DECLARE
    colliding bigint;
    sample text;
BEGIN
    SELECT count(*) INTO colliding
    FROM (
        SELECT medication_name_key_sql(trade_name_en) AS k
        FROM catalog_product_identities
        WHERE NOT is_deleted
        GROUP BY 1
        HAVING count(*) > 1
    ) c;

    IF colliding > 0 THEN
        SELECT string_agg(names, ' | ') INTO sample
        FROM (
            SELECT medication_name_key_sql(trade_name_en) AS k,
                   string_agg(trade_name_en, ' / ' ORDER BY trade_name_en) AS names
            FROM catalog_product_identities
            WHERE NOT is_deleted
            GROUP BY 1
            HAVING count(*) > 1
            ORDER BY 1
            LIMIT 10
        ) d;
        RAISE EXCEPTION
            'catalog_product_identities: % name key(s) collide (first ten: %). Merge or rename them, then re-run this migration. Nothing was committed.',
            colliding, sample;
    END IF;
END;
$$;

CREATE UNIQUE INDEX uq_catalog_identity_name_key
    ON catalog_product_identities(medication_name_key_sql(trade_name_en))
    WHERE NOT is_deleted;
