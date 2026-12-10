-- 20261210001200_arabic_search_variants.sql
-- WAVE 3 / slice 1 — search that survives how a pharmacist actually types.
--
-- The counter problem: 25,889 of the imported products carry no GTIN, so they
-- cannot be scanned and the pharmacist types the name. The existing search folds
-- hamza forms, alef maqsura and taa marbuta through normalize_arabic(), which
-- covers three of the six ways the same pack gets typed. It does not cover a
-- missing or extra space, a stray hamza seat, Arabic-Indic digits, or a slipped
-- letter, and the fallbacks it does have are three separate queries whose result
-- order is alphabetical rather than by how well they matched.
--
-- What this migration adds, and what it deliberately does not touch:
--   * normalize_arabic() is UNCHANGED. search_vector and every index on it keep
--     their current behaviour, so the FTS path cannot drift when these rules
--     change. The new rules live in arabic_search_fold()/arabic_search_squash()
--     and in their own generated columns and indexes.
--   * two generated columns on medications: search_fold (folded, single-spaced)
--     and search_squash (folded, no spaces) over trade_name + trade_name_ar +
--     scientific_name. Generated, so no writer can forget them and a raw INSERT
--     cannot leave them stale.
--   * the indexes the new search layers need: a btree on search_squash for the
--     exact and prefix layers, GIN trigram on search_squash for substring and
--     similarity, GIN trigram on lower(trade_name) for Latin trade names (which
--     are never rewritten, only lowercased), and a btree on the folded
--     scientific name for the ingredient join behind "alternatives".
--
-- Numbers are not softened anywhere: a digit run in a query must match a whole
-- digit run in the product (the service layer enforces it), because 500 vs 1500
-- is a strength error, not a typo.

-- ============================================================================
-- 1) The fold. Mirrors pharmaos_api.services.arabic_search.fold() character for
--    character; tests/test_wave3_arabic_search.py pushes a sample table through
--    both and fails on any drift.
--    IMMUTABLE + PARALLEL SAFE so it can back generated columns and indexes.
-- ============================================================================
CREATE OR REPLACE FUNCTION arabic_search_fold(input TEXT)
RETURNS TEXT LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT lower(
    btrim(
      regexp_replace(
        translate(
          replace(
            regexp_replace(
              coalesce(input, ''),
              -- one pass for everything that carries no searchable meaning:
              -- tashkeel and Quranic marks (U+0610-061A, U+064B-065F, U+0670,
              -- U+06D6-06ED), tatweel U+0640, and the zero-width / bidi control
              -- characters a Word or PDF copy leaves behind.
              E'[\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed\u0640\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]',
              '',
              'g'
            ),
            -- the bare hamza is deleted outright (دواء and دوا are one word at
            -- the counter). It is deleted separately because translate() would
            -- otherwise delete by POSITION when its replacement string is
            -- shorter, which shifts every later mapping by one character.
            'ء',
            ''
          ),
          -- hamza forms and seats, taa marbuta, alef maqsura, and the
          -- Arabic-Indic digit sets. Every source character has exactly one
          -- replacement, so the mapping cannot shift out of alignment.
          'أإآٱٲٳؤئىة٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹',
          'ااااااوييه01234567890123456789'
        ),
        E'\\s+',
        ' ',
        'g'
      )
    )
  );
$$;

COMMENT ON FUNCTION arabic_search_fold(TEXT) IS
  'Comparison form for catalog search: hamza/alef/taa-marbuta/alef-maqsura folding, '
  'Arabic-Indic digits to ASCII, invisible characters removed, single spaces, lowercased. '
  'normalize_arabic() is unchanged and still backs search_vector.';

-- The space-free form: the layer that makes spaces optional. Both sides of every
-- comparison go through the same function, so "اموكسيسيلين 500" and
-- "اموكسيسيلين500" meet in the middle.
--
-- arabic_search_fold is called SCHEMA-QUALIFIED on purpose. This function is
-- used in an expression index (idx_medications_scientific_squash), and both
-- index build and pg_restore run with search_path pinned to pg_catalog
-- (RestrictSearchPath in index_build, and the dump preamble's
-- set_config('search_path', '', false)). A SQL function body is re-parsed
-- against that path when the planner inlines it, so an unqualified inner call
-- fails there with "function arabic_search_fold(text) does not exist" — the
-- migration could not create its own index, and a dump of the tree could not be
-- restored. Qualifying keeps the body inlinable, so nothing about the search
-- plan changes.
CREATE OR REPLACE FUNCTION arabic_search_squash(input TEXT)
RETURNS TEXT LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT replace(public.arabic_search_fold(input), ' ', '');
$$;

