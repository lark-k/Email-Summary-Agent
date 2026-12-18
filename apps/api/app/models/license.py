"""License decisions and the durable queue. No delivery or authorization changes here."""

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class LicenseDecision(TimestampMixin, Base):
    __tablename__ = "license_decision"
    __table_args__ = (
        CheckConstraint(
            "status IN ('not_dispatched','review','pending','failed','dispatched')",
            name="license_status",
        ),
    )

    thread_id: Mapped[int] = mapped_column(
        ForeignKey("thread.id", ondelete="CASCADE"), primary_key=True
    )
    message_id: Mapped[int] = mapped_column(ForeignKey("message.id", ondelete="CASCADE"))
    effective_config_id: Mapped[int] = mapped_column(ForeignKey("effective_config.id"))
    intent: Mapped[str | None] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(32), index=True)
    details: Mapped[dict[str, Any]]


class LicenseTask(TimestampMixin, Base):
    __tablename__ = "license_task"
    __table_args__ = (
        UniqueConstraint("thread_id", "intent", "request_key"),
        Index("ix_license_task_due", "status", "retry_at"),
        CheckConstraint("intent IN ('activation','reset','trial','renew')", name="dispatch_intent"),
        CheckConstraint("status IN ('pending','held','dispatched')", name="task_status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    # Stable across a retry and clarifying replies. Never persist extracted keys here.
    request_key: Mapped[str] = mapped_column(String(64), server_default="initial")
    agent_result: Mapped[dict[str, Any] | None]
    attempts: Mapped[int] = mapped_column(server_default="0")
    retry_at: Mapped[datetime | None]
    thread_id: Mapped[int] = mapped_column(ForeignKey("thread.id", ondelete="CASCADE"))
    message_id: Mapped[int] = mapped_column(ForeignKey("message.id", ondelete="CASCADE"))
    intent: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(32))
    effective_config_id: Mapped[int] = mapped_column(ForeignKey("effective_config.id"))
