"""`GmailSource`: incremental sync of the collector mailbox.

The first run lists the configured lookback with `messages.list` and stores the
profile historyId taken before that list. Later runs call `history.list`. A 404
means the historyId expired: messages are listed again from the last success minus
the overlap window, and Message-ID dedup drops the overlap. A run that reaches the
page or time limit keeps its page token. The cursor advances only after `finish_sync`,
which the caller invokes once the yielded messages are stored.
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx2
import structlog
from pydantic import ValidationError
from sqlalchemy.orm import Session, sessionmaker

from app.connectors.base import (
    FetchErrorCode,
    FetchFailure,
    GmailMetadata,
    MailSource,
    NormalizedMessage,
)
from app.connectors.gmail_api import (
    GmailFetched,
    GmailMailbox,
    GmailSyncError,
    HistoryNotFound,
    HttpGmailClient,
    ServiceAccountAuthorizer,
    load_service_account,
)
from app.connectors.gmail_store import DatabaseGmailSyncStore, GmailCursor, GmailSyncStore
from app.connectors.mime import MessageParseError, parse_message
from app.core.config import Settings
from app.models.enums import MessageSource

logger = structlog.get_logger(__name__)

Fetched = NormalizedMessage | FetchFailure
_MODES = ("history", "backfill")


@dataclass(frozen=True, slots=True)
class _Outcome:
    messages: tuple[Fetched, ...]
    cursor: GmailCursor
    details: dict[str, object]


class GmailSource(MailSource):
    kind = MessageSource.GMAIL

    def __init__(
        self,
        mailbox: GmailMailbox,
        store: GmailSyncStore,
        settings: Settings,
        *,
        http: httpx2.Client | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.mailbox = mailbox
        self.store = store
        self.settings = settings
        self._http = http
        self.clock = clock or (lambda: datetime.now(UTC))
        self._outcome: _Outcome | None = None

    def close(self) -> None:
        if self._http is not None:
            self._http.close()

    def request_backfill(self, after: datetime, before: datetime | None) -> None:
        """List this window on the next `fetch`, without moving an existing historyId."""
        cursor = self.store.load()
        cursor.phase = "backfill"
        cursor.manual = True
        cursor.backfill_after = after
        cursor.backfill_before = before
        cursor.page_token = None
        cursor.pending_history_id = None
        cursor.pages_done = 0
        cursor.messages_seen = 0
        cursor.pause_reason = None
        self.store.save(cursor)

    def fetch(self) -> Iterator[Fetched]:
        self._outcome = None
        outcome = self._collect()
        self._outcome = outcome
        yield from outcome.messages

    def finish_sync(self) -> dict[str, object] | None:
        outcome = self._outcome
        self._outcome = None
        if outcome is None:
            return None
        self.store.save(outcome.cursor)
        logger.info(
            "gmail_sync_checkpoint",
            mode=outcome.details["mode"],
            paused=outcome.details["paused"],
            pages=outcome.details["pages"],
            messages=outcome.details["messages"],
            pause_reason=outcome.details["pause_reason"],
        )
        return outcome.details

    def _collect(self) -> _Outcome:
        cursor = self.store.load()
        started = self.clock()
        try:
            if cursor.phase == "history":
                return self._history(cursor, started)
            if cursor.phase == "backfill":
                return self._messages(cursor, started)
            if cursor.history_id is None:
                return self._begin_backfill(cursor, started, self._lookback(started), None)
            return self._history(cursor, started)
        except HistoryNotFound:
            fresh = self.store.load()
            fresh.page_token = None
            fresh.pending_history_id = None
            fresh.pages_done = 0
            fresh.messages_seen = 0
            fresh.manual = False
            fresh.pause_reason = None
            anchor = fresh.last_success_at or started
            after = anchor - timedelta(minutes=self.settings.gmail_history_overlap_minutes)
            return self._begin_backfill(fresh, started, after, None)

    def _begin_backfill(
        self, cursor: GmailCursor, started: datetime, after: datetime, before: datetime | None
    ) -> _Outcome:
        cursor.phase = "backfill"
        cursor.manual = False
        cursor.backfill_after = after
        cursor.backfill_before = before
        cursor.page_token = None
        cursor.pending_history_id = None
        cursor.pages_done = 0
        cursor.messages_seen = 0
        cursor.pause_reason = None
        return self._messages(cursor, started)

    def _history(self, cursor: GmailCursor, started: datetime) -> _Outcome:
        if not cursor.history_id:
            raise GmailSyncError("missing_history_id")
        token = cursor.page_token
        pages_this_run = 0
        found: list[Fetched] = []
        seen: set[str] = set()
        newest = cursor.history_id
        while True:
            reason = self._limit(started, pages_this_run)
            if reason:
                cursor.phase = "history"
                cursor.page_token = token
                return self._pause(cursor, "history", reason, found)
            page = self.mailbox.list_history(cursor.history_id, token)
            pages_this_run += 1
            cursor.pages_done += 1
            newest = page.history_id or newest
            self._take(cursor, found, seen, page.message_ids)
            if not page.next_page_token:
                cursor.history_id = newest
                cursor.last_success_at = self.clock()
                return self._done(cursor, "history", found)
            token = page.next_page_token

    def _messages(self, cursor: GmailCursor, started: datetime) -> _Outcome:
        if cursor.backfill_after is None:
            raise GmailSyncError("missing_backfill_window")
        self._capture_history(cursor)
        token = cursor.page_token
        pages_this_run = 0
        found: list[Fetched] = []
        seen: set[str] = set()
        query = _search(cursor.backfill_after, cursor.backfill_before)
        while True:
            reason = self._limit(started, pages_this_run)
            if reason:
                cursor.phase = "backfill"
                cursor.page_token = token
                return self._pause(cursor, "backfill", reason, found)
            page = self.mailbox.list_messages(query, token)
            pages_this_run += 1
            cursor.pages_done += 1
            self._take(cursor, found, seen, page.message_ids)
            if not page.next_page_token:
                return self._done(cursor, "backfill", found)
            token = page.next_page_token

    def _capture_history(self, cursor: GmailCursor) -> None:
        """Profile historyId from before the list, so mail that arrives during it is not skipped.

        A manual backfill keeps an existing historyId: it fills a date range and
        must not move the incremental cursor.
        """
        if cursor.manual and cursor.history_id:
            return
        if cursor.pending_history_id:
            return
        cursor.pending_history_id = self.mailbox.get_profile()

    def _take(
        self,
        cursor: GmailCursor,
        found: list[Fetched],
        seen: set[str],
        message_ids: tuple[str, ...],
    ) -> None:
        for message_id in message_ids:
            if message_id in seen:
                continue
            seen.add(message_id)
            item = self._one(message_id)
            found.append(item)
            cursor.messages_seen += 1
            if isinstance(item, NormalizedMessage):
                seen_at = item.internal_date
                if cursor.latest_seen_at is None or seen_at > cursor.latest_seen_at:
                    cursor.latest_seen_at = seen_at

    def _one(self, message_id: str) -> Fetched:
        fetched = self.mailbox.get_message(message_id)
        if fetched is None:
            return FetchFailure(
                source_ref=message_id, code=FetchErrorCode.READ_FAILED, detail="not_found"
            )
        try:
            return _normalize(fetched)
        except (MessageParseError, ValidationError, ValueError) as exc:
            return FetchFailure(
                source_ref=message_id, code=FetchErrorCode.PARSE_FAILED, detail=type(exc).__name__
            )

    def _limit(self, started: datetime, pages_this_run: int) -> str | None:
        if pages_this_run >= self.settings.gmail_sync_max_pages:
            return "page_limit"
        elapsed = (self.clock() - started).total_seconds()
        if pages_this_run and elapsed >= self.settings.gmail_sync_max_seconds:
            return "time_limit"
        return None

    def _lookback(self, now: datetime) -> datetime:
        return now - timedelta(days=self.settings.gmail_initial_lookback_days)

    def _pause(self, cursor: GmailCursor, mode: str, reason: str, found: list[Fetched]) -> _Outcome:
        cursor.pause_reason = reason
        return _Outcome(tuple(found), cursor.copy(), _public(cursor, mode, True, reason))

    def _done(self, cursor: GmailCursor, mode: str, found: list[Fetched]) -> _Outcome:
        if mode == "backfill" and not (cursor.manual and cursor.history_id):
            cursor.history_id = cursor.pending_history_id
            cursor.last_success_at = self.clock()
        cursor.phase = "idle"
        cursor.manual = False
        cursor.backfill_after = None
        cursor.backfill_before = None
        cursor.page_token = None
        cursor.pending_history_id = None
        cursor.pause_reason = None
        details = _public(cursor, mode, False, None)
        cursor.pages_done = 0
        cursor.messages_seen = 0
        return _Outcome(tuple(found), cursor.copy(), details)


def open_gmail_source(settings: Settings, session_factory: sessionmaker[Session]) -> GmailSource:
    """The collector mailbox. Raises ValueError when the Gmail settings are incomplete."""
    if settings.gmail_auth == "oauth":
        from app.connectors.oauth_tokens import RefreshTokenAuthorizer

        http = httpx2.Client(timeout=30.0)
        try:
            authorizer = RefreshTokenAuthorizer(session_factory, settings, "collector", http)
        except ValueError:
            http.close()
            raise
        return GmailSource(
            HttpGmailClient(http, authorizer),
            DatabaseGmailSyncStore(session_factory),
            settings,
            http=http,
        )
    if settings.google_service_account_file is None:
        raise ValueError("MAIL_SOURCE=gmail needs GOOGLE_SERVICE_ACCOUNT_FILE")
    if not settings.gmail_collector_user:
        raise ValueError("MAIL_SOURCE=gmail needs GMAIL_COLLECTOR_USER")
    info = load_service_account(settings.google_service_account_file)
    http = httpx2.Client(timeout=30.0)
    try:
        authorizer = ServiceAccountAuthorizer(info, settings.gmail_collector_user, http)
    except (ValueError, KeyError, TypeError) as exc:
        http.close()
        raise ValueError("GOOGLE_SERVICE_ACCOUNT_FILE is not a service account key") from exc
    return GmailSource(
        HttpGmailClient(http, authorizer),
        DatabaseGmailSyncStore(session_factory),
        settings,
        http=http,
    )


def normalized_gmail_message(fetched: GmailFetched) -> NormalizedMessage:
    """The pipeline message for one Gmail API record. Metadata comes from the API."""
    return _normalize(fetched)


def _search(after: datetime, before: datetime | None) -> str:
    # Gmail `after:` excludes that second, so step back one second to keep the window start.
    parts = [f"after:{int(after.timestamp()) - 1}"]
    if before is not None:
        parts.append(f"before:{int(before.timestamp())}")
    return " ".join(parts)


def _public(cursor: GmailCursor, mode: str, paused: bool, reason: str | None) -> dict[str, object]:
    if mode not in _MODES:
        raise GmailSyncError("invalid_response")
    return {
        "mode": mode,
        "paused": paused,
        "pages": cursor.pages_done,
        "messages": cursor.messages_seen,
        "history_id": cursor.history_id,
        "pause_reason": reason,
    }


def _normalize(fetched: GmailFetched) -> NormalizedMessage:
    parsed = parse_message(fetched.raw, source_ref=fetched.message_id)
    return parsed.model_copy(
        update={
            "source": MessageSource.GMAIL,
            "source_ref": fetched.message_id,
            "internal_date": fetched.internal_date,
            "gmail": GmailMetadata(
                message_id=fetched.message_id,
                thread_id=fetched.thread_id,
                history_id=fetched.history_id,
                label_ids=fetched.label_ids,
            ),
        }
    )
