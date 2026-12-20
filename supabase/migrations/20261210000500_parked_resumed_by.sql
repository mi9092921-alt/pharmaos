-- 20261210000500_parked_resumed_by.sql
-- WAVE 2 (B18 follow-up): who CLAIMED a parked cart when it was resumed.
--
-- Resuming is now an atomic claim (the cart is taken at resume time, not when
-- the sale completes), so two tills can never pull the same cart and ring it
-- twice. The claim has to be attributable: `resumed_by` is the user who took
-- it. `updated_by` cannot answer that question because the completion link
-- (resumed_invoice_id) rewrites it afterwards.
--
-- Nullable on purpose: rows resumed before this migration have no recorded
-- claimant, and a requeue clears the field again (status goes back to
-- 'parked'). No other column changes; the lifecycle CHECK constraint already
-- matches the parked -> resumed -> parked round trip, because it only requires
-- resumed_at to be present while the status is 'resumed'.

ALTER TABLE parked_sales
    ADD COLUMN resumed_by UUID REFERENCES users(id) ON DELETE SET NULL;
