-- 20261210001000_till_printers_down.sql
-- Reverses the per-till printer routing migration.
--
-- DESTRUCTIVE for configuration only, not for money or stock: once the table is
-- gone, every till prints on the device printer_host from .env (or the
-- per-request override) again, so a second counter goes back to printing on the
-- first till's printer. Export the rows first if more than one till has its own
-- printer.

DROP TRIGGER IF EXISTS trg_till_printers_touch ON till_printers;
DROP INDEX IF EXISTS uq_till_printers_address;
DROP TABLE IF EXISTS till_printers;
