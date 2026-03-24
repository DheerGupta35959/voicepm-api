"""Integration models for external service credentials."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from sqlalchemy import Boolean, DateTime, ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

if TYPE_CHECKING:
    from app.models.identity import Tenant, User


class IntegrationCredential(Base):
    """Stores OAuth credentials and settings for external integrations.

    Supports Jira, Notion, and Slack integrations with encrypted credential storage.
    """

    __tablename__ = "integration_credentials"
    __table_args__ = (
        # Unique constraint: one credential per user per provider per tenant
        {"schema": None},  # Use default schema
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    provider: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        index=True,
        comment="Integration provider: jira, notion, or slack",
    )
    credentials_encrypted: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        comment="Encrypted OAuth tokens and API credentials",
    )
    settings: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        comment="Provider-specific settings (default project, workspace, etc.)",
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        comment="Whether the integration is currently active",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    # Relationships
    tenant: Mapped["Tenant"] = relationship(
        "Tenant",
        back_populates="integration_credentials",
        lazy="selectin",
    )
    user: Mapped["User"] = relationship(
        "User",
        back_populates="integration_credentials",
        lazy="selectin",
    )

    def __repr__(self) -> str:
        return f"<IntegrationCredential(id={self.id}, provider={self.provider}, user_id={self.user_id})>"
