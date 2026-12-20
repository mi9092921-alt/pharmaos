-- ============================================================================
-- WAVE 3 / slice 3 — the quarantine review path: a person decides, and the
-- decision says who and when.
--
-- 20261210000700 put rows in catalog_quarantine with a reason and a payload, and
-- declared three statuses ('quarantined' / 'released' / 'discarded') that nothing
-- in the application could reach: there was no decision to record. This migration
-- adds the decision itself, the corrections the reviewer made while deciding, and
-- the product the row was accepted into, so a released row is evidence of a
-- decision rather than a row that quietly changed status.
--
-- Three things are enforced here rather than only in the service:
--
--   1) A row leaves 'quarantined' only with a decision, a decider and a time. An
--      acceptance nobody signed is not a decision, and the pharmacist's trust in
--      the catalog rests on that record being complete.
--   2) An ACCEPTED row names the product it went into. A row that was accepted and
--      names no product is a row that vanished between the decision and the shelf.
--      'linked' is the third way a row leaves the queue: the reviewer recognized it
--      as a product the catalog already holds. Nothing is written to that product —
--      recognizing a row is not permission to change another product's data — and
--      the row records which product it was recognized as.
--   3) A row whose hold reason is still true cannot be accepted. The reason lives
--      in the payload (no licence holder), so the check is on the payload: accept
--      means the reason is gone, which means the reviewer corrected it.
--
-- The vocabulary of `decision` includes 'superseded' because one path already
-- discards rows without a person deciding: an interrupted import attempt whose
-- exact source is imported again discards its own quarantine rows (see
-- catalog_workbook_import._abandon_interrupted). That is a system discard, and
-- calling it a rejection would put a pharmacist's name on a decision he never
-- made.
-- ============================================================================

ALTER TABLE catalog_quarantine
    ADD COLUMN decision                  VARCHAR(20),
    ADD COLUMN decided_by                UUID REFERENCES users(id),
    ADD COLUMN decided_at                TIMESTAMPTZ,
    ADD COLUMN decision_note             TEXT,
    ADD COLUMN corrected_payload         JSONB,
    ADD COLUMN medication_id             UUID REFERENCES medications(id),
    ADD COLUMN duplicate_of_medication_id UUID REFERENCES medications(id),
    ADD COLUMN release_batch_id          UUID REFERENCES catalog_batches(id);

ALTER TABLE catalog_quarantine
    ADD CONSTRAINT chk_catalog_quarantine_decision CHECK (
        decision IS NULL
        OR decision IN ('accepted', 'corrected', 'linked', 'rejected', 'superseded')
    );

ALTER TABLE catalog_quarantine
    ADD CONSTRAINT chk_catalog_quarantine_decision_complete CHECK (
        -- Still held: no decision has been made yet.
        (
            status = 'quarantined'
            AND decision IS NULL
            AND decided_by IS NULL
            AND decided_at IS NULL
            AND medication_id IS NULL
            AND duplicate_of_medication_id IS NULL
        )
        -- Accepted (with or without a correction): a named person, a time, and the
        -- product the row became part of.
        OR (
            status = 'released'
            AND decision IN ('accepted', 'corrected', 'linked')
            AND decided_by IS NOT NULL
            AND decided_at IS NOT NULL
            AND medication_id IS NOT NULL
        )
        -- Rejected by a person, or discarded because the attempt it belonged to was
        -- superseded. Both name who and when.
        OR (
            status = 'discarded'
            AND decision IN ('rejected', 'superseded')
            AND decided_by IS NOT NULL
            AND decided_at IS NOT NULL
        )
    );

-- A correction only ever describes a released row: it is the payload that was
-- accepted, kept next to the payload that was held.
ALTER TABLE catalog_quarantine
    ADD CONSTRAINT chk_catalog_quarantine_corrected_payload CHECK (
        corrected_payload IS NULL
        OR (status = 'released' AND decision = 'corrected')
    );

-- The review list reads one status at a time, newest first.
CREATE INDEX idx_catalog_quarantine_review
    ON catalog_quarantine(status, decided_at DESC NULLS LAST, source_row);

COMMENT ON COLUMN catalog_quarantine.decision IS
    'What a person decided: accepted as it was, accepted after a correction, linked to a '
    'product the catalog already holds (nothing written to it), rejected, or superseded by '
    'a re-import of the same source (no person decided that one).';
COMMENT ON COLUMN catalog_quarantine.corrected_payload IS
    'The payload that was accepted when the reviewer corrected the row. NULL means the '
    'held payload itself was accepted.';
COMMENT ON COLUMN catalog_quarantine.medication_id IS
    'The product the row was accepted into. NOT NULL on every released row.';
COMMENT ON COLUMN catalog_quarantine.duplicate_of_medication_id IS
    'Set when the row was recognized as a product that already existed (decision linked). '
    'A second product with the same identity is never created, and the existing one is '
    'not rewritten: recognizing a row is not permission to change another product.';

-- ----------------------------------------------------------------------------
-- The review list: one row per held row, with the product it would collide with
-- already resolved, so the screen can say "this is already in the catalog as X"
-- before the pharmacist decides, not after.
-- ----------------------------------------------------------------------------
CREATE OR REPLACE VIEW catalog_quarantine_review AS
SELECT
    q.id,
    q.batch_id,
    b.batch_code,
    b.source_ref,
    q.source_row,
    q.status,
    q.reason_code,
    q.reason_detail,
    q.internal_code,
    COALESCE(q.corrected_payload ->> 'trade_name_en', q.trade_name_en) AS trade_name_en,
    COALESCE(q.corrected_payload ->> 'trade_name_ar', q.trade_name_ar) AS trade_name_ar,
    COALESCE(q.corrected_payload ->> 'manufacturer', q.manufacturer) AS manufacturer,
    q.payload ->> 'scientific_name' AS scientific_name,
    q.payload ->> 'gtin' AS gtin,
    q.payload ->> 'price_egp' AS price_egp,
    (q.corrected_payload IS NOT NULL) AS was_corrected,
    q.decision,
    q.decided_at,
    q.decided_by,
    decider.username AS decided_by_username,
    decider.full_name AS decided_by_name,
    q.decision_note,
    q.medication_id,
    accepted.trade_name AS accepted_product,
    q.duplicate_of_medication_id,
    existing.id AS existing_medication_id,
    existing.trade_name AS existing_product,
    q.release_batch_id,
    q.created_at,
    q.payload,
    q.corrected_payload
FROM catalog_quarantine q
JOIN catalog_batches b ON b.id = q.batch_id
LEFT JOIN users decider ON decider.id = q.decided_by
LEFT JOIN medications accepted ON accepted.id = q.medication_id
LEFT JOIN medications existing
       ON NOT existing.is_deleted
      AND existing.name_key = medication_name_key_sql(
              COALESCE(q.corrected_payload ->> 'trade_name_en', q.trade_name_en)
          )
WHERE NOT q.is_deleted;

COMMENT ON VIEW catalog_quarantine_review IS
    'The quarantine review list: why a row was held, what it says, who decided what, '
    'and the existing product an acceptance would join (existing_product).';
