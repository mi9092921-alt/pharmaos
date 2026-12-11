-- 20261210001700_pin_trigger_search_path_down.sql
-- Reverses the trigger search_path pinning: each function goes back to inheriting
-- the caller's search_path (no proconfig), which is the state the six trigger
-- functions were created in.
--
-- Nothing is dropped and no data is touched; this down only restores the previous
-- function configuration.

ALTER FUNCTION medications_set_name_key()    RESET search_path;
ALTER FUNCTION trg_invoices_subtotal()       RESET search_path;
ALTER FUNCTION trg_invoice_items_subtotal()  RESET search_path;
ALTER FUNCTION trg_returns_subtotal()        RESET search_path;
ALTER FUNCTION trg_return_items_subtotal()   RESET search_path;
ALTER FUNCTION trg_normalize_shelf()         RESET search_path;
