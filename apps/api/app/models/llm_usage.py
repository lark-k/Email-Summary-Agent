from datetime import date

from sqlalchemy import BigInteger, CheckConstraint, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class LLMUsage(TimestampMixin, Base):
    """Model calls and tokens of one natural day (in the configured time zone) and model."""

    __tablename__ = "llm_usage"
    __table_args__ = (
        UniqueConstraint("usage_date", "provider", "model"),
        CheckConstraint("calls >= 0", name="calls_non_negative"),
        CheckConstraint("prompt_tokens >= 0", name="prompt_tokens_non_negative"),
        CheckConstraint("completion_tokens >= 0", name="completion_tokens_non_negative"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    usage_date: Mapped[date]
    provider: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(100))
    calls: Mapped[int] = mapped_column(default=0, server_default="0")
    prompt_tokens: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    completion_tokens: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
