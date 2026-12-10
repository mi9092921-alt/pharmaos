"""till_printers — which printer each till prints on (migration …1000).

Mirror of the SQL schema; the migrations remain the single source of truth.

The key is the address the till gateway vouched for
(``security/client_identity.py``): that is the only stable identity a till has
today. When the till registry (docs/multi-till-lan-design-ar.md §4) lands, this
row gains the registry id and the address becomes one of its attributes.
"""

from sqlalchemy import Integer, String, text
from sqlalchemy.orm import Mapped, mapped_column

from pharmaos_api.models.base import Base, MandatoryColumnsMixin


class TillPrinter(Base, MandatoryColumnsMixin):
    __tablename__ = "till_printers"

    client_address: Mapped[str] = mapped_column(String(64), nullable=False)
    label: Mapped[str | None] = mapped_column(String(60), nullable=True)
    printer_host: Mapped[str] = mapped_column(String(255), nullable=False)
    printer_port: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("9100"))
