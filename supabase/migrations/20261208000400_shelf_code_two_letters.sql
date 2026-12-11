-- 20261208000400_shelf_code_two_letters.sql
-- A real pharmacy shelves by aisle + rack: AA1, AB1, AB2, AB12. The shelf-code
-- contract was ^[A-Z][1-9][0-9]?$ (one letter + 1..99), so 33,296 rows of a real
-- 33,374-row catalog import were rejected as invalid_shelf. Widened to
-- ^[A-Z]{1,2}[1-9][0-9]?$: every existing code stays valid, and the two-letter
-- form is now legal. Mirrors inventory_service.normalize_shelf_location and
-- packages/shared/src/shelf_location_vectors.json.

ALTER TABLE branch_inventory DROP CONSTRAINT IF EXISTS chk_shelf_format;

ALTER TABLE branch_inventory
  ADD CONSTRAINT chk_shelf_format
  CHECK (shelf_location IS NULL OR shelf_location ~ '^[A-Z]{1,2}[1-9][0-9]?$');
