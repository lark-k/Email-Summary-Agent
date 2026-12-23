"""Private classifier registry and independent evaluations. No second copy of the mail."""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base
from app.models.training_export import TrainingExport


class ModelBundle(Base):
    __tablename__ = "model_bundle"
    __table_args__ = (
        CheckConstraint("business_line IN ('platform', 'license')", name="line"),
        CheckConstraint("sha256 ~ '^[a-f0-9]{64}$' AND size_bytes > 0", name="file"),
        Index("ix_model_bundle_line_id", "business_line", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    business_line: Mapped[str] = mapped_column(String(16))
    sha256: Mapped[str] = mapped_column(String(64), unique=True)
    size_bytes: Mapped[int]
    schema_version: Mapped[int]
    settings_hash: Mapped[str] = mapped_column(String(64))
    training_export_id: Mapped[int] = mapped_column(ForeignKey("training_export.id"))
    training_export: Mapped[TrainingExport] = relationship(lazy="joined", innerjoin=True)
    # Older bundles lack the optional training file digest. Their batch is user-declared.
    training_verified: Mapped[bool]
    trained_at: Mapped[datetime]
    created_by_id: Mapped[int] = mapped_column(ForeignKey("app_user.id"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())

    @property
    def data_version(self) -> str:
        return self.training_export.data_version


class ModelEvaluation(Base):
    """Only a complete run can have a report. Release gates read EvalRun exclusively."""

    __tablename__ = "model_evaluation"
    __table_args__ = (
        CheckConstraint(
            "status IN ('running', 'failed', 'interrupted', 'cancelled', 'completed')",
            name="status",
        ),
        CheckConstraint(
            "batch_size BETWEEN 1 AND 1000 AND concurrency BETWEEN 1 AND 32 AND attempt > 0",
            name="limits",
        ),
        CheckConstraint(
            "total >= eligible AND eligible > 0 AND completed BETWEEN 0 AND eligible",
            name="counts",
        ),
        CheckConstraint(
            "(status = 'completed' AND completed = eligible AND report IS NOT NULL) OR "
            "(status <> 'completed' AND report IS NULL)",
            name="publication",
        ),
        Index(
            "uq_model_evaluation_running",
            "bundle_id",
            "dataset_version",
            unique=True,
            postgresql_where=text("status = 'running'"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    bundle_id: Mapped[int] = mapped_column(ForeignKey("model_bundle.id"), index=True)
    bundle: Mapped[ModelBundle] = relationship(lazy="joined", innerjoin=True)
    dataset_version: Mapped[str] = mapped_column(String(64))
    scoring_config: Mapped[dict[str, Any]]
    batch_size: Mapped[int]
    concurrency: Mapped[int]
    total: Mapped[int]
    eligible: Mapped[int]
    exclusions: Mapped[dict[str, Any]]
    completed: Mapped[int] = mapped_column(default=0)
    current_batch: Mapped[int] = mapped_column(default=1)
    status: Mapped[str] = mapped_column(String(16), default="running")
    attempt: Mapped[int] = mapped_column(default=1)
    reason: Mapped[str | None] = mapped_column(String(64))
    # SQL NULL distinguishes an unpublished report from any JSON value.
    report: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True), deferred=True)
    created_by_id: Mapped[int] = mapped_column(ForeignKey("app_user.id"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    finished_at: Mapped[datetime | None]


class ModelEvaluationItem(Base):
    """Positions and batch numbers are fixed before the first classifier request."""

    __tablename__ = "model_evaluation_item"
    __table_args__ = (
        UniqueConstraint("evaluation_id", "position"),
        CheckConstraint(
            "(position IS NULL AND exclusion IS NOT NULL AND batch_number IS NULL "
            "AND prediction_id IS NULL) OR (position IS NOT NULL AND position > 0 "
            "AND batch_number IS NOT NULL AND batch_number > 0 AND exclusion IS NULL "
            "AND eval_case_id IS NOT NULL AND input_hash IS NOT NULL)",
            name="selection",
        ),
        Index(
            "ix_model_evaluation_item_pending",
            "evaluation_id",
            "position",
            postgresql_where=text("prediction_id IS NULL AND position IS NOT NULL"),
        ),
    )

    evaluation_id: Mapped[int] = mapped_column(ForeignKey("model_evaluation.id"), primary_key=True)
    # Source rows can be withdrawn, merged or removed. Keep the original identities.
    thread_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    confirmation_id: Mapped[int] = mapped_column(BigInteger)
    eval_case_id: Mapped[int | None] = mapped_column(BigInteger)
    input_hash: Mapped[str | None] = mapped_column(String(64))
    expected: Mapped[str] = mapped_column(String(64))
    exclusion: Mapped[str | None] = mapped_column(String(32))
    position: Mapped[int | None]
    batch_number: Mapped[int | None]
    prediction_id: Mapped[int | None] = mapped_column(
        ForeignKey("model_prediction.id"), unique=True
    )
    first_category: Mapped[str | None] = mapped_column(String(64))
    first_automatic: Mapped[bool | None]
    # No customer text. Older runs did not capture the first distribution or routing inputs.
    platform_evidence: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    updates: Mapped[int | None]
    failure: Mapped[str | None] = mapped_column(String(64))
