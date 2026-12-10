-- ============================================================================
-- WAVE "الإيصال القانوني" / slice A — credit notes, and a document that says
-- what it is.
--
-- The e-receipt outbox was sale-only: one row per invoice, no document type, so
-- a return could never be submitted to ETA as the credit note the tax chain
-- needs, and the receipt payload had no per-line item code.
--
-- This migration:
--   1) adds document_type ('receipt' | 'credit_note'), return_id, the original
--      receipt's ETA UUID for a credit note, and payload_version (1 = the old
--      sale-only shape, so an already-queued row stays readable);
--   2) replaces the "one row per invoice" constraint with two partial uniques:
--      ONE receipt per invoice, ONE credit note per return. A return repeats
--      invoice_id (it is against the same sale) and is keyed by its return.
--
-- Existing rows become document_type='receipt', payload_version=1 — no backfill
-- of content, because the payload they already carry is the version-1 shape.
-- ============================================================================

ALTER TABLE ereceipt_queue
    ADD COLUMN document_type     VARCHAR(20) NOT NULL DEFAULT 'receipt',
    ADD COLUMN return_id         UUID REFERENCES returns(id),
    ADD COLUMN original_eta_uuid VARCHAR(64),
    ADD COLUMN payload_version   INTEGER NOT NULL DEFAULT 1;

ALTER TABLE ereceipt_queue
    ADD CONSTRAINT chk_ereceipt_document_type CHECK (document_type IN ('receipt', 'credit_note')),
    -- A credit note is meaningless without the return it credits.
    ADD CONSTRAINT chk_ereceipt_credit_note_return CHECK (
        document_type <> 'credit_note' OR return_id IS NOT NULL
    ),
    ADD CONSTRAINT chk_ereceipt_payload_version CHECK (payload_version >= 1);

ALTER TABLE ereceipt_queue DROP CONSTRAINT uq_ereceipt_invoice;

CREATE UNIQUE INDEX uq_ereceipt_receipt_invoice
    ON ereceipt_queue(invoice_id)
    WHERE document_type = 'receipt' AND NOT is_deleted;

CREATE UNIQUE INDEX uq_ereceipt_credit_return
    ON ereceipt_queue(return_id)
    WHERE document_type = 'credit_note' AND NOT is_deleted;

CREATE INDEX idx_ereceipt_queue_return
    ON ereceipt_queue(return_id)
    WHERE return_id IS NOT NULL AND NOT is_deleted;
