"""The collector mailbox cursor, in memory for tests and in Postgres for the worker."""

from dataclasses import dataclass, replace
from datetime import datetime
from typing import Protocol

from sqlalchemy.orm import Session, sessionmaker

from app.core.db import session_scope
from app.models.gmail_sync import SYNC_ROW_ID, GmailSyncState


@dataclass(slots=True)
class GmailCursor:
    history_id: str | None = None
    last_success_at: datetime | None = None
    latest_seen_at: datetime | None = None
    phase: str = "idle"
    manual: bool = False
    backfill_after: datetime | None = None
    backfill_before: datetime | None = None
    page_token: str | None = None
    pending_history_id: str | None = None
    pages_done: int = 0
    messages_seen: int = 0
    pause_reason: str | None = None

    def copy(self) -> "GmailCursor":
        return replace(self)


class GmailSyncStore(Protocol):
    def load(self) -> GmailCursor:
        """A copy of the cursor. Changes apply only after `save`."""

    def save(self, cursor: GmailCursor) -> None:
        """Replace the stored cursor."""


class MemoryGmailSyncStore:
    def __init__(self, cursor: GmailCursor | None = None) -> None:
        self.cursor = cursor.copy() if cursor is not None else GmailCursor()

    def load(self) -> GmailCursor:
        return self.cursor.copy()

    def save(self, cursor: GmailCursor) -> None:
        self.cursor = cursor.copy()


class DatabaseGmailSyncStore:
    def __init__(self, factory: sessionmaker[Session]) -> None:
        self.factory = factory

    def load(self) -> GmailCursor:
        with session_scope(self.factory) as session:
            row = session.get(GmailSyncState, SYNC_ROW_ID)
            if row is None:
                row = GmailSyncState(id=SYNC_ROW_ID)
                session.add(row)
                session.flush()
            return _cursor(row)

    def save(self, cursor: GmailCursor) -> None:
        with session_scope(self.factory) as session:
            row = session.get(GmailSyncState, SYNC_ROW_ID)
            if row is None:
                row = GmailSyncState(id=SYNC_ROW_ID)
                session.add(row)
            row.history_id = cursor.history_id
            row.last_success_at = cursor.last_success_at
            row.latest_seen_at = cursor.latest_seen_at
            row.phase = cursor.phase
            row.manual = cursor.manual
            row.backfill_after = cursor.backfill_after
            row.backfill_before = cursor.backfill_before
            row.page_token = cursor.page_token
            row.pending_history_id = cursor.pending_history_id
            row.pages_done = cursor.pages_done
            row.messages_seen = cursor.messages_seen
            row.pause_reason = cursor.pause_reason


def _cursor(row: GmailSyncState) -> GmailCursor:
    return GmailCursor(
        history_id=row.history_id,
        last_success_at=row.last_success_at,
        latest_seen_at=row.latest_seen_at,
        phase=row.phase,
        manual=row.manual,
        backfill_after=row.backfill_after,
        backfill_before=row.backfill_before,
        page_token=row.page_token,
        pending_history_id=row.pending_history_id,
        pages_done=row.pages_done,
        messages_seen=row.messages_seen,
        pause_reason=row.pause_reason,
    )
