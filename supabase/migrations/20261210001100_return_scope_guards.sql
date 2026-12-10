-- 20261210001100_return_scope_guards.sql
-- Two invariants the credit-note chain depends on, enforced in the DATABASE
-- rather than only in return_service:
--
--   1. A return is booked in the branch that sold the invoice. A credit note
--      that names another branch would move stock and money across branches
--      while every row still satisfies its own foreign keys.
--   2. The quantity returned against an invoice line never exceeds the quantity
--      that line actually sold (counting the other, still-live return lines for
--      the same invoice line). Without this a credit note can refund more units
--      than the sale ever contained, which the ETA credit note would then carry
--      as a legal document.
--
-- Both were service-layer-only after slice A: a direct INSERT satisfied every
-- FK and every CHECK. Verified against 20261210000800: a 5-unit return against a
-- 2-unit sale, and a branch-B return against a branch-A invoice, were both
-- accepted by the database. They are refused here.
--
-- Scope: invoice-linked returns only. A return line with no invoice_item_id
-- cannot be attributed to a sold line, so it is left to the service (the branch
-- check still applies to its parent return).

CREATE OR REPLACE FUNCTION return_branch_guard() RETURNS trigger AS $$
DECLARE
    invoice_branch UUID;
BEGIN
    SELECT branch_id INTO invoice_branch
      FROM invoices
     WHERE id = NEW.original_invoice_id;

    IF invoice_branch IS NULL THEN
        RAISE EXCEPTION 'E-RET-010: the invoice a return credits does not exist'
            USING ERRCODE = 'check_violation';
    END IF;

    IF NEW.branch_id <> invoice_branch THEN
        RAISE EXCEPTION 'E-RET-011: a return must be booked in the branch that sold the invoice'
            USING ERRCODE = 'check_violation';
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_returns_branch_guard
    BEFORE INSERT OR UPDATE OF branch_id, original_invoice_id ON returns
    FOR EACH ROW EXECUTE FUNCTION return_branch_guard();

CREATE OR REPLACE FUNCTION return_item_scope_guard() RETURNS trigger AS $$
DECLARE
    return_branch UUID;
    invoice_id UUID;
    sold_qty DECIMAL(10,3);
    item_invoice UUID;
    already_returned DECIMAL(12,3);
BEGIN
    SELECT r.branch_id, r.original_invoice_id
      INTO return_branch, invoice_id
      FROM returns r
     WHERE r.id = NEW.return_id;

    IF return_branch IS NULL THEN
        RAISE EXCEPTION 'E-RET-012: the return a line belongs to does not exist'
            USING ERRCODE = 'check_violation';
    END IF;

    IF NEW.branch_id <> return_branch THEN
        RAISE EXCEPTION 'E-RET-013: a return line must belong to its return''s branch'
            USING ERRCODE = 'check_violation';
    END IF;

    IF NEW.invoice_item_id IS NULL THEN
        RETURN NEW;
    END IF;

    SELECT ii.invoice_id, ii.quantity
      INTO item_invoice, sold_qty
      FROM invoice_items ii
     WHERE ii.id = NEW.invoice_item_id;

    IF item_invoice IS NULL THEN
        RAISE EXCEPTION 'E-RET-014: the invoice line a return line credits does not exist'
            USING ERRCODE = 'check_violation';
    END IF;

    IF item_invoice <> invoice_id THEN
        RAISE EXCEPTION
            'E-RET-015: a return line must credit a line of the invoice the return names'
            USING ERRCODE = 'check_violation';
    END IF;

    SELECT COALESCE(SUM(ri.quantity), 0)
      INTO already_returned
      FROM return_items ri
     WHERE ri.invoice_item_id = NEW.invoice_item_id
       AND ri.is_deleted = FALSE
       AND ri.id <> NEW.id;

    IF already_returned + NEW.quantity > sold_qty THEN
        RAISE EXCEPTION
            'E-RET-016: returning % would exceed the % sold on that invoice line (already returned: %)',
            NEW.quantity, sold_qty, already_returned
            USING ERRCODE = 'check_violation';
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_return_items_scope_guard
    BEFORE INSERT OR UPDATE OF quantity, invoice_item_id, return_id, branch_id ON return_items
    FOR EACH ROW EXECUTE FUNCTION return_item_scope_guard();
