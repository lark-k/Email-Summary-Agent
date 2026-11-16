"""Who activated or rolled back a configuration, and what the gate said."""

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, ForeignKey, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class ConfigAudit(Base):
    __tablename__ = "config_audit"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    action: Mapped[str] = mapped_column(String(32))
    actor_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("app_user.id"))
    from_config_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("effective_config.id")
    )
    to_config_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("effective_config.id"))
    gate_status: Mapped[str | None] = mapped_column(String(32))
    reasons: Mapped[list[Any]] = mapped_column(JSONB)
    signature: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
