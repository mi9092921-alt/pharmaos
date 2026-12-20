"""Catalog identity, packaging identity and commercial data (WAVE 3 / slice 1).

Three record families, deliberately with disjoint columns:

  CatalogProductIdentity + CatalogActiveIngredient  the drug definition
  CatalogPackIdentity                               the packaging identity
  CatalogPriceVersion                               the commercial data

The mirrors on `medications` / `medication_packaging` stay for the POS, search
and the generated tsvector; the guard triggers in
20261210000600_catalog_identity_packaging_pipeline.sql reject a write that would
make a mirror disagree with its record. The SQL migrations remain the schema
source.
"""

import datetime as dt
import uuid
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from pharmaos_api.models.base import Base, MandatoryColumnsMixin


class CatalogProductIdentity(MandatoryColumnsMixin, Base):
    """The drug definition. No money column exists here by design."""

    __tablename__ = "catalog_product_identities"

    medication_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("medications.id"), nullable=False
    )
    trade_name_en: Mapped[str] = mapped_column(String(255), nullable=False)
    trade_name_ar: Mapped[str | None] = mapped_column(String(255), nullable=True)
    scientific_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    manufacturer: Mapped[str | None] = mapped_column(String(255), nullable=True)
    country_code: Mapped[str | None] = mapped_column(String(2), nullable=True)
    classification: Mapped[str | None] = mapped_column(String(100), nullable=True)
    dosage_form: Mapped[str | None] = mapped_column(String(50), nullable=True)
    route: Mapped[str | None] = mapped_column(String(50), nullable=True)
    strength_text: Mapped[str | None] = mapped_column(String(50), nullable=True)
    eda_registration_no: Mapped[str | None] = mapped_column(String(50), nullable=True)
    identity_source: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'manual'")
    )
    identity_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))


class CatalogActiveIngredient(MandatoryColumnsMixin, Base):
    """An active ingredient with its strength, in identity order.

    Not the DDI engine's data: nothing here feeds a clinically validated
    interaction check, and no code in this module may imply that it does.
    """

    __tablename__ = "catalog_active_ingredients"

    identity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("catalog_product_identities.id"), nullable=False
    )
    position: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    ingredient_name: Mapped[str] = mapped_column(String(255), nullable=False)
    strength_value: Mapped[Decimal | None] = mapped_column(Numeric(12, 4), nullable=True)
    strength_unit: Mapped[str | None] = mapped_column(String(20), nullable=True)
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"))


class CatalogPackIdentity(MandatoryColumnsMixin, Base):
    """The packaging identity of one packaging level. No money column here."""

    __tablename__ = "catalog_pack_identities"

    medication_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("medications.id"), nullable=False
    )
    packaging_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("medication_packaging.id"), nullable=False
    )
    pack_size: Mapped[Decimal] = mapped_column(Numeric(12, 3), nullable=False)
    pack_unit: Mapped[str] = mapped_column(
        String(20), ForeignKey("catalog_unit_codes.code"), nullable=False
    )
    base_unit: Mapped[str] = mapped_column(
        String(20), ForeignKey("catalog_unit_codes.code"), nullable=False
    )
    base_unit_qty: Mapped[Decimal] = mapped_column(Numeric(12, 3), nullable=False)
    primary_barcode_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("medication_barcodes.id"), nullable=True
    )
    gtin: Mapped[str | None] = mapped_column(String(14), nullable=True)
    pack_source: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'manual'")
    )


class CatalogPriceVersion(MandatoryColumnsMixin, Base):
    """One commercial record version. Append-only: a change is a new row."""

    __tablename__ = "catalog_price_versions"

    packaging_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("medication_packaging.id"), nullable=False
    )
    branch_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("branches.id"), nullable=True
    )
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    previous_selling_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    purchase_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    public_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    selling_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    supplier_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("suppliers.id"), nullable=True
    )
    price_source: Mapped[str] = mapped_column(String(20), nullable=False)
    effective_date: Mapped[dt.date] = mapped_column(Date, nullable=False)
    last_verified_at: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    approved_kind: Mapped[str] = mapped_column(
        String(10), nullable=False, server_default=text("'user'")
    )
    approved_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("NOW()")
    )
    superseded_at: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    superseded_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    batch_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("catalog_batches.id"), nullable=True
    )
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)


class CatalogExternalCode(MandatoryColumnsMixin, Base):
    """The source system's own key for a product (the workbook's internal_code)."""

    __tablename__ = "catalog_external_codes"

    source_kind: Mapped[str] = mapped_column(String(20), nullable=False)
    external_code: Mapped[str] = mapped_column(String(64), nullable=False)
    medication_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("medications.id"), nullable=False
    )
    batch_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("catalog_batches.id"), nullable=True
    )


class CatalogFieldProvenance(MandatoryColumnsMixin, Base):
    """Where one field of one record came from, and how much it is worth."""

    __tablename__ = "catalog_field_provenance"

    entity_kind: Mapped[str] = mapped_column(String(20), nullable=False)
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    field: Mapped[str] = mapped_column(String(60), nullable=False)
    value_state: Mapped[str] = mapped_column(String(12), nullable=False)
    source_kind: Mapped[str] = mapped_column(String(20), nullable=False)
    source_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    match_level: Mapped[str | None] = mapped_column(String(20), nullable=True)
    batch_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("catalog_batches.id"), nullable=True
    )
    fact_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("catalog_batch_facts.id"), nullable=True
    )
    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    approved_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("NOW()")
    )
    superseded_at: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class CatalogUnitCode(Base):
    """Canonical pack unit (tablet / strip / box / ml ...)."""

    __tablename__ = "catalog_unit_codes"

    code: Mapped[str] = mapped_column(String(20), primary_key=True)
    name_ar: Mapped[str] = mapped_column(String(50), nullable=False)
    name_en: Mapped[str] = mapped_column(String(50), nullable=False)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    is_base: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"))


class CatalogUnitSynonym(Base):
    """A spelling the normalize stage folds onto a canonical unit code."""

    __tablename__ = "catalog_unit_synonyms"

    synonym: Mapped[str] = mapped_column(String(50), primary_key=True)
    code: Mapped[str] = mapped_column(
        String(20), ForeignKey("catalog_unit_codes.code"), nullable=False
    )
