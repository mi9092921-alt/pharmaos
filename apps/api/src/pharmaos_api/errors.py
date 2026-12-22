"""Error-code registry (mirror of packages/shared/errors.ts) + unified API errors.

CLAUDE.md rules:
- The API returns a STABLE error code; the UI translates it per user language.
- No hardcoded Arabic strings in the API layer (bilingual system).
- `message` is a fallback in the request language; `details` is debugging-only
  and must never carry sensitive data or stack traces.
"""

from typing import Any


class ErrorCode:
    """Append-only registry — codes are never modified (CLAUDE.md)."""

    STOCK_INSUFFICIENT = "E-STK-001"
    BATCH_EXPIRED = "E-STK-002"
    STOCKTAKE_INVALID_STATE = "E-STK-003"
    STOCKTAKE_APPROVAL_RACE = "E-STK-004"
    STOCKTAKE_RECOUNT_REQUIRED = "E-STK-005"
    SHORTAGE_DUPLICATE = "E-SRT-001"
    SHORTAGE_INVALID_STATE = "E-SRT-002"
    VALIDATION_FAILED = "E-VAL-001"
    UNAUTHORIZED = "E-AUTH-001"
    PERMISSION_DENIED = "E-AUTH-002"
    CONCURRENT_MODIFICATION = "E-AUTH-006"
    PASSWORD_CHANGE_REQUIRED = "E-AUTH-007"  # noqa: S105
    ACCOUNT_LOCKED = "E-AUTH-003"
    CSRF_FAILED = "E-AUTH-004"
    RATE_LIMITED = "E-AUTH-005"
    USERNAME_TAKEN = "E-USR-001"
    BARCODE_TAKEN = "E-CAT-001"
    TRADE_NAME_TAKEN = "E-CAT-002"
    # WAVE 3 / slice 1 — identity, packaging and commercial separation + pipeline
    GTIN_INVALID = "E-CAT-003"
    CATALOG_BATCH_STAGE = "E-CAT-004"
    CATALOG_IDENTITY_MISMATCH = "E-CAT-005"
    CATALOG_PRICE_MANAGED = "E-CAT-006"
    CATALOG_BATCH_TRANSITION = "E-CAT-007"
    CATALOG_BATCH_DUPLICATE_SOURCE = "E-CAT-008"
    CATALOG_FACT_NOT_REVIEWABLE = "E-CAT-009"
    CATALOG_BATCH_ROLLBACK_CONFLICT = "E-CAT-010"
    # WAVE 3 / slice 3 — the quarantine review path
    CATALOG_QUARANTINE_DECIDED = "E-CAT-011"
    CATALOG_QUARANTINE_STILL_HELD = "E-CAT-012"
    CATALOG_QUARANTINE_ALREADY_IN_CATALOG = "E-CAT-013"
    CATALOG_QUARANTINE_NO_MATCH = "E-CAT-014"
    DISCOUNT_LIMIT_EXCEEDED = "E-POS-001"
    ERECEIPT_REJECTED = "E-ETA-001"
    TT_REPORT_FAILED = "E-TT-001"
    PACK_SERIAL_DUPLICATE = "E-TT-002"
    PACK_SERIAL_MISMATCH = "E-TT-003"
    SYNC_CONFLICT = "E-SYN-001"
    PRINTER_NOT_CONFIGURED = "E-PRN-001"
    PRINTER_UNREACHABLE = "E-PRN-002"
    PAPER_NOT_THERMAL = "E-PRN-003"
    SESSION_ALREADY_OPEN = "E-CSH-001"
    SESSION_NOT_OPEN = "E-CSH-002"
    CASH_MOVEMENT_EXCEEDS_DRAWER = "E-CSH-003"
    CASH_MOVEMENT_REASON_INVALID = "E-CSH-004"
    # WAVE 2 / B19 — exchange (الاستبدال)
    EXCHANGE_NOT_ALLOWED = "E-EXC-001"
    EXCHANGE_EMPTY = "E-EXC-002"
    EXCHANGE_DIFFERENCE_UNSETTLED = "E-EXC-003"
    # WAVE 2 / B18 — parked / held sale (تعليق البيع)
    PARKED_SALE_NOT_OPEN = "E-PRK-001"
    PARKED_SALE_EMPTY = "E-PRK-002"
    PRESCRIPTION_REQUIRED = "E-RX-001"
    PRESCRIPTION_EXCEEDED = "E-RX-002"
    PRESCRIPTION_INVALID = "E-RX-003"
    NOT_FOUND = "E-GEN-001"
    BACKUP_KEY_EXPORT_REQUIRED = "E-SET-001"
    BACKUP_FAILED = "E-BKP-001"
    BACKUP_BUSY = "E-BKP-002"
    BACKUP_INVALID = "E-BKP-003"
    BACKUP_RESTORE_REAUTH = "E-BKP-004"
    MAINTENANCE_ACTIVE = "E-BKP-005"
    BACKUP_RESTORE_FAILED = "E-BKP-006"
    # P4-M1 (licensing) — statuses/HTTP mapping live in the gate (M2) and
    # docs/phase4-execution-plan-licensing.md §7. Same commit closes the E-SYS-001
    # precedent (used as a literal in main.py, defined in TS only until now).
    UNEXPECTED = "E-SYS-001"
    # Wave 1 §1: PostgreSQL died mid-operation. A stable code so the POS can
    # say "the sale was not recorded, retry" instead of a generic failure.
    DB_UNAVAILABLE = "E-SYS-002"
    LICENSE_REQUIRED = "E-LIC-001"
    LICENSE_READ_ONLY = "E-LIC-002"
    LICENSE_INVALID_SIGNATURE = "E-LIC-003"
    LICENSE_DEVICE_MISMATCH = "E-LIC-004"
    LICENSE_EXPIRED = "E-LIC-005"
    LICENSE_TAMPER_DETECTED = "E-LIC-006"
    LICENSE_STATE_ERROR = "E-LIC-007"
    LICENSE_KEY_LOST = "E-LIC-008"
    LICENSE_KEYSTORE_UNAVAILABLE = "E-LIC-009"
    LICENSE_REVOKED = "E-LIC-010"
    DDI_ACK_REQUIRED = "E-DDI-001"
    DDI_ACK_MISMATCH = "E-DDI-002"
    DDI_PERMISSION_DENIED = "E-DDI-003"
    DDI_CHECK_FAILED = "E-DDI-004"
    DDI_REAUTH_FAILED = "E-DDI-005"
    DDI_ACK_INVALID = "E-DDI-006"
    DDI_REAUTH_LOCKED = "E-DDI-007"
    CREDIT_CUSTOMER_REQUIRED = "E-CRD-001"
    CREDIT_NOT_ALLOWED = "E-CRD-002"
    CREDIT_LIMIT_EXCEEDED = "E-CRD-003"
    COLLECTION_EXCEEDS_BALANCE = "E-CRD-004"
    STORE_CREDIT_CUSTOMER_REQUIRED = "E-CRD-005"
    STORE_CREDIT_INSUFFICIENT = "E-CRD-006"
    DISCOUNT_APPROVAL_REQUIRED = "E-DSC-001"
    DISCOUNT_APPROVAL_INVALID = "E-DSC-002"
    DISCOUNT_APPROVER_NOT_AUTHORIZED = "E-DSC-003"

    # First-run onboarding (installer): the catalog import job + the finish gate.
    CATALOG_IMPORT_BUSY = "E-CAT-015"
    CATALOG_IMPORT_RETRY_NOT_ALLOWED = "E-CAT-016"
    CATALOG_IMPORT_INTERRUPTED = "E-CAT-017"
    CATALOG_IMPORT_FAILED = "E-CAT-018"
    SETUP_NOT_READY = "E-SET-002"

    # Mobile (R1) — plan Rev 5.9 §5.6. Append-only: nothing above is redefined.
    MOB_TOKEN_EXPIRED = "E-MOB-001"  # noqa: S105 - error code, not a secret
    MOB_PROOF_REJECTED = "E-MOB-002"

    # Multi-till gateway: the registry change could not be made true at the edge
    # (gateway off, no secret, no active till, or the gateway did not reload).
    TILL_GATEWAY_FAILED = "E-TIL-001"
    MOB_DEVICE_NOT_APPROVED = "E-MOB-003"
    MOB_DEVICE_REVOKED = "E-MOB-004"
    MOB_NO_ACCESS = "E-MOB-005"
    MOB_BRANCH_REQUIRED = "E-MOB-006"
    MOB_APP_OUTDATED = "E-MOB-007"
    MOB_PAIRING_INVALID = "E-MOB-008"
    MOB_REAPPROVAL_REQUIRED = "E-MOB-009"
    MOB_REAPPROVAL_CODE_INVALID = "E-MOB-010"