COMMENT ON FUNCTION arabic_search_squash(TEXT) IS
  'arabic_search_fold() with every space removed: the optional-space layer of catalog search.';

-- ============================================================================
-- 2) Generated columns. STORED so the index and the comparison can never see a
--    different value than a reader does, and so a raw INSERT/UPDATE outside the
--    application is still searchable.
-- ============================================================================
ALTER TABLE medications
    ADD COLUMN IF NOT EXISTS search_fold TEXT
        GENERATED ALWAYS AS (arabic_search_fold(
            coalesce(trade_name, '') || ' ' ||
            coalesce(trade_name_ar, '') || ' ' ||
            coalesce(scientific_name, '')
        )) STORED,
    ADD COLUMN IF NOT EXISTS search_squash TEXT
        GENERATED ALWAYS AS (arabic_search_squash(
            coalesce(trade_name, '') || ' ' ||
            coalesce(trade_name_ar, '') || ' ' ||
            coalesce(scientific_name, '')
        )) STORED,
    -- The Arabic trade name on its own, space-free and STORED. Stored, not an
    -- expression index, because the similarity and edit-distance layers run per
    -- row: re-evaluating the fold for 24,949 rows cost ~190ms even when the
    -- index could answer the question, and the planner rightly refused to pay it.
    ADD COLUMN IF NOT EXISTS name_ar_squash TEXT
        GENERATED ALWAYS AS (arabic_search_squash(coalesce(trade_name_ar, ''))) STORED;

COMMENT ON COLUMN medications.search_fold IS
  'arabic_search_fold() of trade_name + trade_name_ar + scientific_name. Read-only.';
COMMENT ON COLUMN medications.search_squash IS
  'Space-free search_fold. Read-only. The optional-space and substring layers compare against this.';
COMMENT ON COLUMN medications.name_ar_squash IS
  'Space-free folded Arabic trade name. Read-only. Similarity and edit distance compare against this.';

-- ============================================================================
-- 3) Indexes, one per search layer. Partial on NOT is_deleted because every
--    search query carries that predicate (the planner only uses a partial index
--    when it can prove the predicate holds).
-- ============================================================================
-- Exact and prefix layers (text_pattern_ops: the database locale is not C, so
-- the default operator class would refuse LIKE 'x%').
CREATE INDEX IF NOT EXISTS idx_medications_search_squash
    ON medications (search_squash text_pattern_ops)
    WHERE NOT is_deleted;

-- Substring and trigram-similarity layers.
CREATE INDEX IF NOT EXISTS idx_medications_search_squash_trgm
    ON medications USING GIN (search_squash gin_trgm_ops)
    WHERE NOT is_deleted;

-- Latin trade names: never rewritten by the fold, so they need their own trigram
-- index for the substring and typo layers ("augmentin", "AUGMENTIN").
CREATE INDEX IF NOT EXISTS idx_medications_trade_name_trgm
    ON medications USING GIN (lower(trade_name) gin_trgm_ops)
    WHERE NOT is_deleted;

-- The Arabic trade name on its own. The concatenated search_squash is right for
-- "does this query appear anywhere in this product", but it is the wrong string
-- for similarity and edit distance: a 12-letter query compared against a
-- 60-character concatenation is always "far". These two indexes give those
-- layers a short, correct field to measure.
CREATE INDEX IF NOT EXISTS idx_medications_name_ar_squash
    ON medications (name_ar_squash text_pattern_ops)
    WHERE NOT is_deleted;
CREATE INDEX IF NOT EXISTS idx_medications_name_ar_squash_trgm
    ON medications USING GIN (name_ar_squash gin_trgm_ops)
    WHERE NOT is_deleted;

-- The ingredient join behind "alternatives": candidates are found by folded
-- scientific name when medication_ingredients has no reviewed row for the item.
--
-- The expression is arabic_search_squash(scientific_name), NOT
-- arabic_search_squash(coalesce(scientific_name, '')). The function is not
-- strict and arabic_search_fold() already starts from coalesce(input, ''), so a
-- NULL scientific name folds to '' either way and the coalesce wrapper bought
-- nothing. It cost the index: an expression index is only usable when the
-- query's expression matches it, and services/catalog_alternatives.py passes the
-- column straight in (arabic_search_squash(alt.scientific_name)), so the wrapped
-- form never matched and the join fell back to a sequential scan (54.7ms on a
-- 24,949-row catalog, against 1.8ms through this index).
CREATE INDEX IF NOT EXISTS idx_medications_scientific_squash
    ON medications (arabic_search_squash(scientific_name))
    WHERE NOT is_deleted;
