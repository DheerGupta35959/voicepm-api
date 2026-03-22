from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, TenantScopedMixin


class DocumentShare(Base, TenantScopedMixin):
    """
    Tracks document sharing permissions.
    A document can be shared with:
    - Individual users (shared_with_user_id)
    - Teams (team_id)
    """
    __tablename__ = "document_shares"
    __table_args__ = (
        UniqueConstraint(
            "document_id", "shared_with_user_id", name="uq_doc_shares_user"),
        UniqueConstraint(
            "document_id", "team_id", name="uq_doc_shares_team"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("documents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    shared_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    shared_with_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
    )
    team_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("teams.id", ondelete="CASCADE"),
        nullable=True,
    )
    permission: Mapped[str] = mapped_column(
        String(20), nullable=False, default="view")  # view, comment, edit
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

    document: Mapped["Document"] = relationship(back_populates="shares")
    shared_by_user: Mapped["User"] = relationship(
        "User", foreign_keys=[shared_by_user_id], lazy="selectin")
    shared_with_user: Mapped["User | None"] = relationship(
        "User", foreign_keys=[shared_with_user_id], lazy="selectin")
    team: Mapped["Team | None"] = relationship(
        "Team", back_populates="document_shares", lazy="selectin")
