"""Mined proposals and their administrator decisions; no automatic activation."""

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class Suggestion(Base):
    __tablename__ = "suggestion"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('domain_filter', 'category_hint', 'cleaning_rule', 'distinction')",
            name="kind",
        ),
        CheckConstraint(
            "status IN ('pending', 'accepted', 'rejected', 'stale', 'revoked')", name="status"
        ),
        CheckConstraint("support_count > 0", name="support_count"),
        CheckConstraint("window_start < window_end", name="window"),
        CheckConstraint("char_length(decision_note) <= 1000", name="decision_note_length"),
        CheckConstraint("char_length(revocation_note) <= 1000", name="revocation_note_length"),
        CheckConstraint(
            "(status IN ('pending', 'stale') AND decided_by_id IS NULL AND decided_at IS NULL "
            "AND accepted_payload IS NULL AND effective_config_id IS NULL "
            "AND decision_note IS NULL) "
            "OR (status = 'accepted' AND decided_by_id IS NOT NULL AND decided_at IS NOT NULL "
            "AND accepted_payload IS NOT NULL AND effective_config_id IS NOT NULL) "
            "OR (status = 'rejected' AND decided_by_id IS NOT NULL AND decided_at IS NOT NULL "
            "AND accepted_payload IS NULL AND effective_config_id IS NULL) "
            "OR (status = 'revoked' AND decided_by_id IS NOT NULL AND decided_at IS NOT NULL "
            "AND accepted_payload IS NOT NULL AND effective_config_id IS NOT NULL)",
            name="decision",
        ),
        CheckConstraint(
            "(status = 'revoked') = (revoked_by_id IS NOT NULL AND revoked_at IS NOT NULL)",
            name="revoked",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    kind: Mapped[str] = mapped_column(String(32))
    proposal_hash: Mapped[str] = mapped_column(String(64), unique=True)
    payload: Mapped[dict[str, Any]]
    evidence: Mapped[list[dict[str, Any]]]
    support_count: Mapped[int]
    status: Mapped[str] = mapped_column(String(16), default="pending", server_default="pending")
    window_start: Mapped[datetime]
    window_end: Mapped[datetime]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    refreshed_at: Mapped[datetime] = mapped_column(server_default=func.now())
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id"))
    decided_at: Mapped[datetime | None]
    decision_note: Mapped[str | None] = mapped_column(Text)
    accepted_payload: Mapped[dict[str, Any] | None]
    effective_config_id: Mapped[int | None] = mapped_column(ForeignKey("effective_config.id"))
    # The list entry this acceptance added; revoking removes only that one.
    filter_entry_id: Mapped[int | None] = mapped_column(
        ForeignKey("filter_entry.id", ondelete="SET NULL")
    )
    revoked_by_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id"))
    revoked_at: Mapped[datetime | None]
    revocation_note: Mapped[str | None] = mapped_column(Text)
