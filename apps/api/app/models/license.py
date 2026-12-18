"""License decisions and the durable queue. No delivery or authorization changes here."""

from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, String, UniqueConstraint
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
        UniqueConstraint("thread_id", "intent"),
        CheckConstraint("intent IN ('activation','reset','trial','renew')", name="dispatch_intent"),
        CheckConstraint("status IN ('pending','held','dispatched')", name="task_status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    thread_id: Mapped[int] = mapped_column(ForeignKey("thread.id", ondelete="CASCADE"))
    message_id: Mapped[int] = mapped_column(ForeignKey("message.id", ondelete="CASCADE"))
    intent: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(32))
    effective_config_id: Mapped[int] = mapped_column(ForeignKey("effective_config.id"))
