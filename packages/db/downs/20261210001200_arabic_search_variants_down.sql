-- Down for 20261210001200_arabic_search_variants.
DROP INDEX IF EXISTS idx_medications_scientific_squash;
DROP INDEX IF EXISTS idx_medications_name_ar_squash_trgm;
DROP INDEX IF EXISTS idx_medications_name_ar_squash;
DROP INDEX IF EXISTS idx_medications_trade_name_trgm;
DROP INDEX IF EXISTS idx_medications_search_squash_trgm;
DROP INDEX IF EXISTS idx_medications_search_squash;
ALTER TABLE medications
    DROP COLUMN IF EXISTS name_ar_squash,
    DROP COLUMN IF EXISTS search_squash,
    DROP COLUMN IF EXISTS search_fold;
DROP FUNCTION IF EXISTS arabic_search_squash(TEXT);
DROP FUNCTION IF EXISTS arabic_search_fold(TEXT);
