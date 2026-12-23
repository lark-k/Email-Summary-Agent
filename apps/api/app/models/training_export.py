"""Training file provenance. Keep the selection after source cleanup, never a second mailbox."""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class TrainingExport(Base):
    __tablename__ = "training_export"
    __table_args__ = (
        CheckConstraint("business_line IN ('platform', 'license')", name="line"),
        CheckConstraint(
            "included > 0 AND excluded >= 0 AND priority BETWEEN 0 AND included", name="counts"
        ),
        Index("ix_training_export_line_id", "business_line", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    business_line: Mapped[str] = mapped_column(String(16))
    data_version: Mapped[str] = mapped_column(String(64))
    included: Mapped[int]
    excluded: Mapped[int]
    priority: Mapped[int]
    created_by_id: Mapped[int] = mapped_column(ForeignKey("app_user.id"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class TrainingExportItem(Base):
    __tablename__ = "training_export_item"
    __table_args__ = (
        UniqueConstraint("batch_id", "position"),
        CheckConstraint(
            "(position IS NULL AND reason IS NOT NULL) OR "
            "(position IS NOT NULL AND position > 0 AND reason IS NULL AND dataset = 'train' "
            "AND group_id IS NOT NULL AND confirmation_id IS NOT NULL)",
            name="selection",
        ),
    )

    batch_id: Mapped[int] = mapped_column(ForeignKey("training_export.id"), primary_key=True)
    # Source threads can merge and their original decisions can be withdrawn.
    thread_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    annotation_id: Mapped[int] = mapped_column(BigInteger)
    confirmation_id: Mapped[int | None] = mapped_column(BigInteger)
    group_id: Mapped[int | None] = mapped_column(BigInteger)
    fold: Mapped[int | None]
    dataset: Mapped[str] = mapped_column(String(16))
    category: Mapped[str] = mapped_column(String(64))
    subtype: Mapped[str | None] = mapped_column(String(100))
    # The prediction log is append-only and enforces its own retention boundary.
    prediction_id: Mapped[int | None] = mapped_column(BigInteger)
    position: Mapped[int | None]
    reason: Mapped[str | None] = mapped_column(String(32))
