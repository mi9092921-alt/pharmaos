-- 20261207000100_sale_line_unit_cost_snapshot.sql
-- COGS snapshot: every sale / return line freezes the unit cost (price of the
-- SMALLEST unit) it was costed at, at the moment it was written.
--
-- Why: profit reports used to read medication_batches.purchase_price at REPORT
-- time. Once a batch price can be corrected after receiving (PATCH
-- /inventory/batches/{id}), that silently rewrote the cost of every invoice
-- already sold from the batch — including periods that were already closed.
-- A cost basis is a historical fact; it must not move when a price is edited.
--
-- unit_cost keeps the same precision as medication_batches.purchase_price
-- (NUMERIC(14,4)); money TOTALS stay at 2 decimals.
--
-- Backfill (best available truth, computed in this one transaction):
--   invoice_items : the batch price that was in force when the invoice was
--                   created. If the batch price was edited AFTER the sale, the
--                   earliest later edit's audited old_purchase_price is that
--                   in-force price; otherwise the current batch price is.
--   return_items  : the original sale line's unit_cost (the returned units cost
--                   exactly what the sale was costed at); fallback = the
--                   return batch's own price for lines with no origin line.
-- The row-touch triggers fire as usual (updated_at / sync_version move), which
-- is correct: these rows did change.

ALTER TABLE invoice_items ADD COLUMN unit_cost NUMERIC(14, 4);
ALTER TABLE return_items  ADD COLUMN unit_cost NUMERIC(14, 4);

UPDATE invoice_items ii
SET unit_cost = COALESCE(
    (
        SELECT (a.metadata ->> 'old_purchase_price')::NUMERIC
        FROM audit_logs a
        WHERE a.action = 'settings.changed'
          AND a.entity_type = 'batch'
          AND a.entity_id = ii.batch_id
          AND a.metadata ->> 'scope' = 'batch_purchase_price'
          AND a.metadata ->> 'old_purchase_price' IS NOT NULL
          AND a.created_at > (SELECT i.created_at FROM invoices i WHERE i.id = ii.invoice_id)
        ORDER BY a.created_at ASC
        LIMIT 1
    ),
    (SELECT b.purchase_price FROM medication_batches b WHERE b.id = ii.batch_id)
);

UPDATE return_items ri
SET unit_cost = COALESCE(
    (SELECT ii.unit_cost FROM invoice_items ii WHERE ii.id = ri.invoice_item_id),
    (SELECT b.purchase_price FROM medication_batches b WHERE b.id = ri.batch_id)
);

-- Both batch_id columns are NOT NULL FKs, so every row is now filled.
ALTER TABLE invoice_items ALTER COLUMN unit_cost SET NOT NULL;
ALTER TABLE return_items  ALTER COLUMN unit_cost SET NOT NULL;
ALTER TABLE invoice_items
    ADD CONSTRAINT chk_invoice_items_unit_cost_nonneg CHECK (unit_cost >= 0);
ALTER TABLE return_items
    ADD CONSTRAINT chk_return_items_unit_cost_nonneg CHECK (unit_cost >= 0);
