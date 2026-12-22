"""One-time cutover from the trackers. A replay cannot restore deleted mail or votes."""

from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class HistoricalImport(Base):
    __tablename__ = "historical_import"

    name: Mapped[str] = mapped_column(String(32), primary_key=True)
    author_id: Mapped[int] = mapped_column(ForeignKey("app_user.id"))
    digest: Mapped[str] = mapped_column(String(64), unique=True)
    summary: Mapped[dict[str, Any]]
    # Aggregate out-of-fold experiments have a different population from EvalRun.
    baselines: Mapped[dict[str, Any]]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class HistoricalAnnotation(Base):
    __tablename__ = "historical_annotation"
    __table_args__ = (
        CheckConstraint("holdout_row IS NULL OR holdout_row >= 2", name="holdout_row"),
    )

    archive_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    batch: Mapped[str] = mapped_column(ForeignKey("historical_import.name"))
    annotation_id: Mapped[int | None] = mapped_column(
        ForeignKey("annotation.id", ondelete="SET NULL"), unique=True
    )
    confirmation_id: Mapped[int | None] = mapped_column(
        ForeignKey("annotation_confirmation.id", ondelete="SET NULL"), unique=True
    )
    group_id: Mapped[int] = mapped_column(ForeignKey("dataset_group.id"), index=True)
    sources: Mapped[list[dict[str, Any]]]
    # Exact platform cohort, distinct from other cases held back by the same group.
    holdout_row: Mapped[int | None] = mapped_column(unique=True)
    has_customer_text: Mapped[bool]