# Fallback messages in English (the neutral request-language fallback; the
# frontend translates codes via i18n — ar is the default locale there).
_FALLBACK_MESSAGES: dict[str, str] = {
    ErrorCode.STOCK_INSUFFICIENT: "Insufficient stock.",
    ErrorCode.BATCH_EXPIRED: "Batch is expired or quarantined.",
    ErrorCode.VALIDATION_FAILED: "Validation failed.",
    ErrorCode.UNAUTHORIZED: "Authentication required.",
    ErrorCode.PERMISSION_DENIED: "Permission denied.",
    ErrorCode.CONCURRENT_MODIFICATION: "The access data changed. Reload and try again.",
    ErrorCode.PASSWORD_CHANGE_REQUIRED: "You must change your password first.",
    ErrorCode.ACCOUNT_LOCKED: "Account temporarily locked after repeated failed attempts.",
    ErrorCode.CSRF_FAILED: "CSRF verification failed.",
    ErrorCode.RATE_LIMITED: "Too many requests. Try again later.",
    ErrorCode.USERNAME_TAKEN: "Username is already taken.",
    ErrorCode.BARCODE_TAKEN: "Barcode is already registered.",
    ErrorCode.GTIN_INVALID: "The GTIN fails its GS1 check digit.",
    ErrorCode.CATALOG_BATCH_STAGE: "The catalog batch is not in the stage this action needs.",
    ErrorCode.CATALOG_IDENTITY_MISMATCH: (
        "This product has an identity record; change the definition there."
    ),
    ErrorCode.CATALOG_PRICE_MANAGED: (
        "This pack's price is managed by price versions; record a new version."
    ),
    ErrorCode.CATALOG_BATCH_TRANSITION: "That catalog batch stage change is not allowed.",
    ErrorCode.CATALOG_BATCH_DUPLICATE_SOURCE: (
        "A catalog batch with this exact source content already exists."
    ),
    ErrorCode.CATALOG_FACT_NOT_REVIEWABLE: "This fact cannot be reviewed in its current state.",
    ErrorCode.CATALOG_BATCH_ROLLBACK_CONFLICT: (
        "A newer released batch changed the same records; roll that one back first."
    ),
    ErrorCode.CATALOG_QUARANTINE_DECIDED: (
        "This held row was already decided; a decision is not rewritten."
    ),
    ErrorCode.CATALOG_QUARANTINE_STILL_HELD: (
        "This row is still held: no licence holder can be named for it."
    ),
    ErrorCode.CATALOG_QUARANTINE_ALREADY_IN_CATALOG: (
        "This row names a product the catalog already holds; nothing was added or changed."
    ),
    ErrorCode.CATALOG_QUARANTINE_NO_MATCH: (
        "No product in the catalog carries this name, so there is nothing to recognize."
    ),
    ErrorCode.ERECEIPT_REJECTED: "E-receipt was rejected.",
    ErrorCode.TT_REPORT_FAILED: "Track & trace report failed.",
    ErrorCode.PACK_SERIAL_DUPLICATE: "Duplicate pack serial (GTIN + serial).",
    ErrorCode.PACK_SERIAL_MISMATCH: "Scanned serial is not from a batch dispensed in this sale.",
    ErrorCode.SYNC_CONFLICT: "Synchronization conflict.",
    ErrorCode.PRINTER_NOT_CONFIGURED: "No receipt printer is configured on this device.",
    ErrorCode.PRINTER_UNREACHABLE: "Could not reach the receipt printer.",
    ErrorCode.PAPER_NOT_THERMAL: "Branch paper size is not 80mm thermal.",
    ErrorCode.SESSION_ALREADY_OPEN: "A cash session is already open for this cashier.",
    ErrorCode.SESSION_NOT_OPEN: "The cash session is not open.",
    ErrorCode.CASH_MOVEMENT_EXCEEDS_DRAWER: "The drawer does not hold that much cash.",
    ErrorCode.CASH_MOVEMENT_REASON_INVALID: "The reason does not fit this cash movement.",
    ErrorCode.EXCHANGE_NOT_ALLOWED: (
        "This invoice was not paid at the counter; use a return and a new sale."
    ),
    ErrorCode.EXCHANGE_EMPTY: "An exchange needs returned lines and replacement lines.",
    ErrorCode.EXCHANGE_DIFFERENCE_UNSETTLED: (
        "The difference between the replacement and the returned goods must be settled."
    ),
    ErrorCode.PARKED_SALE_NOT_OPEN: "This parked sale is no longer open.",
    ErrorCode.PARKED_SALE_EMPTY: "A parked sale needs at least one cart line.",
    ErrorCode.PRESCRIPTION_REQUIRED: "This medication requires a linked prescription.",
    ErrorCode.PRESCRIPTION_EXCEEDED: "Quantity exceeds what remains on the prescription.",
    ErrorCode.PRESCRIPTION_INVALID: "Prescription item does not match this medication.",
    ErrorCode.NOT_FOUND: "The requested resource was not found.",
    ErrorCode.BACKUP_KEY_EXPORT_REQUIRED: (
        "Export and store the offline backup key before finishing setup."
    ),
    ErrorCode.BACKUP_FAILED: "The backup operation failed.",
    ErrorCode.BACKUP_BUSY: "Another maintenance operation is already running.",
    ErrorCode.BACKUP_INVALID: "The selected backup file is invalid or incompatible.",
    ErrorCode.BACKUP_RESTORE_REAUTH: "Owner password verification failed.",
    ErrorCode.MAINTENANCE_ACTIVE: "The system is temporarily unavailable for maintenance.",
    ErrorCode.BACKUP_RESTORE_FAILED: "The backup restore operation failed.",
    ErrorCode.CREDIT_CUSTOMER_REQUIRED: "A credit sale needs a customer.",
    ErrorCode.CREDIT_NOT_ALLOWED: "Credit is not enabled for this customer.",
    ErrorCode.CREDIT_LIMIT_EXCEEDED: "The sale would exceed the customer's credit limit.",
    ErrorCode.COLLECTION_EXCEEDS_BALANCE: "The collection is larger than the customer's balance.",
    ErrorCode.STORE_CREDIT_CUSTOMER_REQUIRED: "Store credit needs a customer.",
    ErrorCode.STORE_CREDIT_INSUFFICIENT: "The customer's store credit is not enough.",
    ErrorCode.DISCOUNT_APPROVAL_REQUIRED: "This discount needs manager approval.",
    ErrorCode.DISCOUNT_APPROVAL_INVALID: (
        "The discount approval is invalid, expired or already used."
    ),
    ErrorCode.DISCOUNT_APPROVER_NOT_AUTHORIZED: "The approver cannot approve discounts.",
    ErrorCode.CATALOG_IMPORT_BUSY: "Another catalog import is already running on this device.",
    ErrorCode.CATALOG_IMPORT_RETRY_NOT_ALLOWED: "This import cannot be retried.",
    ErrorCode.CATALOG_IMPORT_INTERRUPTED: "The import stopped before it finished.",
    ErrorCode.CATALOG_IMPORT_FAILED: "The catalog import failed.",
    ErrorCode.SETUP_NOT_READY: "The install is not ready yet; finish the open steps first.",
    ErrorCode.UNEXPECTED: "Unexpected error.",
    ErrorCode.LICENSE_REQUIRED: "License activation required.",
    ErrorCode.LICENSE_READ_ONLY: "License expired — the system is in read-only mode.",
    ErrorCode.LICENSE_INVALID_SIGNATURE: "The license file is invalid.",
    ErrorCode.LICENSE_DEVICE_MISMATCH: "This license is bound to a different device.",
    ErrorCode.LICENSE_EXPIRED: "This license has expired.",
    ErrorCode.LICENSE_TAMPER_DETECTED: "License integrity check failed — contact support.",
    ErrorCode.LICENSE_STATE_ERROR: "License state is temporarily unavailable — retrying.",
    ErrorCode.LICENSE_KEY_LOST: (
        "License key is missing from this device — restore it or contact support."
    ),
    ErrorCode.LICENSE_KEYSTORE_UNAVAILABLE: (
        "Device security keys are unavailable — restore the device keys before activating."
    ),
    ErrorCode.LICENSE_REVOKED: ("This licence was revoked — the system is in read-only mode."),
    ErrorCode.DDI_ACK_REQUIRED: "Drug interaction acknowledgment is required before sale.",
    ErrorCode.DDI_ACK_MISMATCH: "Basket changed after acknowledgment — re-check interactions.",
    ErrorCode.DDI_PERMISSION_DENIED: "Permission denied to acknowledge drug interactions.",
    ErrorCode.DDI_CHECK_FAILED: "Drug interaction check could not be completed.",
    ErrorCode.DDI_REAUTH_FAILED: "Pharmacist re-authentication failed.",
    ErrorCode.DDI_ACK_INVALID: "Interaction acknowledgment token is invalid, expired, or used.",
    ErrorCode.DDI_REAUTH_LOCKED: "Too many failed re-authentication attempts.",
    ErrorCode.MOB_TOKEN_EXPIRED: "Session expired. Sign in again.",
    ErrorCode.MOB_PROOF_REJECTED: "Device proof was rejected.",
    ErrorCode.MOB_DEVICE_NOT_APPROVED: "This device is waiting for approval.",
    ErrorCode.MOB_DEVICE_REVOKED: "This device was revoked. Pair it again.",
    ErrorCode.MOB_NO_ACCESS: "This account is not allowed to use the mobile app.",
    ErrorCode.MOB_BRANCH_REQUIRED: "Choose a branch.",
    ErrorCode.MOB_APP_OUTDATED: "This app version is no longer supported. Update it.",
    ErrorCode.MOB_PAIRING_INVALID: "The pairing code is invalid or expired.",
    ErrorCode.MOB_REAPPROVAL_REQUIRED: "A backup was restored. Re-approve this device.",
    ErrorCode.MOB_REAPPROVAL_CODE_INVALID: "The re-approval code is invalid or expired.",
}


class ApiError(Exception):
    """Raised by services/routers; converted to the unified envelope by main.py."""

    def __init__(
        self,
        code: str,
        http_status: int,
        message: str | None = None,
        details: Any = None,
    ) -> None:
        self.code = code
        self.http_status = http_status
        self.message = message or _FALLBACK_MESSAGES.get(code, "Unexpected error.")
        self.details = details
        super().__init__(self.message)


def error_envelope(code: str, message: str, details: Any = None) -> dict[str, Any]:
    """Unified ApiResponse error shape (CLAUDE.md)."""
    body: dict[str, Any] = {"success": False, "error": {"code": code, "message": message}}
    if details is not None:
        body["error"]["details"] = details
    return body


def success_envelope(data: Any, meta: dict[str, Any] | None = None) -> dict[str, Any]:
    """Unified ApiResponse success shape (CLAUDE.md)."""
    body: dict[str, Any] = {"success": True, "data": data}
    if meta is not None:
        body["meta"] = meta
    return body
