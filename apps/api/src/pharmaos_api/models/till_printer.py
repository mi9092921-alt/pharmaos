"""till_printers — which printer each till prints on (migration …1000).

Mirror of the SQL schema; the migrations remain the single source of truth.

The key is the address the till gateway vouched for
(``security/client_identity.py``): that is the only stable identity a till has
today. The registry landed in migration …1300 (``tills``), so this row now
carries ``till_id``: the named counter it belongs to, while the address stays
the key a request is matched on.
"""

import uuid

from sqlalchemy import ForeignKey, Integer, String, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from pharmaos_api.models.base import Base, MandatoryColumnsMixin


class TillPrinter(Base, MandatoryColumnsMixin):
    __tablename__ = "till_printers"

    client_address: Mapped[str] = mapped_column(String(64), nullable=False)
    label: Mapped[str | None] = mapped_column(String(60), nullable=True)
    printer_host: Mapped[str] = mapped_column(String(255), nullable=False)
    printer_port: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("9100"))
    #: The named counter this printer belongs to (migration …1300). Nullable:
    #: a printer can be set before anyone names the till, and keeps working.
    till_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tills.id"), nullable=True
    )
