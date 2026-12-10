-- Down for 20261210000800_ereceipt_credit_notes.
--
-- Order matters: drop the partial uniques, then the credit-note rows (they
-- cannot exist under the old "one row per invoice" rule — the original sale
-- already holds that invoice_id), then restore uq_ereceipt_invoice, then the
-- columns.

DROP INDEX IF EXISTS idx_ereceipt_queue_return;
DROP INDEX IF EXISTS uq_ereceipt_credit_return;
DROP INDEX IF EXISTS uq_ereceipt_receipt_invoice;

-- A credit note has no place in the pre-migration model; remove those rows so
-- the restored unique constraint can hold. Receipt rows are untouched.
DELETE FROM ereceipt_queue WHERE document_type = 'credit_note';

ALTER TABLE ereceipt_queue
    ADD CONSTRAINT uq_ereceipt_invoice UNIQUE (invoice_id);

ALTER TABLE ereceipt_queue
    DROP CONSTRAINT IF EXISTS chk_ereceipt_payload_version,
    DROP CONSTRAINT IF EXISTS chk_ereceipt_credit_note_return,
    DROP CONSTRAINT IF EXISTS chk_ereceipt_document_type;

ALTER TABLE ereceipt_queue
    DROP COLUMN IF EXISTS payload_version,
    DROP COLUMN IF EXISTS original_eta_uuid,
    DROP COLUMN IF EXISTS return_id,
    DROP COLUMN IF EXISTS document_type;
