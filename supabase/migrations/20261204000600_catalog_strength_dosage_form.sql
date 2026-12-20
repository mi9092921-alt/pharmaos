-- 20261204000600_catalog_strength_dosage_form.sql
-- WAVE 1 (safety, R-02): the catalog had no strength / dosage-form identity, so
-- "alternatives" could only be matched on the active ingredient. Add the two
-- identity attributes as NULLABLE free text. No values are invented for existing
-- rows: NULL means "unknown", and the substitution logic treats unknown as
-- "needs pharmacist review", never as equivalent.
--
-- strength    e.g. '500 mg', '10 mg/5 ml'   (as printed on the pack)
-- dosage_form e.g. 'tablet', 'syrup'        (as printed on the pack)

ALTER TABLE medications
    ADD COLUMN IF NOT EXISTS strength    VARCHAR(50),
    ADD COLUMN IF NOT EXISTS dosage_form VARCHAR(50);
