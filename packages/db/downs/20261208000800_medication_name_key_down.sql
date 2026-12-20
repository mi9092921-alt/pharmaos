-- Down for 20261208000800_medication_name_key.
--
-- Dropping the index and the column returns the schema to its pre-migration
-- shape. Nothing else referenced name_key, so no data is lost that the
-- application cannot rebuild from trade_name.
DROP TRIGGER IF EXISTS trg_medications_name_key ON medications;
DROP FUNCTION IF EXISTS medications_set_name_key();
DROP FUNCTION IF EXISTS medication_name_key_sql(text);
DROP INDEX IF EXISTS uq_medications_name_key;

ALTER TABLE medications DROP COLUMN IF EXISTS name_key;
