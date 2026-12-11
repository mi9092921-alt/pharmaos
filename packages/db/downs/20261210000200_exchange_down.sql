-- 20261210000200_exchange_down.sql
-- Reverses the exchange migration.
--
-- Order matters: the exchange rows reference returns and invoices, and the
-- payments check constraint must lose 'exchange' only after no exchange payment
-- row exists — otherwise the ADD CONSTRAINT would fail on live data. The guard
-- below refuses the rollback while exchange rows or exchange payment lines are
-- still present, instead of silently corrupting the money ledger.
--
-- DESTRUCTIVE for the exchange feature: after this, returns.exchange_credit is
-- gone and an exchange can only be reconstructed from its return + invoice pair
-- in the audit log (exchange.created).

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM exchanges) THEN
        RAISE EXCEPTION
            'exchanges still reference this schema: export and delete exchanges before rolling back';
    END IF;
    IF EXISTS (SELECT 1 FROM payments WHERE method = 'exchange') THEN
        RAISE EXCEPTION
            'exchange payment lines still exist: reconcile them before rolling back';
    END IF;
END $$;

DROP TABLE IF EXISTS exchanges;

ALTER TABLE returns DROP CONSTRAINT IF EXISTS chk_return_exchange_credit;
ALTER TABLE returns DROP COLUMN IF EXISTS exchange_credit;

ALTER TABLE payments DROP CONSTRAINT chk_payment_method;
ALTER TABLE payments ADD CONSTRAINT chk_payment_method
    CHECK (method IN ('cash', 'card', 'store_credit', 'credit'));
