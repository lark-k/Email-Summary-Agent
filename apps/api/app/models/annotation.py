"""Individual field annotations and their independently resolved current decision."""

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
        CheckConstraint(
            "(field <> 'business_label' AND is_license IS NULL "
            "AND license_label IS NULL AND subtype IS NULL) OR "
            "(field = 'business_label' AND is_license IS NOT NULL "
            "AND license_label IS NOT NULL AND ("
            "(is_license AND license_label IN ('activation','reset','trial','renew','unclassified')"
            " AND subtype IS NULL) OR "
            "(NOT is_license AND license_label = 'unclassified' AND subtype IS NOT NULL)))",
            name="business_labels",
        ),
        Index(
            "uq_annotation_active_thread_author",
            "thread_id",
            "field",
            "created_by_id",
            unique=True,
            postgresql_where=text("status = 'active' AND message_id IS NULL"),
        ),
        Index(
            "uq_annotation_active_message_author",
            "message_id",
            "field",
            "created_by_id",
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
    # A plain category correction carries no implicit License judgment.
    is_license: Mapped[bool | None]
    license_label: Mapped[str | None] = mapped_column(String(32))
    subtype: Mapped[str | None] = mapped_column(String(100))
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

    @property
    def platform_label(self) -> str | None:
        return self.new_value if self.field == "category" or self.is_license is False else None


class AnnotationDecision(TimestampMixin, Base):
    """The selected revision is the authoritative value, including its business labels."""

    __tablename__ = "annotation_decision"
    __table_args__ = (
        Index(
            "uq_decision_thread_field",
            "thread_id",
            "field",
            unique=True,
            postgresql_where=text("message_id IS NULL"),
        ),
        Index(
            "uq_decision_message_field",
            "message_id",
            "field",
            unique=True,
            postgresql_where=text("message_id IS NOT NULL"),
        ),
        CheckConstraint(
            "(status IN ('unlabeled', 'disputed') AND annotation_id IS NULL) OR "
            "(status IN ('labeled','reviewed') AND annotation_id IS NOT NULL)",
            name="status",
        ),
        CheckConstraint(
            "(status = 'reviewed' AND reviewed_by_id IS NOT NULL AND reviewed_at IS NOT NULL) OR "
            "(status <> 'reviewed' AND reviewed_by_id IS NULL AND reviewed_at IS NULL)",
            name="reviewer",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    thread_id: Mapped[int] = mapped_column(ForeignKey("thread.id", ondelete="CASCADE"))
    message_id: Mapped[int | None] = mapped_column(ForeignKey("message.id", ondelete="CASCADE"))
    field: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16))
    annotation_id: Mapped[int | None] = mapped_column(
        ForeignKey("annotation.id", ondelete="CASCADE"), unique=True
    )
    reviewed_by_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id"))
    reviewed_at: Mapped[datetime | None]
    # Captured at application time, since an unlocked field can change during a dispute.
    baseline: Mapped[dict[str, Any] | None]
