-- 20261128000300_ddi_audit_log_down.sql
DROP TRIGGER  IF EXISTS trg_ddi_audit_no_modify ON ddi_audit_log;
DROP FUNCTION IF EXISTS ddi_audit_no_modify();
DROP INDEX    IF EXISTS idx_ddi_audit_token;
DROP INDEX    IF EXISTS idx_ddi_audit_invoice;
DROP INDEX    IF EXISTS idx_ddi_audit_actor;
DROP INDEX    IF EXISTS idx_ddi_audit_event;
DROP INDEX    IF EXISTS idx_ddi_audit_branch_time;
DROP TABLE    IF EXISTS ddi_audit_log;
