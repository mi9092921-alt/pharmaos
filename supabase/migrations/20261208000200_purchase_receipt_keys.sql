-- 20261208000200_purchase_receipt_keys.sql
-- Goods-in idempotency (audit finding: a double-click on Receive received the
-- same goods twice and invented stock the supplier never invoiced). The client's
-- key is written in the same transaction as the receipt, so
-- UNIQUE(purchase_order_id, key) turns the second attempt into a no-op answer
-- instead of a second batch, second stock movement and second PO increment.

CREATE TABLE purchase_receipt_keys (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    purchase_order_id UUID NOT NULL REFERENCES purchase_orders(id),
    key               VARCHAR(80) NOT NULL,
    is_deleted        BOOLEAN NOT NULL DEFAULT FALSE,
    sync_version      BIGINT NOT NULL DEFAULT 0,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by        UUID REFERENCES users(id),
    updated_by        UUID REFERENCES users(id),
    CONSTRAINT uq_purchase_receipt_key UNIQUE (purchase_order_id, key)
);

CREATE INDEX ix_purchase_receipt_keys_po ON purchase_receipt_keys (purchase_order_id);

CREATE TRIGGER trg_purchase_receipt_keys_touch
    BEFORE UPDATE ON purchase_receipt_keys
    FOR EACH ROW EXECUTE FUNCTION touch_row();
