"""tills — the counter registry (migration …1300).

Mirror of the SQL schema; the migrations remain the single source of truth.

A till is a browser on the pharmacy LAN, and the identity it has today is the
address the till gateway vouched for (``security/client_identity.py``). This row
adds what the address cannot say: which branch it belongs to, what the staff
call it, and whether it is in service.

Deliberately not here: a first-run flag, a default printer or a "this is the
main till" bit. The printer stays in ``till_printers`` (keyed by the same
address, now linked through ``till_id``), and "the till this request came from"
is answered per request by ``client_identity``, not stored.
"""

import uuid

from sqlalchemy import Boolean, ForeignKey, String, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from pharmaos_api.models.base import Base, MandatoryColumnsMixin


class Till(MandatoryColumnsMixin, Base):
    __tablename__ = "tills"

    branch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("branches.id"), nullable=False
    )
    code: Mapped[str] = mapped_column(String(20), nullable=False)
    label: Mapped[str] = mapped_column(String(60), nullable=False)
    client_address: Mapped[str] = mapped_column(String(64), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"))
