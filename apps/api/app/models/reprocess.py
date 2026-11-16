"""A proposed classification that does not replace the current result until confirmed."""

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, String, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class ReprocessProposal(Base):
    __tablename__ = "reprocess_proposal"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'applied', 'discarded')", name="status"),
        Index(
            "uq_reprocess_proposal_pending_thread",
            "thread_id",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    thread_id: Mapped[int] = mapped_column(ForeignKey("thread.id", ondelete="CASCADE"), index=True)
    effective_config_id: Mapped[int | None] = mapped_column(ForeignKey("effective_config.id"))
    classified_message_id: Mapped[int | None] = mapped_column(
        ForeignKey("message.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(16), default="pending", server_default="pending")
    proposed: Mapped[dict[str, Any]]
    diff: Mapped[list[dict[str, Any]]]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
