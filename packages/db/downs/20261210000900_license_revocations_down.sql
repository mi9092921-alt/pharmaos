-- 20261210000900_license_revocations_down.sql
-- Reverses the licence-revocation migration.
--
-- Two things have to be undone, in this order: the widened status vocabulary
-- loses 'revoked' only after no license_state row still uses it, and the
-- revocation table is dropped only after the accepted notices have somewhere to
-- go. Both are guarded rather than discarded silently.
--
-- Why the guards: this table is the device's evidence that a licence was
-- withdrawn, and a durable copy also lives in pgdata (.license-revocations).
-- Dropping the rows here would let a re-imported older licence file put a
-- refunded licence back in force with nothing on the device to contradict it,
-- which is exactly what the migration exists to prevent.
--
-- DESTRUCTIVE for the revocation record once the guards pass: the accepted
-- notices then exist only in the pgdata copy and in the files the owner issued.

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM license_revocations) THEN
        RAISE EXCEPTION
            'license_revocations holds % accepted notice(s): export them before rolling back',
            (SELECT COUNT(*) FROM license_revocations);
    END IF;
    IF EXISTS (SELECT 1 FROM license_state WHERE status = 'revoked') THEN
        RAISE EXCEPTION
            'license_state is revoked: the pre-1200 status vocabulary cannot express it, '
            'and a re-issued licence file is the documented way out';
    END IF;
END $$;

DROP TRIGGER IF EXISTS trg_license_revocations_immutable ON license_revocations;
DROP INDEX IF EXISTS uq_license_revocations_license_id;
DROP TABLE IF EXISTS license_revocations;

-- Back to the vocabulary from 20260711002900_license_state.sql.
ALTER TABLE license_state DROP CONSTRAINT IF EXISTS chk_license_state_status;
ALTER TABLE license_state ADD CONSTRAINT chk_license_state_status CHECK (status IN (
    'unlicensed', 'active', 'grace', 'read_only',
    'clock_error', 'key_lost', 'error', 'tamper'));
