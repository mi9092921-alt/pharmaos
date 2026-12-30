-- 20261222000100_purchase_receive_guards_down.sql
-- Reverses 20261222000100_purchase_receive_guards.sql.

ALTER TABLE purchase_items
    DROP CONSTRAINT IF EXISTS chk_po_item_qty;

ALTER TABLE purchase_items
    ADD CONSTRAINT chk_po_item_qty
    CHECK (qty_ordered > 0 AND qty_received >= 0 AND unit_cost >= 0);

ALTER TABLE purchase_receipt_keys
    DROP COLUMN IF EXISTS payload_hash;
