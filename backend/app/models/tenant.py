import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, declared_attr

from app.core.tenant import DEFAULT_TENANT_ID, DEFAULT_TENANT_ID_STR
from app.db.base import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Tenant(Base):
    __tablename__ = "tenants"
    __table_args__ = (
        UniqueConstraint("slug", name="uq_tenants_slug"),
        CheckConstraint("status IN ('active','disabled')", name="ck_tenant_status"),
        CheckConstraint("max_agents >= 0", name="ck_tenant_max_agents"),
        CheckConstraint("max_channel_accounts >= 0", name="ck_tenant_max_channel_accounts"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    slug: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="active", server_default="active"
    )
    max_agents: Mapped[int] = mapped_column(
        Integer, nullable=False, default=50, server_default="50"
    )
    max_channel_accounts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=20, server_default="20"
    )
    allow_employee_create_agent: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    allow_private_model_key: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    settings_json: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=text("now()")
    )


class TenantScopedMixin:
    """Every core row carries an explicit, indexed tenant_id foreign key."""

    @declared_attr
    def tenant_id(cls) -> Mapped[uuid.UUID]:
        return mapped_column(
            UUID(as_uuid=True),
            ForeignKey("tenants.id", ondelete="RESTRICT"),
            nullable=False,
            default=DEFAULT_TENANT_ID,
            server_default=text(f"'{DEFAULT_TENANT_ID_STR}'::uuid"),
            index=True,
        )
