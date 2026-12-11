"""catalog_import_jobs — one workbook import attempt, durable (migration …1400).

Mirror of the SQL schema; the migrations remain the single source of truth.

The import runs in the background because a pharmacy workbook takes minutes, so
the row is what survives the browser tab: status, the counts the importer
reported, the batch it released, and the stored file a retry reads again.
"""

import datetime as dt
from typing import Any

from sqlalchemy import DateTime, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from pharmaos_api.models.base import Base, MandatoryColumnsMixin


class CatalogImportJob(MandatoryColumnsMixin, Base):
    __tablename__ = "catalog_import_jobs"

    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    stored_path: Mapped[str] = mapped_column(String(500), nullable=False)
    file_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'queued'"))
    stage: Mapped[str | None] = mapped_column(String(40), nullable=True)
    counts: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    batch_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(60), nullable=True)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
