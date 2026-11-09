from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, Index, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import EMPTY_JSON_OBJECT, Base
from app.models.enums import JobStatus, enum_type


class JobRun(Base):
    """One execution of a scheduled or manual job (sync, classify, digest, ...)."""

    __tablename__ = "job_run"
    __table_args__ = (
        Index("ix_job_run_job_name_started_at", "job_name", "started_at"),
        CheckConstraint("finished_at IS NULL OR finished_at >= started_at", name="finish_order"),
        CheckConstraint("attempt >= 1", name="attempt_positive"),
        CheckConstraint("processed_count >= 0", name="processed_non_negative"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    job_name: Mapped[str] = mapped_column(String(64))
    status: Mapped[JobStatus] = mapped_column(
        enum_type(JobStatus, "job_status"),
        default=JobStatus.RUNNING,
        server_default=JobStatus.RUNNING.value,
    )
    attempt: Mapped[int] = mapped_column(default=1, server_default="1")
    started_at: Mapped[datetime] = mapped_column(server_default=func.now())
    finished_at: Mapped[datetime | None]
    processed_count: Mapped[int] = mapped_column(default=0, server_default="0")
    # Per-step counts and durations.
    details: Mapped[dict[str, Any]] = mapped_column(default=dict, server_default=EMPTY_JSON_OBJECT)
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_detail: Mapped[str | None] = mapped_column(Text)
