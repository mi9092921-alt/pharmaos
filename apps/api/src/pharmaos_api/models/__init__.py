"""SQLAlchemy models — mirrors of supabase/migrations (never the schema source)."""

from pharmaos_api.models.audit import AuditLog
from pharmaos_api.models.base import Base, MandatoryColumnsMixin
from pharmaos_api.models.branch import Branch
from pharmaos_api.models.catalog import (
    Medication,
    MedicationBarcode,
    MedicationPackaging,
    MedicationPriceHistory,
)
from pharmaos_api.models.catalog_identity import (
    CatalogActiveIngredient,
    CatalogExternalCode,
    CatalogFieldProvenance,
    CatalogPackIdentity,
    CatalogPriceVersion,
    CatalogProductIdentity,
    CatalogUnitCode,
    CatalogUnitSynonym,
)
from pharmaos_api.models.catalog_import_job import CatalogImportJob
from pharmaos_api.models.catalog_pipeline import (
    CatalogBatch,
    CatalogBatchEvent,
    CatalogBatchFact,
    CatalogBatchRow,
)
from pharmaos_api.models.compliance import EReceiptQueue, TtEvent
from pharmaos_api.models.customer import (
    Customer,
    CustomerBranch,
    CustomerLedgerEntry,
    CustomerStoreCreditEntry,
    LoyaltyTransaction,
)
from pharmaos_api.models.ddi import (
    DdiAckToken,
    DdiAuditLog,
    DdiDatasetVersion,
    DdiIngredient,
    DdiOverrideReason,
    DdiReview,
    MedicationIngredient,
)
from pharmaos_api.models.finance import Expense, ExpenseCategory
from pharmaos_api.models.license import LicenseState
from pharmaos_api.models.operations import (
    Alert,
    CashMovement,
    CashSession,
    DiscountApproval,
    Exchange,
    Invoice,
    InvoiceItem,
    MedicationBatch,
    Notification,
    PackSerial,
    ParkedSale,
    Payment,
    Return,
    ReturnItem,
    ShortageItem,
    StockMovement,
    StocktakeLine,
    StocktakeSession,
    StocktakeSettings,
)
from pharmaos_api.models.prescription import ControlledSubstanceLog, Prescription, PrescriptionItem
from pharmaos_api.models.purchasing import (
    PurchaseItem,
    PurchaseOrder,
    PurchaseReceiptKey,
    Supplier,
)
from pharmaos_api.models.rbac import Permission, Role, RolePermission, UserPermissionOverride
from pharmaos_api.models.reference import Country, Currency, TaxProfile
from pharmaos_api.models.settings import Settings
from pharmaos_api.models.till import Till
from pharmaos_api.models.till_printer import TillPrinter
from pharmaos_api.models.user import User, UserBranch

__all__ = [
    "Alert",
    "AuditLog",
    "Base",
    "Branch",
    "CashMovement",
    "CatalogActiveIngredient",
    "CatalogBatch",
    "CatalogBatchEvent",
    "CatalogBatchFact",
    "CatalogBatchRow",
    "CatalogExternalCode",
    "CatalogFieldProvenance",
    "CatalogPackIdentity",
    "CatalogPriceVersion",
    "CatalogProductIdentity",
    "CatalogUnitCode",
    "CatalogUnitSynonym",
    "CashSession",
    "ControlledSubstanceLog",
    "Country",
    "Currency",
    "Customer",
    "CustomerBranch",
    "CustomerLedgerEntry",
    "CustomerStoreCreditEntry",
    "DdiAckToken",
    "DdiAuditLog",
    "DdiDatasetVersion",
    "DdiIngredient",
    "DdiOverrideReason",
    "DdiReview",
    "EReceiptQueue",
    "Expense",
    "ExpenseCategory",
    "DiscountApproval",
    "Exchange",
    "Invoice",
    "InvoiceItem",
    "LicenseState",
    "LoyaltyTransaction",
    "MandatoryColumnsMixin",
    "Medication",
    "MedicationBarcode",
    "MedicationBatch",
    "MedicationPackaging",
    "MedicationPriceHistory",
    "MedicationIngredient",
    "Notification",
    "PackSerial",
    "ParkedSale",
    "Payment",
    "Permission",
    "Prescription",
    "PrescriptionItem",
    "PurchaseItem",
    "PurchaseOrder",
    "PurchaseReceiptKey",
    "Return",
    "ReturnItem",
    "Role",
    "RolePermission",
    "UserPermissionOverride",
    "Settings",
    "StockMovement",
    "ShortageItem",
    "StocktakeLine",
    "StocktakeSession",
    "StocktakeSettings",
    "Supplier",
    "TaxProfile",
    "TillPrinter",
    "Till",
    "CatalogImportJob",
    "TtEvent",
    "User",
    "UserBranch",
]
