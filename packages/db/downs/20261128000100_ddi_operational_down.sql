-- 20261128000100_ddi_operational_down.sql
DROP TRIGGER  IF EXISTS trg_ddi_ack_token_consume_guard ON ddi_ack_tokens;
DROP FUNCTION IF EXISTS ddi_ack_token_consume_guard();
DROP INDEX    IF EXISTS idx_ddi_ack_tokens_expiry;
DROP INDEX    IF EXISTS idx_ddi_ack_tokens_review;
DROP INDEX    IF EXISTS idx_ddi_ack_tokens_hash;
DROP TABLE    IF EXISTS ddi_ack_tokens;
DROP INDEX    IF EXISTS idx_ddi_reviews_session;
DROP INDEX    IF EXISTS idx_ddi_reviews_fingerprint;
DROP TABLE    IF EXISTS ddi_reviews;
DROP TRIGGER  IF EXISTS trg_ddi_override_reasons_touch ON ddi_override_reasons;
DROP TABLE    IF EXISTS ddi_override_reasons;
