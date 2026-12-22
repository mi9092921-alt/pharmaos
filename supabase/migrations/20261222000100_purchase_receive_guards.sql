-- 20261222000100_purchase_receive_guards.sql
-- F-BIZ-002: strengthen purchase order receiving against duplicate/concurrent
-- receipts and inventory inflation.
--   1. Record payload_hash on purchase_receipt_keys so reusing a key with a
--      different payload fails loudly (409 SYNC_CONFLICT) instead of silently
--      returning the PO as if the new receipt succeeded.
--   2. Enforce qty_received <= qty_ordered at the database level so no race or
--      direct write can push received quantity past what was ordered.

ALTER TABLE purchase_receipt_keys
    ADD COLUMN IF NOT EXISTS payload_hash VARCHAR(64);

ALTER TABLE purchase_items
    DROP CONSTRAINT IF EXISTS chk_po_item_qty;

ALTER TABLE purchase_items
    ADD CONSTRAINT chk_po_item_qty
    CHECK (
        qty_ordered > 0
        AND qty_received >= 0
        AND qty_received <= qty_ordered
        AND unit_cost >= 0
    );
