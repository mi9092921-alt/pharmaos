-- 20261113000100_ddi_identity_down.sql
DROP INDEX IF EXISTS idx_medication_ingredients_ingredient;
DROP INDEX IF EXISTS idx_medication_ingredients_medication;
DROP TRIGGER IF EXISTS trg_medication_ingredients_touch ON medication_ingredients;
DROP TABLE IF EXISTS medication_ingredients;
DROP TRIGGER IF EXISTS trg_ddi_ingredients_touch ON ddi_ingredients;
DROP TABLE IF EXISTS ddi_ingredients;
