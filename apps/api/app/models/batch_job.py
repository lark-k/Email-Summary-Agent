"""One cancellable reprocess or evaluation job, with the estimate taken before any call."""

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, String, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import EMPTY_JSON_OBJECT, Base


class BatchJob(Base):
    """A bounded model run. It never sends a digest; that still needs a new revision."""

    __tablename__ = "batch_job"
    __table_args__ = (
        CheckConstraint("kind IN ('reprocess', 'eval')", name="kind"),
        CheckConstraint("estimated_count >= 0", name="estimated_count_non_negative"),
        CheckConstraint("estimated_tokens >= 0", name="estimated_tokens_non_negative"),
        CheckConstraint("processed_count >= 0", name="processed_non_negative"),
        CheckConstraint("finished_at IS NULL OR finished_at >= started_at", name="finish_order"),
        CheckConstraint(
            "("
            "status = 'running' AND reason IS NULL AND finished_at IS NULL"
            ") OR ("
            "status = 'rejected' AND reason IN ('batch_size', 'budget') AND finished_at IS NOT NULL"
            ") OR ("
            "status = 'succeeded' AND reason = 'completed' AND finished_at IS NOT NULL"
            ") OR ("
            "status = 'cancelled' AND reason = 'cancelled' AND finished_at IS NOT NULL"
            ") OR ("
            "status = 'budget_exhausted' AND reason = 'budget' AND finished_at IS NOT NULL"
            ") OR ("
            "status = 'failed' AND reason = 'failed' AND finished_at IS NOT NULL"
            ")",
            name="status",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(32))
    # Conversations and tokens the selection would cost, counted before the first call.
    estimated_count: Mapped[int]
    estimated_tokens: Mapped[int] = mapped_column(BigInteger)
    processed_count: Mapped[int] = mapped_column(default=0, server_default="0")
    reason: Mapped[str | None] = mapped_column(String(32))
    cancel_requested: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    started_at: Mapped[datetime] = mapped_column(server_default=func.now())
    finished_at: Mapped[datetime | None]
    # The configuration the job classifies with, and the example set an evaluation is
    # recorded against; a baseline evaluation pins the candidate's set.
    effective_config_id: Mapped[int | None] = mapped_column(ForeignKey("effective_config.id"))
    example_set_version_id: Mapped[int | None] = mapped_column(ForeignKey("example_set_version.id"))
    eval_run_id: Mapped[int | None] = mapped_column(ForeignKey("eval_run.id", ondelete="SET NULL"))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id"))
    # The selection fixed when the job was planned, so the run classifies what was estimated.
    params: Mapped[dict[str, Any]] = mapped_column(server_default=EMPTY_JSON_OBJECT)
