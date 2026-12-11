-- down for 20261208000400_shelf_code_two_letters.sql
ALTER TABLE branch_inventory DROP CONSTRAINT IF EXISTS chk_shelf_format;
ALTER TABLE branch_inventory
  ADD CONSTRAINT chk_shelf_format
  CHECK (shelf_location IS NULL OR shelf_location ~ '^[A-Z][1-9][0-9]?$');
