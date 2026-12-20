-- 20261208000300_ledger_subtotal_invariant.sql
-- The reports assume invoices.subtotal = sum(invoice_items.line_total - invoice_items.tax_amount)
-- and returns.subtotal = sum(return_items.line_total - return_items.tax_amount).
-- Nothing enforced it: an import or a hand-edited row splits the summary from
-- the per-item table by the whole VAT amount, silently.
--
-- A CHECK cannot span rows, so this is a pair of DEFERRABLE constraint triggers
-- on each side, checked at COMMIT (the parent row is written before its items in
-- the same transaction). Both write paths build the figures from the same
-- numbers, so a correct sale or credit note passes unchanged; anything that
-- makes them disagree raises check_violation and rolls the transaction back.
--
-- Existing rows are NOT validated here (a constraint trigger only fires on new
-- writes). ledger_subtotal_mismatches() lists any row already split, so a dirty
-- database can be found and repaired deliberately instead of blocking deploy.

CREATE OR REPLACE FUNCTION check_invoice_subtotal(p_id UUID) RETURNS void AS $$
DECLARE
    declared NUMERIC(12, 2);
    computed NUMERIC(12, 2);
BEGIN
    SELECT subtotal INTO declared FROM invoices WHERE id = p_id;
    IF declared IS NULL THEN
        RETURN;  -- the invoice is gone in this transaction; nothing to check
    END IF;
    SELECT COALESCE(SUM(line_total - tax_amount), 0) INTO computed
      FROM invoice_items WHERE invoice_id = p_id AND is_deleted = FALSE;
    IF declared <> computed THEN
        RAISE EXCEPTION 'invoice % subtotal % does not equal the net of its lines %',
            p_id, declared, computed USING ERRCODE = 'check_violation';
    END IF;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION check_return_subtotal(p_id UUID) RETURNS void AS $$
DECLARE
    declared NUMERIC(12, 2);
    computed NUMERIC(12, 2);
BEGIN
    SELECT subtotal INTO declared FROM returns WHERE id = p_id;
    IF declared IS NULL THEN
        RETURN;
    END IF;
    SELECT COALESCE(SUM(line_total - tax_amount), 0) INTO computed
      FROM return_items WHERE return_id = p_id AND is_deleted = FALSE;
    IF declared <> computed THEN
        RAISE EXCEPTION 'return % subtotal % does not equal the net of its lines %',
            p_id, declared, computed USING ERRCODE = 'check_violation';
    END IF;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION trg_invoices_subtotal() RETURNS trigger AS $$
BEGIN
    PERFORM check_invoice_subtotal(COALESCE(NEW.id, OLD.id));
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION trg_invoice_items_subtotal() RETURNS trigger AS $$
BEGIN
    PERFORM check_invoice_subtotal(COALESCE(NEW.invoice_id, OLD.invoice_id));
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION trg_returns_subtotal() RETURNS trigger AS $$
BEGIN
    PERFORM check_return_subtotal(COALESCE(NEW.id, OLD.id));
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION trg_return_items_subtotal() RETURNS trigger AS $$
BEGIN
    PERFORM check_return_subtotal(COALESCE(NEW.return_id, OLD.return_id));
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

CREATE CONSTRAINT TRIGGER trg_invoices_subtotal_check
    AFTER INSERT OR UPDATE ON invoices
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION trg_invoices_subtotal();

CREATE CONSTRAINT TRIGGER trg_invoice_items_subtotal_check
    AFTER INSERT OR UPDATE OR DELETE ON invoice_items
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION trg_invoice_items_subtotal();

CREATE CONSTRAINT TRIGGER trg_returns_subtotal_check
    AFTER INSERT OR UPDATE ON returns
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION trg_returns_subtotal();

CREATE CONSTRAINT TRIGGER trg_return_items_subtotal_check
    AFTER INSERT OR UPDATE OR DELETE ON return_items
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION trg_return_items_subtotal();

CREATE OR REPLACE FUNCTION ledger_subtotal_mismatches()
RETURNS TABLE (kind TEXT, id UUID, declared NUMERIC, computed NUMERIC) AS $$
    SELECT 'invoice', i.id, i.subtotal,
           COALESCE((SELECT SUM(ii.line_total - ii.tax_amount) FROM invoice_items ii
                      WHERE ii.invoice_id = i.id AND ii.is_deleted = FALSE), 0)
      FROM invoices i
     WHERE i.subtotal <> COALESCE((SELECT SUM(ii.line_total - ii.tax_amount)
                                     FROM invoice_items ii
                                    WHERE ii.invoice_id = i.id AND ii.is_deleted = FALSE), 0)
    UNION ALL
    SELECT 'return', r.id, r.subtotal,
           COALESCE((SELECT SUM(ri.line_total - ri.tax_amount) FROM return_items ri
                      WHERE ri.return_id = r.id AND ri.is_deleted = FALSE), 0)
      FROM returns r
     WHERE r.subtotal <> COALESCE((SELECT SUM(ri.line_total - ri.tax_amount)
                                     FROM return_items ri
                                    WHERE ri.return_id = r.id AND ri.is_deleted = FALSE), 0);
$$ LANGUAGE sql STABLE;
