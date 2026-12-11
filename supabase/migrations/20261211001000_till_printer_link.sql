-- 20261211001000_till_printer_link.sql
-- Tie each till's printer to the counter registry (docs/multi-till-lan-design-ar.md §7.4).
--
-- till_id arrived with the registry (…1500) but nothing read it: every lookup
-- stayed keyed on the address. That leaves one silent failure — when the router
-- hands a counter a new address, the counter loses its printer and the address it
-- left behind keeps a row pointing at a printer nobody is standing at, so the
-- next till to be given that address prints on the wrong paper. The registry link
-- is what makes the setting follow the counter; the address stays the fallback for
-- a caller that has not been named yet.

-- Backfill from the registry where the two rows describe the same counter.
UPDATE till_printers p
   SET till_id = t.id
  FROM tills t
 WHERE p.till_id IS NULL
   AND p.is_deleted = FALSE
   AND t.is_deleted = FALSE
   AND lower(t.client_address) = lower(p.client_address);

-- One live printer per counter. Without this the backfill above could leave two
-- rows for one till and the read path would pick one arbitrarily.
CREATE UNIQUE INDEX uq_till_printers_till
    ON till_printers (till_id)
    WHERE NOT is_deleted AND till_id IS NOT NULL;
