-- Down for 20261210001100_return_scope_guards.
-- Drops the two credit-note scope guards. Nothing else in the schema depends on
-- them: they only refuse rows the service layer already refuses.

DROP TRIGGER IF EXISTS trg_return_items_scope_guard ON return_items;
DROP FUNCTION IF EXISTS return_item_scope_guard();

DROP TRIGGER IF EXISTS trg_returns_branch_guard ON returns;
DROP FUNCTION IF EXISTS return_branch_guard();
