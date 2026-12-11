-- 20261204000600_catalog_strength_dosage_form_down.sql
-- Drops the strength / dosage_form columns. Values entered since the up migration are LOST.

ALTER TABLE medications
    DROP COLUMN IF EXISTS dosage_form,
    DROP COLUMN IF EXISTS strength;
