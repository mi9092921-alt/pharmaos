-- Widen the SQL name key to exactly what Python's str.strip() + str.casefold() do.
--
-- 20261208000800 mapped a narrow btrim() set - space, tab, CR, LF, FF, VT and
-- NBSP - and nothing else. Python strips every
-- character where str.isspace() is true, and the two disagree for U+0085,
-- U+001C-1F, U+1680, U+2000-200A, U+2028/29, U+202F, U+205F and U+3000, so a raw
-- INSERT of " Panadol" (EM SPACE) and an app insert of "Panadol" produced two
-- live rows with the same visible name.
--
-- The character list lives in ONE place in Python
-- (pharmaos_api.medication_names.STRIPPED_WHITESPACE); the same list is spelled
-- out below and tests/test_review3_hardening.py asserts the two agree character
-- by character, so a future drift fails a test instead of a unique index.
--
-- Folds: EXACTLY FIVE case-only disagreements between casefold() and lower() are
-- mapped below - µ (micro sign), ς (final sigma), ŉ, ǰ, and İ - because each one
-- would otherwise put two names the application calls identical into two rows.
-- They are the ones this migration fixes, and they are named in the fold list so
-- this comment and the code cannot disagree.
--
-- Everything else is deliberately NOT widened. Around 283 case-only disagreements
-- remain unmapped (Cherokee, the Greek variants ϐ ϑ ϕ ϖ ϰ ϱ ϵ, ΐ ΰ, the combining
-- ͅ, և, and others). Widening them changes which names collide, so it needs its
-- own data migration that can be reviewed on its own; doing it here would make a
-- whitespace fix silently rewrite the duplicate rule. Until then the SQL key is a
-- subset of casefold(): it never calls two names different that the application
-- calls the same, but it can still call two names different that casefold() would
-- merge, and that residual is this note.

CREATE OR REPLACE FUNCTION medication_name_key_sql(raw text) RETURNS text
LANGUAGE plpgsql IMMUTABLE STRICT AS $$
DECLARE
    out_text text := btrim(
        raw,
        E' \t\n\r\f'
        -- VT is spelled chr(11), which is right on every major: before PostgreSQL
        -- 17, \v was not an escape and that element was the letter v; 17 added it.
        || chr(11) || chr(160) || chr(133)                       -- NBSP, NEL
        || chr(28) || chr(29) || chr(30) || chr(31)   -- INFORMATION SEPARATORs
        || chr(5760)                                  -- OGHAM SPACE MARK
        || chr(8192) || chr(8193) || chr(8194) || chr(8195)
        || chr(8196) || chr(8197) || chr(8198) || chr(8199)
        || chr(8200) || chr(8201) || chr(8202)        -- EN QUAD .. HAIR SPACE
        || chr(8232) || chr(8233)                     -- LINE / PARAGRAPH SEPARATOR
        || chr(8239) || chr(8287) || chr(12288)       -- NNBSP, MMSP, IDEOGRAPHIC SPACE
    );
    pair record;
BEGIN
    FOR pair IN
        SELECT * FROM (VALUES
            ('ß', 'ss'), ('ẞ', 'ss'),
            ('ﬀ', 'ff'), ('ﬁ', 'fi'), ('ﬂ', 'fl'),
            ('ﬃ', 'ffi'), ('ﬄ', 'ffl'), ('ﬅ', 'st'), ('ﬆ', 'st'),
            ('ſ', 's'),
            (chr(181), chr(956)),                         -- µ MICRO SIGN -> μ
            (chr(962), chr(963)),                         -- ς final sigma -> σ
            (chr(329), chr(700) || 'n'),                  -- ŉ -> ʼn
            (chr(496), 'j' || chr(780)),                  -- ǰ -> j + CARON
            ('İ', 'i' || chr(775))                        -- İ -> i + DOT ABOVE
        ) AS m(from_ch, to_ch)
    LOOP
        out_text := replace(out_text, pair.from_ch, pair.to_ch);
    END LOOP;
    RETURN lower(out_text);
END;
$$;

-- Refuse BEFORE rewriting anything: two names that only differed by an exotic
-- space now share a key, and a silent UPDATE would surface as a raw unique
-- violation instead of a named error with the rows to fix.
DO $$
DECLARE
    colliding bigint;
    sample text;
BEGIN
    SELECT count(*) INTO colliding
    FROM (
        SELECT medication_name_key_sql(trade_name) AS k
        FROM medications
        WHERE is_deleted = false
        GROUP BY 1
        HAVING count(*) > 1
    ) c;

    SELECT string_agg(names, ' | ') INTO sample
    FROM (
        SELECT medication_name_key_sql(trade_name) AS k,
               string_agg(trade_name, ' / ' ORDER BY trade_name) AS names
        FROM medications
        WHERE is_deleted = false
        GROUP BY 1
        HAVING count(*) > 1
        ORDER BY 1
        LIMIT 10
    ) d;

    IF colliding > 0 THEN
        RAISE EXCEPTION
            'medication name_key: % key(s) collide once the unicode strip is applied (first ten: %). Merge or rename them, then re-run this migration. Nothing was committed.',
            colliding, sample;
    END IF;
END;
$$;

UPDATE medications SET name_key = medication_name_key_sql(trade_name);

-- Recompute on INSERT when the caller left the key NULL, and on an UPDATE of
-- trade_name when the caller did not supply a different key — so a raw UPDATE
-- cannot leave a stale key behind. An explicitly supplied key is never
-- overwritten.
CREATE OR REPLACE FUNCTION medications_set_name_key() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.name_key IS NULL
       OR (TG_OP = 'UPDATE' AND NEW.name_key IS NOT DISTINCT FROM OLD.name_key) THEN
        NEW.name_key := medication_name_key_sql(NEW.trade_name);
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_medications_name_key ON medications;
CREATE TRIGGER trg_medications_name_key
    BEFORE INSERT OR UPDATE OF trade_name ON medications
    FOR EACH ROW EXECUTE FUNCTION medications_set_name_key();
