"""Audited-operations registry (CLAUDE.md AUDITED_OPERATIONS).

Append-only in the DATA sense — a code that has ever been written to audit_logs
is never renamed or reused. A code with no call site and no row behind it is
not history: `batch.expired_dispensed` was defined from the spec but could
never fire (expired batches use status 'expired' and FEFO excludes them, so no
dispense-from-expired path exists). It was removed in B30 after confirming
nothing emitted it. CLAUDE.md AUDITED_OPERATIONS still lists it; the spec line
is the last trace and is deliberately left as written (spec vs code drift noted
in docs/progress-and-roadmap.md).
"""


class AuditAction:
    # Sales
    INVOICE_CREATED = "invoice.created"
    INVOICE_CANCELLED = "invoice.cancelled"
    INVOICE_DISCOUNT_APPLIED = "invoice.discount_applied"
    INVOICE_PRICE_OVERRIDDEN = "invoice.price_overridden"
    RETURN_CREATED = "return.created"
    # Purchasing
    PURCHASE_ORDER_CREATED = "purchase_order.created"
    PURCHASE_ORDER_SUBMITTED = "purchase_order.submitted"
    PURCHASE_ORDER_APPROVED = "purchase_order.approved"
    PURCHASE_ORDER_RECEIVED = "purchase_order.received"
    PURCHASE_ORDER_CANCELLED = "purchase_order.cancelled"
    # Receivables (WAVE 2 / D-03)
    CREDIT_SALE_BOOKED = "receivable.credit_sale"
    RECEIVABLE_COLLECTED = "receivable.collected"
    STORE_CREDIT_ISSUED = "store_credit.issued"
    STORE_CREDIT_SPENT = "store_credit.spent"
    DISCOUNT_APPROVAL_ISSUED = "discount.approval_issued"
    CASH_MOVEMENT_RECORDED = "cash_session.movement"
    CUSTOMER_CREDIT_LIMIT_CHANGED = "customer.credit_limit_changed"
    # Inventory
    STOCK_ADJUSTED = "stock.adjusted"
    MEDICATION_DELETED = "medication.deleted"
    CATALOG_IMPORTED = "catalog.imported"
    CATALOG_EXPORTED = "catalog.exported"
    # WAVE 3 / slice 1 — the definition/packaging/price split and the batch pipeline
    CATALOG_IDENTITY_UPDATED = "catalog.identity_updated"
    CATALOG_PRICE_RECORDED = "catalog.price_recorded"
    CATALOG_BATCH_STAGED = "catalog.batch_staged"
    CATALOG_BATCH_REVIEWED = "catalog.batch_reviewed"
    CATALOG_BATCH_APPROVED = "catalog.batch_approved"
    CATALOG_BATCH_RELEASED = "catalog.batch_released"
    CATALOG_BATCH_ROLLED_BACK = "catalog.batch_rolled_back"
    CATALOG_WORKBOOK_IMPORTED = "catalog.workbook_imported"
    CATALOG_DEMO_STOCK_PURGED = "catalog.demo_stock_purged"
    # WAVE 3 / slice 3 — quarantine review: the decision and who made it.
    CATALOG_QUARANTINE_ACCEPTED = "catalog.quarantine_accepted"
    CATALOG_QUARANTINE_LINKED = "catalog.quarantine_linked"
    CATALOG_QUARANTINE_REJECTED = "catalog.quarantine_rejected"
    BATCH_QUARANTINED = "batch.quarantined"
    CONTROLLED_SUBSTANCE_DISPENSED = "controlled_substance.dispensed"
    # Stocktake (الجرد)
    STOCKTAKE_CREATED = "stocktake.created"
    STOCKTAKE_COUNT_RECORDED = "stocktake.count_recorded"
    STOCKTAKE_SUBMITTED = "stocktake.submitted"
    STOCKTAKE_APPROVED = "stocktake.approved"
    STOCKTAKE_CANCELLED = "stocktake.cancelled"
    # Shortages (النواقص)
    SHORTAGE_CREATED = "shortage.created"
    SHORTAGE_UPDATED = "shortage.updated"
    # Compliance (Egypt)
    ERECEIPT_SUBMITTED = "ereceipt.submitted"
    ERECEIPT_FAILED = "ereceipt.failed"
    TT_EVENT_REPORTED = "tt_event.reported"
    # Settings / users
    USER_CREATED = "user.created"
    USER_ROLE_CHANGED = "user.role_changed"
    USER_DEACTIVATED = "user.deactivated"
    BRANCH_CREATED = "branch.created"
    USER_BRANCHES_CHANGED = "user.branches_changed"
    USER_PASSWORD_RESET = "user.password_reset"  # noqa: S105  audit action name, not a secret
    USER_PROFILE_CHANGED = "user.profile_changed"
    USER_PERMISSION_GRANTED = "user.permission_granted"
    USER_PERMISSION_DENIED = "user.permission_denied"
    USER_PERMISSION_RESTORED = "user.permission_restored"
    PRIVILEGE_ESCALATION_DENIED = "privilege_escalation.denied"
    AUTHORIZATION_DENIED = "authorization.denied"
    ROLE_CREATED = "role.created"
    ROLE_PERMISSIONS_CHANGED = "role.permissions_changed"
    ROLE_DELETED = "role.deleted"
    USER_PASSWORD_CHANGED = "user.password_changed"  # noqa: S105
    USER_STATUS_CHANGED = "user.status_changed"
    USER_SESSIONS_REVOKED = "user.sessions_revoked"
    USER_PASSWORD_CHANGE_REQUIRED = "user.password_change_required"  # noqa: S105
    # Finance
    EXPENSE_DELETED = "expense.deleted"
    CUSTOMER_BRANCHES_CHANGED = "customer.branches_changed"
    CUSTOMER_PII_VIEWED = "customer.pii_viewed"
    SETTINGS_CHANGED = "settings.changed"
    BACKUP_CREATED = "backup.created"
    BACKUP_RESTORED = "backup.restored"
    # Cashier
    CASH_SESSION_OPENED = "cash_session.opened"
    CASH_SESSION_CLOSED = "cash_session.closed"
    CASH_SESSION_DISCREPANCY = "cash_session.discrepancy"
    # WAVE 2 / B20 — drawer pay-in / pay-out
    CASH_DRAWER_PAY_IN = "cash_drawer.pay_in"
    CASH_DRAWER_PAY_OUT = "cash_drawer.pay_out"
    # WAVE 2 / B19 — exchange (return + replacement in one movement)
    EXCHANGE_CREATED = "exchange.created"
    # WAVE 2 / B18 — parked / held sale
    PARKED_SALE_CREATED = "parked_sale.parked"
    PARKED_SALE_RESUMED = "parked_sale.resumed"
    PARKED_SALE_CANCELLED = "parked_sale.cancelled"
    PARKED_SALE_REQUEUED = "parked_sale.requeued"
    # First-run setup (installer onboarding: the counter, its printer, the catalog)
    TILL_CREATED = "till.created"
    TILL_UPDATED = "till.updated"
    # The gateway's allowlist was rewritten from the registry and reloaded: who
    # was admitted at that moment, and whether the edge took it.
    TILL_GATEWAY_APPLIED = "till.gateway_applied"
    # LAN access for the whole device was turned on or off (the only supported
    # way to serve nobody: every till address stops being admitted at the edge).
    TILL_LAN_ACCESS_CHANGED = "till.lan_access_changed"
    PRINTER_TEST_PRINTED = "printer.test_printed"
    PRINTER_TEST_CONFIRMED = "printer.test_confirmed"
    CATALOG_IMPORT_JOB_STARTED = "catalog.import_job_started"
    SETUP_COMPLETED = "setup.completed"
    # Sync
    SYNC_CONFLICT_RESOLVED = "sync.conflict_resolved"
    SYNC_FAILED = "sync.failed"


# The authoritative set (used to validate action codes before writing).
AUDITED_OPERATIONS: frozenset[str] = frozenset(
    value
    for name, value in vars(AuditAction).items()
    if not name.startswith("_") and isinstance(value, str)
)
