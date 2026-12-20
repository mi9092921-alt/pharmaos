-- 20261210001700_pin_trigger_search_path.sql
-- Trigger helpers must resolve their calls regardless of the caller's search_path.
--
-- Six plpgsql trigger functions call a sibling helper by unqualified name:
-- medications_set_name_key() and the four subtotal triggers call
-- medication_name_key_sql() / check_invoice_subtotal() / check_return_subtotal(),
-- and trg_normalize_shelf() calls normalize_shelf_code(). PL/pgSQL resolves a
-- name when the body is first compiled in a session, using whatever search_path
-- that session has. Under a pinned path the call cannot be found and the DML
-- aborts, not the trigger:
--
--   SET search_path = '';
--   INSERT INTO public.medications (trade_name, ...) VALUES (...);
--   ERROR:  function medication_name_key_sql(character varying) does not exist
--   CONTEXT:  PL/pgSQL function public.medications_set_name_key() line 5 at assignment
--
-- That path is not hypothetical: maintenance scripts, data migrations and any
-- restore or repair step that sets search_path to '' before touching rows all
-- run DML with an empty path. Pinning the path on the function itself makes the
-- body resolve the same way every time, whoever calls it, and is the documented
-- way to harden a trigger function against a caller's path.
--
-- pg_temp is listed explicitly and last, so a temporary table cannot shadow a
-- public relation inside these bodies (PostgreSQL searches pg_temp first when it
-- is not named). The bodies themselves are untouched.

ALTER FUNCTION medications_set_name_key()    SET search_path = public, pg_temp;
ALTER FUNCTION trg_invoices_subtotal()       SET search_path = public, pg_temp;
ALTER FUNCTION trg_invoice_items_subtotal()  SET search_path = public, pg_temp;
ALTER FUNCTION trg_returns_subtotal()        SET search_path = public, pg_temp;
ALTER FUNCTION trg_return_items_subtotal()   SET search_path = public, pg_temp;
ALTER FUNCTION trg_normalize_shelf()         SET search_path = public, pg_temp;
