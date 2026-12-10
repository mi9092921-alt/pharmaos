-- Duplicate trade names: one key column, one partial unique index.
--
-- The application builds the key with trade_name.strip().casefold()
-- (pharmaos_api/medication_names.py). Postgres cannot reproduce casefold(), and
-- lower() is not a substitute in either direction:
--   lower('Straße')  = 'straße'    lower('STRASSE') = 'strasse'
--     -> a lower()-keyed index would accept a pair the application calls one name
--   lower('İstanbul') = 'istanbul' casefold -> 'i̇stanbul'
--     -> it would reject a legitimate insert, as a raw unique violation
-- So the backfill below maps exactly the characters where the two disagree and
-- reports how many rows it had to touch. It never silently merges: rows that
-- collide once keyed stop the migration with the count and the first ten names.
--
-- The runner applies each migration inside one transaction, so an exception here
-- leaves the schema exactly as it was.

CREATE FUNCTION medication_name_key_sql(raw text) RETURNS text
LANGUAGE plpgsql IMMUTABLE STRICT AS $$
DECLARE
    -- Same set Python's str.strip() removes: space, tab, CR, LF, FF, VT and
    -- NBSP. A bare btrim() takes spaces only, so ' Drug' and chr(9)||'Drug'
    -- would key differently from what the application writes.
    out_text text := btrim(raw, E' \t\n\r\f\v' || chr(160));
    pair record;
BEGIN
    FOR pair IN
        SELECT * FROM (VALUES
            ('ß', 'ss'), ('ẞ', 'ss'),
            ('ﬀ', 'ff'), ('ﬁ', 'fi'), ('ﬂ', 'fl'),
            ('ﬃ', 'ffi'), ('ﬄ', 'ffl'), ('ﬅ', 'st'), ('ﬆ', 'st'),
            ('ſ', 's'),
            ('İ', 'i' || chr(775))          -- i + COMBINING DOT ABOVE
        ) AS m(from_ch, to_ch)
    LOOP
        out_text := replace(out_text, pair.from_ch, pair.to_ch);
    END LOOP;
    RETURN lower(out_text);
END;
$$;

ALTER TABLE medications ADD COLUMN name_key text;

UPDATE medications SET name_key = medication_name_key_sql(trade_name);

DO $$
DECLARE
    reviewed bigint;
    colliding bigint;
    sample text;
BEGIN
    SELECT count(*) INTO reviewed
    FROM medications
    WHERE btrim(trade_name) ~ '[ßẞﬀ-ﬅﬆİſ]';

    RAISE NOTICE 'medication name_key review: % row(s) carried a character where lower() and casefold() disagree; keyed with the casefold spelling', reviewed;

    -- The count is the real number of colliding keys; the sample is only the
    -- first ten, so the message never understates the cleanup ahead.
    SELECT count(*) INTO colliding
    FROM (
        SELECT name_key
        FROM medications
        WHERE is_deleted = false
        GROUP BY name_key
        HAVING count(*) > 1
    ) c;

    SELECT string_agg(names, ' | ') INTO sample
    FROM (
        SELECT name_key, string_agg(trade_name, ' / ' ORDER BY trade_name) AS names
        FROM medications
        WHERE is_deleted = false
        GROUP BY name_key
        HAVING count(*) > 1
        ORDER BY name_key
        LIMIT 10
    ) d;

    IF colliding > 0 THEN
        RAISE EXCEPTION
            'medication name_key: % key(s) collide among live medications (first ten: %). Merge or rename them, then re-run this migration. Nothing was committed.',
            colliding, sample;
    END IF;
END;
$$;

ALTER TABLE medications ALTER COLUMN name_key SET NOT NULL;

-- The duplicate guard the application checks against: live rows only, so a
-- soft-deleted medication does not block its name from being reused.
CREATE UNIQUE INDEX uq_medications_name_key
    ON medications (name_key)
    WHERE is_deleted = false;

-- Every writer, including one that bypasses the ORM (a raw INSERT in a script or
-- a fixture), must land a key the index can see. The trigger fills it only when
-- the caller left it NULL, so an application-computed key is never overwritten.
CREATE FUNCTION medications_set_name_key() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.name_key IS NULL THEN
        NEW.name_key := medication_name_key_sql(NEW.trade_name);
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER trg_medications_name_key
    BEFORE INSERT OR UPDATE OF trade_name ON medications
    FOR EACH ROW EXECUTE FUNCTION medications_set_name_key();
