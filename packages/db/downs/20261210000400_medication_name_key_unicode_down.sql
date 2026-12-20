-- Down for 20261210000400_medication_name_key_unicode.
--
-- WHAT 20261208000800 DID, AND WHAT ITS btrim() LINE MEANS ON EACH SERVER MAJOR.
--
-- 0500 wrote its strip set as
--   btrim(raw, E' \t\n\r\f\v' || chr(160))
-- and what that means depends on the major. Before PostgreSQL 17 there is no \v
-- escape in a string constant: an unrecognised backslash sequence is taken
-- literally, so that element was the LETTER v, not vertical tab. PostgreSQL 17
-- added \v as vertical tab - src/backend/parser/scan.l, the escape switch:
-- REL_16_STABLE has cases b, f, n, r, t and a default, REL_17_STABLE adds
-- case 'v': return '\v'; - so from 17 the same line is correct and strips VT.
--
-- Measured on PostgreSQL 16.2, which is where the letter-v reading applies:
--   btrim('vitamin', E' \t\n\r\f\v' || chr(160)) -> 'itamin'
--   encode(btrim(chr(11)||'Drug'||chr(11), E' \t\n\r\f\v' || chr(160))) -> 0b447275670b  (VT kept)
-- So on 16 and below, 0500 keyed every medication whose name began or ended with a
-- lowercase v without that v, and never stripped VT although Python's str.strip()
-- does. The shipping major is 17 - apps/api/tests/conftest.py requires it - so 0500
-- was never wrong in production. 20261210000400 rewrote the body for a different
-- reason (the wider Unicode set) and spells VT as chr(11) on the way.
--
-- THIS DOWN SPELLS VT AS chr(11), WHICH IS CORRECT ON EVERY MAJOR. On 17 it builds
-- exactly the set 0500 builds, so the difference is textual only; on 16 and below it
-- repairs the letter-v strip instead of reinstalling it. Why that matters there:
-- copying the line verbatim re-keys 'vPanadol' to 'panadol', a silent rewrite of a
-- stored key, and either collides with an existing 'Panadol' on
-- uq_medications_name_key, failing the rollback on a pharmacy's own catalogue, or -
-- with a single 'ventolin' row - leaves two live rows with the same visible name and
-- no error anywhere. Nothing depends on the quirk surviving a rollback on any major:
-- 20261210000400 re-keys every row on the way back up, so the up path recomputes
-- whatever the down leaves.
--
-- Consequence, stated plainly: this file is NOT a byte-exact inverse of
-- 20261208000800. It restores 0800's function with the strip set 0500 intended -
-- space, tab, CR, LF, FF, VT, NBSP - instead of whatever its source line happens to
-- produce on a given major. Behaviour matches 0500 exactly on PostgreSQL 17 and is
-- deliberately different on 16 and below. Everything else is copied verbatim from
-- 0500: the eleven folds, lower(), the re-key UPDATE, the
-- medications_set_name_key body (fill the key only when NULL) and the trigger
-- definition (BEFORE INSERT OR UPDATE OF trade_name, recreated so it cannot drift
-- from the function it calls).
--
-- The corrected body therefore strips exactly what 20261210000400 strips MINUS
-- the wider Unicode set it added (NEL, the information separators, OGHAM SPACE
-- MARK, EN QUAD..HAIR SPACE, LINE/PARAGRAPH SEPARATOR, NNBSP, MMSP, IDEOGRAPHIC
-- SPACE), and nothing else. Being a subset of that wider set, re-keying can only
-- split keys, never merge them: two names that collide under this set already
-- collide under 20261210000400's, which the unique index forbade.
--
-- Note for anyone running the suite against a rolled-back database: the VT case
-- agrees with Python on every major, but the 22 whitespace characters 20261210000400 added
-- (NEL, the information separators, OGHAM SPACE MARK, the EN QUAD..HAIR SPACE
-- run, LINE/PARAGRAPH SEPARATOR, NNBSP, MMSP, IDEOGRAPHIC SPACE) are absent from
-- this set by definition, so the SQL/Python parity test will still fail on them
-- until the up migration is re-applied. That is inherent to rolling back a
-- widening and is not something a down file can fix.
--
-- Nothing is dropped: the column, the partial unique index and both functions
-- belong to 20261208000800, and that migration's own down file removes them. This
-- file only has to leave the schema in the shape the 0500 down expects to find.

CREATE OR REPLACE FUNCTION medication_name_key_sql(raw text) RETURNS text
LANGUAGE plpgsql IMMUTABLE STRICT AS $$
DECLARE
    -- Same set Python's str.strip() removes: space, tab, CR, LF, FF, VT and
    -- NBSP. A bare btrim() takes spaces only, so ' Drug' and chr(9)||'Drug'
    -- would key differently from what the application writes.
    out_text text := btrim(
        raw,
        E' \t\n\r\f'
        -- VT is spelled chr(11), which is right on every major: before PostgreSQL
        -- 17, \v was not an escape and that element was the letter v; 17 added it.
        || chr(11) || chr(160)
    );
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

UPDATE medications SET name_key = medication_name_key_sql(trade_name);

CREATE OR REPLACE FUNCTION medications_set_name_key() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.name_key IS NULL THEN
        NEW.name_key := medication_name_key_sql(NEW.trade_name);
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_medications_name_key ON medications;
CREATE TRIGGER trg_medications_name_key
    BEFORE INSERT OR UPDATE OF trade_name ON medications
    FOR EACH ROW EXECUTE FUNCTION medications_set_name_key();
