"""Cursor for the one collector mailbox.

One row. `phase` says whether the next sync continues a history listing, continues
a message listing, or starts from the saved historyId. A paused run keeps its page
token and does not advance `history_id`.
"""

from datetime import datetime

from sqlalchemy import CheckConstraint, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin

SYNC_ROW_ID = 1


class GmailSyncState(TimestampMixin, Base):
    __tablename__ = "gmail_sync_state"
    __table_args__ = (
        CheckConstraint("id = 1", name="single_row"),
        CheckConstraint("pages_done >= 0", name="pages_non_negative"),
        CheckConstraint("messages_seen >= 0", name="messages_non_negative"),
        CheckConstraint("phase IN ('idle', 'history', 'backfill')", name="phase"),
        CheckConstraint(
            "pause_reason IS NULL OR pause_reason IN ('page_limit', 'time_limit')",
            name="pause_reason",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    history_id: Mapped[str | None] = mapped_column(String(32))
    last_success_at: Mapped[datetime | None]
    latest_seen_at: Mapped[datetime | None]
    # idle: use history_id. history: resume history.list. backfill: resume messages.list.
    phase: Mapped[str] = mapped_column(String(16), default="idle", server_default="idle")
    manual: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    backfill_after: Mapped[datetime | None]
    backfill_before: Mapped[datetime | None]
    page_token: Mapped[str | None] = mapped_column(Text)
    # historyId captured at the start of a backfill and stored when that backfill finishes.
    pending_history_id: Mapped[str | None] = mapped_column(String(32))
    pages_done: Mapped[int] = mapped_column(default=0, server_default="0")
    messages_seen: Mapped[int] = mapped_column(default=0, server_default="0")
    pause_reason: Mapped[str | None] = mapped_column(String(32))
