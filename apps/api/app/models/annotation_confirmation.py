"""Versioned purpose decisions, with input fingerprints rather than a second body copy."""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class AnnotationConfirmation(Base):
    __tablename__ = "annotation_confirmation"
    __table_args__ = (
        CheckConstraint("purpose IN ('train', 'eval')", name="purpose"),
        CheckConstraint(
            "(active AND invalidated_at IS NULL AND invalidated_reason IS NULL) OR "
            "(NOT active AND invalidated_at IS NOT NULL AND invalidated_reason IS NOT NULL)",
            name="active_state",
        ),
        CheckConstraint("NOT active OR group_id IS NOT NULL", name="assigned"),
        ForeignKeyConstraint(
            ["group_id", "purpose", "split_key"],
            ["dataset_group.id", "dataset_group.purpose", "dataset_group.split_key"],
            name="fk_confirmation_dataset_partition",
        ),
        Index(
            "uq_annotation_confirmation_active",
            "annotation_id",
            unique=True,
            postgresql_where=text("active"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    annotation_id: Mapped[int] = mapped_column(
        ForeignKey("annotation.id", ondelete="CASCADE"), index=True
    )
    # Only invalidated pre-migration records with conflicting historical uses lack a group.
    group_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    purpose: Mapped[str] = mapped_column(String(32))
    category: Mapped[str] = mapped_column(String(64))
    # Reused on reconfirmation, including after text changes; independent of database ids.
    split_key: Mapped[str] = mapped_column(String(64))
    fingerprint_version: Mapped[str] = mapped_column(
        String(32), default="char5-v1", server_default="char5-v1"
    )
    fingerprints: Mapped[dict[str, Any]]
    active: Mapped[bool] = mapped_column(default=True, server_default=text("true"))
    confirmed_by_id: Mapped[int] = mapped_column(ForeignKey("app_user.id"))
    confirmed_at: Mapped[datetime] = mapped_column(server_default=func.now())
    supersedes_id: Mapped[int | None] = mapped_column(ForeignKey("annotation_confirmation.id"))
    invalidated_by_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id"))
    invalidated_at: Mapped[datetime | None]
    invalidated_reason: Mapped[str | None] = mapped_column(String(32))
