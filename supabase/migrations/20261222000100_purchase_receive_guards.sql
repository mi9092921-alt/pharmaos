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
    ) NOT VALID;

-- NOT VALID still enforces the rule on every new or updated row. Older rows may
-- already break it (the receive bug fixed here); inventory is never rewritten
-- silently, so they are reported and the constraint is validated only when clean.
DO $$
DECLARE
    bad BIGINT;
BEGIN
    SELECT count(*) INTO bad
    FROM purchase_items
    WHERE NOT (qty_ordered > 0 AND qty_received >= 0
               AND qty_received <= qty_ordered AND unit_cost >= 0);

    IF bad = 0 THEN
        ALTER TABLE purchase_items VALIDATE CONSTRAINT chk_po_item_qty;
    ELSE
        RAISE WARNING 'chk_po_item_qty left NOT VALID: % purchase_items row(s) break it. Reconcile them, then run ALTER TABLE purchase_items VALIDATE CONSTRAINT chk_po_item_qty;', bad;
    END IF;
END
$$;
