-- down for 20261208000100_mobile_devices_pairing.sql
DROP TABLE IF EXISTS mobile_audit_events;
DROP TABLE IF EXISTS device_sessions;
DROP TABLE IF EXISTS auth_nonces;
DROP TABLE IF EXISTS mobile_pairing_requests;
DROP TABLE IF EXISTS mobile_devices;
ALTER TABLE users DROP COLUMN IF EXISTS mobile_token_version;
