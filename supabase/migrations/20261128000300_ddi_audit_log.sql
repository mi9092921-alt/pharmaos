-- 20261128000300_ddi_audit_log.sql
-- سجل تدقيق append-only لستة أحداث DDI.
-- مشغّل يمنع أي UPDATE أو DELETE — السجل لا يُعدّل أبداً.

CREATE TABLE ddi_audit_log (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    event_type      VARCHAR(40) NOT NULL
        CHECK (event_type IN (
            'DDI_ALERTS_SHOWN',
            'DDI_DECISION_RECORDED',
            'DDI_ACK_ISSUED',
            'DDI_REAUTH_FAILED',
            'DDI_ACK_REJECTED',
            'DDI_REAUTH_LOCKED'
        )),
    branch_id       UUID REFERENCES branches(id),
    actor_id        UUID REFERENCES users(id),    -- الفاعل المباشر
    delegate_id     UUID REFERENCES users(id),    -- المفوّض إن وجد
    review_id       UUID REFERENCES ddi_reviews(id),
    token_id        UUID REFERENCES ddi_ack_tokens(id),
    invoice_id      UUID REFERENCES invoices(id),
    fingerprint     VARCHAR(64),                  -- check_hash SHA-256 hex
    dataset_version VARCHAR(80),
    payload         JSONB NOT NULL DEFAULT '{}',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_ddi_audit_branch_time ON ddi_audit_log(branch_id, created_at DESC);
CREATE INDEX idx_ddi_audit_event       ON ddi_audit_log(event_type, created_at DESC);
CREATE INDEX idx_ddi_audit_actor       ON ddi_audit_log(actor_id, created_at DESC);
CREATE INDEX idx_ddi_audit_invoice     ON ddi_audit_log(invoice_id) WHERE invoice_id IS NOT NULL;
CREATE INDEX idx_ddi_audit_token       ON ddi_audit_log(token_id)   WHERE token_id IS NOT NULL;

-- مشغّل الحماية: append-only مطلق
CREATE OR REPLACE FUNCTION ddi_audit_no_modify()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'ddi_audit_log is append-only — no UPDATE or DELETE allowed (event_id=%)',
        COALESCE(OLD.id::text, '?');
END;
$$;
CREATE TRIGGER trg_ddi_audit_no_modify
    BEFORE UPDATE OR DELETE ON ddi_audit_log
    FOR EACH ROW EXECUTE FUNCTION ddi_audit_no_modify();
