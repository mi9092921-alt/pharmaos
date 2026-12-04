-- Scope customer PII and loyalty records to explicit branch memberships.
-- Existing customers are attached to every branch where they have invoice
-- history.  Customers with no history are attached only when there is exactly
-- one live branch; ambiguous legacy rows stay visible to super_admin only until
-- an operator assigns them deliberately.

CREATE TABLE customer_branches (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    customer_id UUID NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
    branch_id   UUID NOT NULL REFERENCES branches(id) ON DELETE CASCADE,
    is_deleted  BOOLEAN NOT NULL DEFAULT FALSE,
    sync_version BIGINT NOT NULL DEFAULT 0,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by  UUID REFERENCES users(id),
    updated_by  UUID REFERENCES users(id),
    CONSTRAINT uq_customer_branch UNIQUE (customer_id, branch_id)
);

CREATE TRIGGER trg_customer_branches_touch BEFORE UPDATE ON customer_branches
    FOR EACH ROW EXECUTE FUNCTION touch_row();

CREATE INDEX idx_customer_branches_branch
    ON customer_branches(branch_id, customer_id)
    WHERE NOT is_deleted;
CREATE INDEX idx_customer_branches_customer
    ON customer_branches(customer_id, branch_id)
    WHERE NOT is_deleted;

INSERT INTO customer_branches (customer_id, branch_id)
SELECT DISTINCT i.customer_id, i.branch_id
FROM invoices i
WHERE i.customer_id IS NOT NULL
  AND NOT i.is_deleted
ON CONFLICT (customer_id, branch_id) DO NOTHING;

INSERT INTO customer_branches (customer_id, branch_id)
SELECT c.id, b.id
FROM customers c
CROSS JOIN branches b
WHERE NOT c.is_deleted
  AND NOT b.is_deleted
  AND b.is_active
  AND (SELECT count(*) FROM branches b2 WHERE NOT b2.is_deleted AND b2.is_active) = 1
  AND NOT EXISTS (
      SELECT 1 FROM customer_branches cb
      WHERE cb.customer_id = c.id AND NOT cb.is_deleted
  )
ON CONFLICT (customer_id, branch_id) DO NOTHING;
