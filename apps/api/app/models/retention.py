"""Legal hold and rules that keep mail out of the model, examples and evaluation."""

from datetime import date, datetime

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class LegalHold(Base):
    __tablename__ = "legal_hold"
    __table_args__ = (
        UniqueConstraint("thread_id"),
        CheckConstraint("char_length(reason) > 0", name="reason_present"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    thread_id: Mapped[int] = mapped_column(ForeignKey("thread.id", ondelete="CASCADE"))
    expires_on: Mapped[date]
    reason: Mapped[str] = mapped_column(Text)
    created_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class ContentRestriction(Base):
    """Mail matching this rule is handled by a person, not the model or the learning sets."""

    __tablename__ = "content_restriction"
    __table_args__ = (
        UniqueConstraint("target", "value"),
        CheckConstraint("target IN ('group', 'domain', 'sender', 'thread')", name="target"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    target: Mapped[str] = mapped_column(String(16))
    # Group id, domain, sender address, or thread id, stored lowercase for addresses.
    value: Mapped[str] = mapped_column(String(320))
    created_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
