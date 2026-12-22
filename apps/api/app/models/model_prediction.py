"""Immutable, text-free classification history, separate from the current decision."""

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class ModelPrediction(Base):
    __tablename__ = "model_prediction"
    __table_args__ = (
        CheckConstraint("workflow IN ('platform', 'license')", name="workflow"),
        CheckConstraint("source IN ('live', 'reprocess', 'eval')", name="source"),
        CheckConstraint("confidence BETWEEN 0 AND 1", name="confidence"),
        CheckConstraint("NOT (automatic AND needs_review)", name="decision"),
        CheckConstraint(
            "(source = 'eval' AND confirmation_id IS NOT NULL AND message_id IS NULL) OR "
            "(source <> 'eval' AND message_id IS NOT NULL AND confirmation_id IS NULL)",
            name="input",
        ),
        Index("ix_model_prediction_thread_history", "thread_id", "workflow", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    # A later header merge deletes the old thread. Keep its original id and follow
    # the moved message or confirmed annotation to find the surviving conversation.
    thread_id: Mapped[int] = mapped_column(BigInteger)
    message_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    confirmation_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    batch_job_id: Mapped[int | None] = mapped_column(ForeignKey("batch_job.id"), index=True)
    effective_config_id: Mapped[int | None] = mapped_column(ForeignKey("effective_config.id"))
    source: Mapped[str] = mapped_column(String(16))
    workflow: Mapped[str] = mapped_column(String(16))
    provider: Mapped[str] = mapped_column(Text)
    model_version: Mapped[str] = mapped_column(Text)
    predicted_category: Mapped[str] = mapped_column(String(64))
    scores: Mapped[dict[str, Any]]
    confidence: Mapped[float | None]
    automatic: Mapped[bool]
    needs_review: Mapped[bool]
    review_reasons: Mapped[list[str]]
    created_at: Mapped[datetime]
