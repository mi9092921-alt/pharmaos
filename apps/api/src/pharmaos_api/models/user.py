"""users table mirror."""

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    SmallInteger,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from pharmaos_api.models.base import Base, MandatoryColumnsMixin
from pharmaos_api.models.rbac import Role


class User(MandatoryColumnsMixin, Base):
    __tablename__ = "users"

    username: Mapped[str] = mapped_column(String(50), nullable=False, unique=True)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    phone_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    token_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    access_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    account_status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'active'")
    )
    password_change_required: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("FALSE")
    )
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Mobile-only counter (plan §5.4): a web logout bumps token_version, which
    #: must not cut the pharmacy's phones; mobile tokens compare this instead.
    mobile_token_version: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default=text("0")
    )
    failed_login_attempts: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, server_default=text("0")
    )
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"))
    role_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("roles.id"), nullable=True
    )

    role: Mapped[Role | None] = relationship(Role, foreign_keys=[role_id], lazy="joined")


class UserBranch(MandatoryColumnsMixin, Base):
    """F-001: explicit user -> branch membership (non-super_admin users only reach
    branches they belong to; see pharmaos_api.branch_access)."""

    __tablename__ = "user_branches"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    branch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("branches.id"), nullable=False
    )
