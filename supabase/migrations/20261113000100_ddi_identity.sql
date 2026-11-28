-- DDI identity mapping (offline runtime, no network lookups).
--
-- RxNorm/openFDA files remain the dataset source. These tables store the
-- reviewed bridge from a PharmaOS medication UUID to canonical ingredient
-- IDs, so POS does not infer ingredients from free-text names at checkout.

CREATE TABLE ddi_ingredients (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ingredient_id   VARCHAR(80) NOT NULL UNIQUE, -- e.g. ing_rxcui_19484
    rxcui           VARCHAR(20),
    name            VARCHAR(255) NOT NULL,
    tty             VARCHAR(10),
    identity_status VARCHAR(40) NOT NULL DEFAULT 'rxnorm_observed',

    is_deleted      BOOLEAN NOT NULL DEFAULT FALSE,
    sync_version    BIGINT NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by      UUID REFERENCES users(id),
    updated_by      UUID REFERENCES users(id)
);
CREATE TRIGGER trg_ddi_ingredients_touch BEFORE UPDATE ON ddi_ingredients
    FOR EACH ROW EXECUTE FUNCTION touch_row();

CREATE TABLE medication_ingredients (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    medication_id       UUID NOT NULL REFERENCES medications(id),
    ingredient_id       VARCHAR(80) NOT NULL REFERENCES ddi_ingredients(ingredient_id),
    strength_value      DECIMAL(14,6),
    strength_unit       VARCHAR(30),
    mapping_status      VARCHAR(30) NOT NULL DEFAULT 'pending_review',
    mapping_source      VARCHAR(80) NOT NULL,
    mapping_confidence  DECIMAL(5,4),

    is_deleted      BOOLEAN NOT NULL DEFAULT FALSE,
    sync_version    BIGINT NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by      UUID REFERENCES users(id),
    updated_by      UUID REFERENCES users(id),

    CONSTRAINT chk_medication_ingredient_status CHECK (
        mapping_status IN ('pending_review', 'reviewed', 'rejected')
    ),
    CONSTRAINT chk_medication_ingredient_confidence CHECK (
        mapping_confidence IS NULL OR (mapping_confidence >= 0 AND mapping_confidence <= 1)
    ),
    CONSTRAINT uq_medication_ingredient UNIQUE (medication_id, ingredient_id)
);
CREATE TRIGGER trg_medication_ingredients_touch BEFORE UPDATE ON medication_ingredients
    FOR EACH ROW EXECUTE FUNCTION touch_row();

CREATE INDEX idx_medication_ingredients_medication
    ON medication_ingredients(medication_id, ingredient_id)
    WHERE NOT is_deleted AND mapping_status = 'reviewed';
CREATE INDEX idx_medication_ingredients_ingredient
    ON medication_ingredients(ingredient_id, medication_id)
    WHERE NOT is_deleted AND mapping_status = 'reviewed';
