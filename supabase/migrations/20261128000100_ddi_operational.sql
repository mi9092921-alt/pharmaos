-- 20261128000100_ddi_operational.sql
-- جداول مسار الإقرار: أسباب التجاوز، إقرارات الصيدلاني، توكنات أحادية الاستخدام.
-- كل هجرة مصحوبة بملف _down واختبار up/down قبل الدمج.

-- أسباب التجاوز (كود مرجعي للإقرار)
CREATE TABLE ddi_override_reasons (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    code        VARCHAR(80)  NOT NULL UNIQUE,
    label_ar    VARCHAR(255) NOT NULL,
    label_en    VARCHAR(255) NOT NULL,
    applies_to  VARCHAR(20)  NOT NULL DEFAULT 'all'
        CHECK (applies_to IN ('major', 'contraindicated', 'all')),
    is_active   BOOLEAN      NOT NULL DEFAULT TRUE,
    is_deleted  BOOLEAN      NOT NULL DEFAULT FALSE,
    sync_version BIGINT      NOT NULL DEFAULT 0,
    created_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    created_by  UUID REFERENCES users(id),
    updated_by  UUID REFERENCES users(id)
);
CREATE TRIGGER trg_ddi_override_reasons_touch BEFORE UPDATE ON ddi_override_reasons
    FOR EACH ROW EXECUTE FUNCTION touch_row();

-- بيانات أولية لأسباب التجاوز
INSERT INTO ddi_override_reasons (code, label_ar, label_en, applies_to) VALUES
('pharmacist_clinical_judgment',   'تقدير صيدلاني سريري موثق',         'Documented pharmacist clinical judgment',     'all'),
('no_safer_alternative',           'لا بديل علاجي أكثر أمانًا متاح',  'No safer therapeutic alternative available', 'all'),
('benefit_outweighs_risk',         'الفائدة تتجاوز الخطر للمريض',      'Benefit outweighs risk for this patient',    'all'),
('monitoring_plan_in_place',       'خطة متابعة سريرية موضوعة',         'Clinical monitoring plan in place',          'all'),
('prescriber_aware_and_confirmed', 'الطبيب الواصف على علم وأكد',       'Prescriber is aware and has confirmed',      'major'),
('emergency_no_alternative',       'حالة طارئة ولا بديل آخر',          'Emergency: no alternative available',        'contraindicated')
ON CONFLICT (code) DO NOTHING;

-- إقرارات الصيدلاني (سجل القرارات)
CREATE TABLE ddi_reviews (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    branch_id        UUID NOT NULL REFERENCES branches(id),
    session_user_id  UUID NOT NULL REFERENCES users(id),
    issued_by        UUID NOT NULL REFERENCES users(id),
    fingerprint_kind VARCHAR(20) NOT NULL
        CHECK (fingerprint_kind IN ('full_check', 'basket_only')),
    fingerprint      VARCHAR(64) NOT NULL,   -- check_hash SHA-256 hex
    kind             VARCHAR(20) NOT NULL
        CHECK (kind IN ('alerts_ack', 'check_skipped')),
    decisions        JSONB       NOT NULL DEFAULT '[]',
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CONSTRAINT uq_ddi_review UNIQUE (branch_id, session_user_id, fingerprint_kind, fingerprint)
);
CREATE INDEX idx_ddi_reviews_fingerprint ON ddi_reviews(fingerprint, branch_id);
CREATE INDEX idx_ddi_reviews_session     ON ddi_reviews(session_user_id, created_at DESC);

-- توكنات الإقرار أحادية الاستخدام (TTL 10 دقائق)
CREATE TABLE ddi_ack_tokens (
    id                   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    review_id            UUID        NOT NULL REFERENCES ddi_reviews(id),
    token_hash           VARCHAR(64) NOT NULL UNIQUE,  -- SHA-256 hex للتوكن الخام فقط
    fingerprint_kind     VARCHAR(20) NOT NULL
        CHECK (fingerprint_kind IN ('full_check', 'basket_only')),
    fingerprint          VARCHAR(64) NOT NULL,
    kind                 VARCHAR(20) NOT NULL
        CHECK (kind IN ('alerts_ack', 'check_skipped')),
    issued_by            UUID        NOT NULL REFERENCES users(id),
    session_user_id      UUID        NOT NULL REFERENCES users(id),
    decisions            JSONB       NOT NULL DEFAULT '[]',
    expires_at           TIMESTAMPTZ NOT NULL,
    consumed_invoice_id  UUID        UNIQUE REFERENCES invoices(id),  -- FK يمنع ربط فاتورتين
    consumed_at          TIMESTAMPTZ,

    CONSTRAINT chk_token_consume_atomic CHECK (
        (consumed_at IS NULL AND consumed_invoice_id IS NULL) OR
        (consumed_at IS NOT NULL AND consumed_invoice_id IS NOT NULL)
    )
);
CREATE INDEX idx_ddi_ack_tokens_hash   ON ddi_ack_tokens(token_hash)
    WHERE consumed_at IS NULL;
CREATE INDEX idx_ddi_ack_tokens_review ON ddi_ack_tokens(review_id);
CREATE INDEX idx_ddi_ack_tokens_expiry ON ddi_ack_tokens(expires_at)
    WHERE consumed_at IS NULL;

-- مشغّل: يمنع تعديل consumed_at بعد ضبطه (NULL → قيمة فقط)
CREATE OR REPLACE FUNCTION ddi_ack_token_consume_guard()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.consumed_at IS NOT NULL AND NEW.consumed_at IS DISTINCT FROM OLD.consumed_at THEN
        RAISE EXCEPTION 'ddi_ack_tokens: consumed_at cannot be changed once set (token_id=%)', OLD.id;
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER trg_ddi_ack_token_consume_guard
    BEFORE UPDATE ON ddi_ack_tokens
    FOR EACH ROW EXECUTE FUNCTION ddi_ack_token_consume_guard();
