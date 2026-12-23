"""Frozen held-out cases and one offline evaluation of them."""

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class EvalCase(Base):
    """Minimal input and expected label, kept after the mail body is deleted."""

    __tablename__ = "eval_case"
    __table_args__ = (
        CheckConstraint(
            "(business_line = 'platform' AND category IS NOT NULL AND "
            "(license_label IS NULL OR license_label = 'unclassified')) OR "
            "(business_line = 'license' AND category IS NULL AND license_label IS NOT NULL "
            "AND license_label IN ('activation','reset','trial','renew','unclassified'))",
            name="labels",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    confirmation_id: Mapped[int] = mapped_column(
        ForeignKey("annotation_confirmation.id", ondelete="CASCADE"), unique=True
    )
    thread_id: Mapped[int] = mapped_column(ForeignKey("thread.id", ondelete="CASCADE"), index=True)
    business_line: Mapped[str] = mapped_column(String(16), server_default="platform")
    # Non-License cases carry both a platform target and a negative License target.
    license_label: Mapped[str | None] = mapped_column(String(32))
    subtype: Mapped[str | None] = mapped_column(String(100))
    category: Mapped[str | None] = mapped_column(String(64))
    is_marketing: Mapped[bool]
    subject: Mapped[str | None] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    # Character offsets into the existing redacted input. No second copy of the mail.
    post_starts: Mapped[list[int] | None] = mapped_column(ARRAY(Integer))
    content_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    # An admin can keep the text past the default retention.
    retention_until: Mapped[date | None]
    # Set when the text is removed. The expected label stays.
    disabled_at: Mapped[datetime | None]


class EvalRun(Base):
    __tablename__ = "eval_run"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    effective_config_id: Mapped[int | None] = mapped_column(ForeignKey("effective_config.id"))
    macro_f1: Mapped[float | None]
    ad_false_kill_rate: Mapped[float | None]
    parsing_pass_rate: Mapped[float | None]
    recall: Mapped[dict[str, Any]]
    confusion: Mapped[dict[str, Any]]
    case_count: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    license_report: Mapped["EvalLicenseReport | None"] = relationship(viewonly=True)


class EvalLicenseReport(Base):
    """One independent License matrix per run. Never part of the platform release gate."""

    __tablename__ = "eval_license_report"
    __table_args__ = (CheckConstraint("shared_count >= 0", name="shared_count"),)

    eval_run_id: Mapped[int] = mapped_column(
        ForeignKey("eval_run.id", ondelete="CASCADE"), primary_key=True
    )
    dataset_version: Mapped[str] = mapped_column(String(64))
    shared_count: Mapped[int]
    confusion: Mapped[dict[str, Any]]
    supplemented: Mapped[bool]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class EvalResult(Base):
    __tablename__ = "eval_result"
    __table_args__ = (UniqueConstraint("eval_run_id", "eval_case_id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    eval_run_id: Mapped[int] = mapped_column(
        ForeignKey("eval_run.id", ondelete="CASCADE"), index=True
    )
    eval_case_id: Mapped[int] = mapped_column(ForeignKey("eval_case.id", ondelete="CASCADE"))
    expected_category: Mapped[str] = mapped_column(String(64))
    predicted_category: Mapped[str] = mapped_column(String(64))
    expected_marketing: Mapped[bool]
    predicted_marketing: Mapped[bool]
    predictions: Mapped[dict[str, Any] | None]
    correct: Mapped[bool]
