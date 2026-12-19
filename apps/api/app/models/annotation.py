"""Per-field reviews with a history of withdrawals and replacements."""

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class Annotation(TimestampMixin, Base):
    __tablename__ = "annotation"
    __table_args__ = (
        CheckConstraint(
            "stage IN ('parsing', 'filtering', 'classification', 'summary', 'priority')",
            name="stage",
        ),
        CheckConstraint("status IN ('active', 'revoked', 'superseded')", name="status"),
        CheckConstraint(
            "action = 'correct' OR (action = 'accept' AND field = 'category' "
            "AND old_value = new_value)",
            name="action",
        ),
        CheckConstraint(
            "(confirmation_status = 'pending' AND purpose IS NULL) OR "
            "(confirmation_status = 'confirmed' AND purpose IN ('example', 'eval_case') "
            "AND purpose IS NOT NULL AND status = 'active')",
            name="confirmation_status",
        ),
        CheckConstraint("char_length(reason) <= 1000", name="reason_length"),
        Index(
            "uq_annotation_active_thread_field",
            "thread_id",
            "field",
            unique=True,
            postgresql_where=text("status = 'active' AND message_id IS NULL"),
        ),
        Index(
            "uq_annotation_active_message_field",
            "message_id",
            "field",
            unique=True,
            postgresql_where=text("status = 'active' AND message_id IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    thread_id: Mapped[int] = mapped_column(ForeignKey("thread.id", ondelete="CASCADE"), index=True)
    message_id: Mapped[int | None] = mapped_column(ForeignKey("message.id", ondelete="CASCADE"))
    stage: Mapped[str] = mapped_column(String(32))
    field: Mapped[str] = mapped_column(String(32))
    action: Mapped[str] = mapped_column(String(16), default="correct", server_default="correct")
    old_value: Mapped[Any] = mapped_column(JSONB, nullable=False)
    new_value: Mapped[Any] = mapped_column(JSONB, nullable=False)
    # Baseline of this field before the first override, including coupled metadata.
    original_state: Mapped[dict[str, Any]]
    reason: Mapped[str] = mapped_column(Text, default="", server_default="")
    created_by_id: Mapped[int] = mapped_column(ForeignKey("app_user.id"))
    status: Mapped[str] = mapped_column(String(32), default="active", server_default="active")
    confirmation_status: Mapped[str] = mapped_column(
        String(32), default="pending", server_default="pending"
    )
    # Only the confirmation service sets a purpose, never annotation creation.
    purpose: Mapped[str | None] = mapped_column(String(32))
    supersedes_id: Mapped[int | None] = mapped_column(ForeignKey("annotation.id"))
    revoked_by_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id"))
    revoked_at: Mapped[datetime | None]
    # Nullable until the full immutable configuration snapshots are introduced in M2.
    effective_config_id: Mapped[int | None] = mapped_column(BigInteger)
