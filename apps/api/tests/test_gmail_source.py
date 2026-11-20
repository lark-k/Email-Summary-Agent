"""Gmail sync against a fake mailbox and recorded Gmail API responses.

No test contacts Google. The service-account test checks the requested scope and the
impersonated user, then stops before a real token exchange would matter: the token
endpoint is the mock transport.
"""

import base64
import io
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs

import httpx2
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from pydantic import ValidationError
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.cli import EXIT_ERROR, EXIT_OK, main
from app.connectors.base import FetchFailure, NormalizedMessage
from app.connectors.gmail_api import (
    GMAIL_READONLY_SCOPE,
    GmailFetched,
    GmailSyncError,
    HistoryNotFound,
    HistoryPage,
    HttpGmailClient,
    MessagePage,
    ServiceAccountAuthorizer,
)
from app.connectors.gmail_source import GmailSource
from app.connectors.gmail_store import DatabaseGmailSyncStore, GmailCursor, MemoryGmailSyncStore
from app.core.config import Settings
from app.delivery.file_outbox import FileOutbox
from app.llm.fake import FakeLLM
from app.models import Message
from app.models.enums import JobStatus, MessageSource
from app.pipeline.run import PipelineConfig
from app.worker.jobs import run_job
from app.worker.tasks import GMAIL_BACKFILL_PAUSED, SYNC_FAILED, WorkerServices, sync_job

FIXTURES = Path(__file__).parent / "fixtures" / "gmail"
NOW = datetime(2026, 11, 19, tzinfo=UTC)
HEADER_TIME = datetime(2026, 11, 5, 2, 20, tzinfo=UTC)


class Clock:
    def __init__(self, now: datetime = NOW) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


class Expired:
    """Stand-in for a history.list response of 404."""


class FakeMailbox:
    def __init__(self) -> None:
        self.profile_id = "500"
        self.profile_calls = 0
        self.history_pages: list[HistoryPage | Expired] = []
        self.history_calls: list[tuple[str, str | None]] = []
        self.message_pages: list[MessagePage] = []
        self.queries: list[tuple[str, str | None]] = []
        self.messages: dict[str, GmailFetched | None] = {}
        self.gets: list[str] = []
        self.clock: Clock | None = None
        self.advance = timedelta(0)

    def get_profile(self) -> str:
        self.profile_calls += 1
        return self.profile_id

    def list_history(self, start_history_id: str, page_token: str | None) -> HistoryPage:
        self.history_calls.append((start_history_id, page_token))
        self._tick()
        page = self.history_pages.pop(0)
        if isinstance(page, Expired):
            raise HistoryNotFound()
        return page

    def list_messages(self, query: str, page_token: str | None) -> MessagePage:
        self.queries.append((query, page_token))
        self._tick()
        return self.message_pages.pop(0)

    def get_message(self, message_id: str) -> GmailFetched | None:
        self.gets.append(message_id)
        return self.messages[message_id]

    def _tick(self) -> None:
        if self.clock is not None and self.advance:
            self.clock.now += self.advance


class StaticAuth:
    def authorization(self) -> str:
        return "Bearer recorded"


def fetched(
    message_id: str,
    *,
    thread_id: str = "t-1",
    when: datetime | None = None,
    labels: tuple[str, ...] = ("INBOX",),
    history_id: str = "9",
    raw: bytes | None = None,
) -> GmailFetched:
    body = (
        raw
        or (
            f"From: Ada <ada@contoso.example>\r\nTo: sales@example.com\r\n"
            f"Subject: {message_id}\r\nDate: Thu, 05 Nov 2026 10:20:00 +0800\r\n"
            f"Message-ID: <{message_id}@contoso.example>\r\n\r\nHello\r\n"
        ).encode()
    )
    return GmailFetched(message_id, thread_id, history_id, labels, when or HEADER_TIME, body)


def gmail_source(
    mailbox: FakeMailbox,
    store: MemoryGmailSyncStore | None = None,
    *,
    clock: Clock | None = None,
    **overrides: object,
) -> tuple[GmailSource, MemoryGmailSyncStore]:
    kept = store or MemoryGmailSyncStore()
    values: dict[str, object] = {
        "gmail_sync_max_pages": 10,
        "gmail_sync_max_seconds": 600,
        "gmail_initial_lookback_days": 7,
        "gmail_history_overlap_minutes": 15,
    }
    values.update(overrides)
    settings = Settings(_env_file=None, **values)
    return GmailSource(mailbox, kept, settings, clock=clock), kept


def recorded(name: str) -> dict[str, object]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def transport(routes: dict[str, dict[str, object]]) -> httpx2.MockTransport:
    ordered = sorted(routes.items(), key=lambda item: len(item[0]), reverse=True)

    def handler(request: httpx2.Request) -> httpx2.Response:
        for suffix, payload in ordered:
            if request.url.path.endswith(suffix):
                return httpx2.Response(200, json=payload)
        return httpx2.Response(404, json={"error": {"code": 404, "message": "missing"}})

    return httpx2.MockTransport(handler)


@pytest.fixture
def factory(db_session: Session) -> sessionmaker[Session]:
    return sessionmaker(
        bind=db_session.connection(),
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
    )


class TestInitialAndIncremental:
    def test_first_sync_lists_seven_days_and_stores_the_profile_history_id(self) -> None:
        clock = Clock()
        box = FakeMailbox()
        box.profile_id = "700"
        box.message_pages = [MessagePage(("m1",), None)]
        box.messages["m1"] = fetched("m1", when=datetime(2026, 11, 18, tzinfo=UTC))
        src, store = gmail_source(box, clock=clock)
        [message] = list(src.fetch())
        progress = src.finish_sync()

        start = NOW - timedelta(days=7)
        assert box.history_calls == []
        assert box.profile_calls == 1
        assert box.queries == [(f"after:{int(start.timestamp()) - 1}", None)]
        assert isinstance(message, NormalizedMessage)
        assert message.source is MessageSource.GMAIL
        assert message.internal_date == datetime(2026, 11, 18, tzinfo=UTC)
        assert message.gmail is not None and message.gmail.thread_id == "t-1"
        assert progress == {
            "mode": "backfill",
            "paused": False,
            "pages": 1,
            "messages": 1,
            "history_id": "700",
            "pause_reason": None,
        }
        assert store.cursor.history_id == "700"
        assert store.cursor.phase == "idle"
        assert store.cursor.last_success_at == NOW
        assert store.cursor.pages_done == 0

    def test_cursor_waits_until_finish_sync(self) -> None:
        box = FakeMailbox()
        box.message_pages = [MessagePage((), None)]
        box.profile_id = "1"
        src, store = gmail_source(box)
        assert list(src.fetch()) == []

        assert store.cursor.history_id is None
        src.finish_sync()
        assert store.cursor.history_id == "1"

    def test_later_sync_uses_history_list(self) -> None:
        box = FakeMailbox()
        box.history_pages = [HistoryPage("150", ("m1",), None)]
        box.messages["m1"] = fetched("m1", labels=("INBOX", "CATEGORY_PERSONAL"), history_id="150")
        store = MemoryGmailSyncStore(GmailCursor(history_id="100", last_success_at=NOW))
        src, store = gmail_source(box, store, clock=Clock())
        [message] = [item for item in src.fetch() if isinstance(item, NormalizedMessage)]
        src.finish_sync()

        assert box.profile_calls == 0
        assert box.history_calls == [("100", None)]
        assert message.gmail is not None
        assert message.gmail.label_ids == ("INBOX", "CATEGORY_PERSONAL")
        assert message.gmail.history_id == "150"
        assert store.cursor.history_id == "150"
        assert store.cursor.last_success_at == NOW

    def test_a_repeated_id_in_one_page_is_fetched_once(self) -> None:
        box = FakeMailbox()
        box.history_pages = [HistoryPage("110", ("m1", "m1"), None)]
        box.messages["m1"] = fetched("m1")
        src, _store = gmail_source(
            box, MemoryGmailSyncStore(GmailCursor(history_id="100", last_success_at=NOW))
        )
        list(src.fetch())

        assert box.gets == ["m1"]


class TestExpiredHistory:
    def test_404_lists_from_the_last_success_minus_the_overlap(self) -> None:
        last_success = datetime(2026, 11, 5, 2, 0, tzinfo=UTC)
        box = FakeMailbox()
        box.profile_id = "300"
        box.history_pages = [Expired()]
        box.message_pages = [MessagePage(("m1",), None)]
        box.messages["m1"] = fetched("m1")
        src, store = gmail_source(
            box,
            MemoryGmailSyncStore(GmailCursor(history_id="100", last_success_at=last_success)),
            clock=Clock(),
        )
        list(src.fetch())
        src.finish_sync()

        window = last_success - timedelta(minutes=15)
        assert box.history_calls == [("100", None)]
        assert box.queries == [(f"after:{int(window.timestamp()) - 1}", None)]
        assert store.cursor.history_id == "300"
        assert store.cursor.phase == "idle"
        assert store.cursor.last_success_at == NOW


class TestLimits:
    def test_page_limit_pauses_and_the_next_run_resumes_without_repeating(self) -> None:
        box = FakeMailbox()
        box.history_pages = [
            HistoryPage("110", ("m1",), "tok"),
            HistoryPage("120", ("m2",), None),
        ]
        box.messages = {"m1": fetched("m1"), "m2": fetched("m2", thread_id="t-2")}
        store = MemoryGmailSyncStore(GmailCursor(history_id="100", last_success_at=NOW))
        src, store = gmail_source(box, store, clock=Clock(), gmail_sync_max_pages=1)
        first = [item for item in src.fetch() if isinstance(item, NormalizedMessage)]
        paused = src.finish_sync()

        assert [item.gmail.message_id for item in first if item.gmail] == ["m1"]
        assert paused is not None and paused["paused"] is True
        assert paused["pause_reason"] == "page_limit"
        assert store.cursor.history_id == "100"
        assert store.cursor.phase == "history"
        assert store.cursor.page_token == "tok"

        second = [item for item in src.fetch() if isinstance(item, NormalizedMessage)]
        done = src.finish_sync()
        assert [item.gmail.message_id for item in second if item.gmail] == ["m2"]
        assert box.history_calls == [("100", None), ("100", "tok")]
        assert done is not None and done["paused"] is False
        assert store.cursor.history_id == "120"
        assert store.cursor.phase == "idle"
        assert store.cursor.page_token is None

    def test_time_limit_stops_before_the_next_page(self) -> None:
        clock = Clock()
        box = FakeMailbox()
        box.clock = clock
        box.advance = timedelta(seconds=10)
        box.message_pages = [MessagePage(("m1",), "tok"), MessagePage(("m2",), None)]
        box.messages = {"m1": fetched("m1"), "m2": fetched("m2")}
        src, store = gmail_source(box, clock=clock, gmail_sync_max_seconds=5)
        [message] = [item for item in src.fetch() if isinstance(item, NormalizedMessage)]
        progress = src.finish_sync()

        assert message.gmail is not None and message.gmail.message_id == "m1"
        assert progress is not None and progress["pause_reason"] == "time_limit"
        assert store.cursor.phase == "backfill"
        assert store.cursor.page_token == "tok"
        assert len(box.message_pages) == 1


class TestManualBackfill:
    def test_a_manual_window_does_not_move_an_existing_history_id(self) -> None:
        kept = datetime(2026, 11, 1, tzinfo=UTC)
        box = FakeMailbox()
        box.profile_id = "999"
        box.message_pages = [MessagePage(("m1",), None)]
        box.messages["m1"] = fetched("m1")
        store = MemoryGmailSyncStore(GmailCursor(history_id="100", last_success_at=kept))
        src, store = gmail_source(box, store, clock=Clock())
        src.request_backfill(datetime(2026, 11, 3, tzinfo=UTC), datetime(2026, 11, 4, tzinfo=UTC))
        list(src.fetch())
        src.finish_sync()

        assert box.history_calls == []
        assert box.profile_calls == 0
        after = int(datetime(2026, 11, 3, tzinfo=UTC).timestamp()) - 1
        before = int(datetime(2026, 11, 4, tzinfo=UTC).timestamp())
        assert box.queries == [(f"after:{after} before:{before}", None)]
        assert store.cursor.history_id == "100"
        assert store.cursor.last_success_at == kept
        assert store.cursor.manual is False
        assert store.cursor.phase == "idle"

    def test_a_deleted_message_does_not_stop_the_page(self) -> None:
        box = FakeMailbox()
        box.history_pages = [HistoryPage("110", ("gone", "m1"), None)]
        box.messages = {"gone": None, "m1": fetched("m1")}
        src, store = gmail_source(
            box, MemoryGmailSyncStore(GmailCursor(history_id="100", last_success_at=NOW))
        )
        items = list(src.fetch())
        src.finish_sync()

        assert isinstance(items[0], FetchFailure)
        assert items[0].code == "read_failed"
        assert isinstance(items[1], NormalizedMessage)
        assert store.cursor.history_id == "110"


class TestRecordedApi:
    def test_recorded_history_keeps_gmail_metadata_and_internal_date(self) -> None:
        message = recorded("message.json")
        http = httpx2.Client(
            transport=transport(
                {
                    "/history": recorded("history_list.json"),
                    "/messages/18c0f0a1b2c3": message,
                }
            )
        )
        store = MemoryGmailSyncStore(GmailCursor(history_id="179000", last_success_at=NOW))
        src = GmailSource(
            HttpGmailClient(http, StaticAuth()),
            store,
            Settings(_env_file=None),
            http=http,
            clock=Clock(),
        )
        try:
            [item] = list(src.fetch())
            src.finish_sync()
        finally:
            src.close()

        assert isinstance(item, NormalizedMessage)
        assert item.subject == "Quote for November"
        assert item.gmail is not None
        assert (item.gmail.thread_id, item.gmail.message_id) == ("18c0f0a1b2c0", "18c0f0a1b2c3")
        assert item.gmail.label_ids == ("INBOX", "CATEGORY_PERSONAL")
        assert item.internal_date == datetime.fromtimestamp(
            int(str(message["internalDate"])) / 1000, UTC
        )
        assert item.internal_date != HEADER_TIME
        assert store.cursor.history_id == "180000"

    def test_recorded_backfill_stores_the_profile_history_id(self) -> None:
        http = httpx2.Client(
            transport=transport(
                {
                    "/profile": recorded("profile.json"),
                    "/messages/18c0f0a1b2c3": recorded("message.json"),
                    "/messages": recorded("messages_list.json"),
                }
            )
        )
        store = MemoryGmailSyncStore()
        src = GmailSource(
            HttpGmailClient(http, StaticAuth()),
            store,
            Settings(_env_file=None, gmail_initial_lookback_days=7),
            http=http,
            clock=Clock(),
        )
        try:
            list(src.fetch())
            src.finish_sync()
        finally:
            src.close()

        assert store.cursor.history_id == "180001"

    def test_expired_history_is_not_a_generic_client_error(self) -> None:
        http = httpx2.Client(
            transport=httpx2.MockTransport(
                lambda request: httpx2.Response(404, json={"error": {"code": 404, "message": "x"}})
            )
        )
        client = HttpGmailClient(http, StaticAuth())
        with pytest.raises(HistoryNotFound):
            client.list_history("1", None)

    def test_permission_errors_keep_only_the_reason_code(self) -> None:
        http = httpx2.Client(
            transport=httpx2.MockTransport(
                lambda request: httpx2.Response(
                    403,
                    json={
                        "error": {
                            "errors": [{"reason": "insufficientPermissions", "message": "no"}],
                            "message": "The caller does not have permission",
                        }
                    },
                )
            )
        )
        client = HttpGmailClient(http, StaticAuth())
        with pytest.raises(GmailSyncError, match="^insufficientPermissions$"):
            client.get_profile()


class TestServiceAccount:
    def test_refresh_impersonates_the_collector_with_readonly_only(self) -> None:
        seen: dict[str, str] = {}

        def handler(request: httpx2.Request) -> httpx2.Response:
            seen["body"] = request.content.decode()
            return httpx2.Response(
                200, json={"access_token": "ya29.test", "expires_in": 3600, "token_type": "Bearer"}
            )

        http = httpx2.Client(transport=httpx2.MockTransport(handler))
        authorizer = ServiceAccountAuthorizer(_service_account(), "collector@example.com", http)

        assert authorizer.authorization() == "Bearer ya29.test"
        assert authorizer.scopes == (GMAIL_READONLY_SCOPE,)
        payload = _jwt_payload(seen["body"])
        assert payload["scope"] == GMAIL_READONLY_SCOPE
        assert payload["sub"] == "collector@example.com"
        assert "gmail.send" not in payload["scope"]
        assert "gmail.modify" not in payload["scope"]


class TestSyncJob:
    def test_a_paused_sync_keeps_stored_mail_and_resumes(
        self, db_engine: Engine, factory: sessionmaker[Session], db_session: Session, tmp_path: Path
    ) -> None:
        box = FakeMailbox()
        box.history_pages = [
            HistoryPage("110", ("m1",), "tok"),
            HistoryPage("120", ("m2",), None),
        ]
        box.messages = {
            "m1": fetched("m1", thread_id="thread-a"),
            "m2": fetched("m2", thread_id="thread-b"),
        }
        store = MemoryGmailSyncStore(GmailCursor(history_id="100", last_success_at=NOW))
        settings = Settings(
            _env_file=None,
            gmail_sync_max_pages=1,
            gmail_sync_max_seconds=600,
            company_domains=["example.com"],
            digest_sender="digest-agent@example.com",
        )
        services = WorkerServices(
            settings=settings,
            engine=db_engine,
            factory=factory,
            source=GmailSource(box, store, settings, clock=Clock()),
            client=FakeLLM(),
            sender=FileOutbox(tmp_path),
            config=PipelineConfig.from_settings(settings),
            clock=Clock(),
        )
        try:
            paused = run_job(db_engine, factory, "sync", sync_job(services))
            assert paused is not None
            assert paused.status is JobStatus.FAILED
            assert paused.error_code == GMAIL_BACKFILL_PAUSED
            assert paused.details["retryable"] is True
            assert paused.details["gmail"]["paused"] is True
            assert paused.processed_count == 1
            done = run_job(db_engine, factory, "sync", sync_job(services))
        finally:
            services.close()

        assert done is not None and done.status is JobStatus.SUCCEEDED
        assert done.details["gmail"]["history_id"] == "120"
        assert db_session.scalar(select(func.count()).select_from(Message)) == 2
        stored = set(db_session.scalars(select(Message.gmail_thread_id)))
        assert stored == {"thread-a", "thread-b"}

    def test_an_api_error_does_not_advance_the_cursor(
        self, db_engine: Engine, factory: sessionmaker[Session], tmp_path: Path
    ) -> None:
        class Broken(FakeMailbox):
            def list_history(self, start_history_id: str, page_token: str | None) -> HistoryPage:
                raise GmailSyncError("unauthorized")

        store = MemoryGmailSyncStore(GmailCursor(history_id="100", last_success_at=NOW))
        settings = Settings(
            _env_file=None,
            company_domains=["example.com"],
            digest_sender="digest-agent@example.com",
        )
        services = WorkerServices(
            settings=settings,
            engine=db_engine,
            factory=factory,
            source=GmailSource(Broken(), store, settings),
            client=FakeLLM(),
            sender=FileOutbox(tmp_path),
            config=PipelineConfig.from_settings(settings),
        )
        try:
            run = run_job(db_engine, factory, "sync", sync_job(services))
        finally:
            services.close()

        assert run is not None
        assert (run.error_code, run.error_detail) == (SYNC_FAILED, "unauthorized")
        assert store.cursor.history_id == "100"
        assert store.cursor.phase == "idle"


class TestCommands:
    def test_status_prints_the_saved_cursor(
        self, factory: sessionmaker[Session], capsys: pytest.CaptureFixture[str]
    ) -> None:
        cursor = DatabaseGmailSyncStore(factory).load()
        cursor.history_id = "42"
        cursor.phase = "backfill"
        cursor.manual = True
        cursor.pages_done = 3
        cursor.messages_seen = 10
        cursor.pause_reason = "page_limit"
        cursor.last_success_at = datetime(2026, 11, 5, 2, 0, tzinfo=UTC)
        cursor.latest_seen_at = datetime(2026, 11, 5, 1, 0, tzinfo=UTC)
        cursor.backfill_after = datetime(2026, 11, 1, tzinfo=UTC)
        DatabaseGmailSyncStore(factory).save(cursor)
        out = io.StringIO()

        code = main(
            ["gmail", "status"], settings=Settings(_env_file=None), session_factory=factory, out=out
        )

        assert code == EXIT_OK
        text = out.getvalue()
        assert "phase backfill" in text
        assert "history_id 42" in text
        assert "last_success_at 2026-11-05T02:00:00Z" in text
        assert "latest_seen_at 2026-11-05T01:00:00Z" in text
        assert "pages_done 3" in text
        assert "messages_seen 10" in text
        assert "paused yes" in text
        assert "pause_reason page_limit" in text
        assert "manual yes" in text
        assert capsys.readouterr().err == ""

    def test_backfill_requires_gmail_mode(
        self, factory: sessionmaker[Session], capsys: pytest.CaptureFixture[str]
    ) -> None:
        code = main(
            ["gmail", "backfill", "--after", "2026-11-01"],
            settings=Settings(_env_file=None),
            session_factory=factory,
            out=io.StringIO(),
        )

        assert code == EXIT_ERROR
        assert "MAIL_SOURCE=gmail is required" in capsys.readouterr().err

    def test_backfill_rejects_an_inverted_window(
        self, factory: sessionmaker[Session], capsys: pytest.CaptureFixture[str]
    ) -> None:
        code = main(
            ["gmail", "backfill", "--after", "2026-11-08", "--before", "2026-11-01"],
            settings=Settings(_env_file=None, mail_source="gmail"),
            session_factory=factory,
            out=io.StringIO(),
        )

        assert code == EXIT_ERROR
        assert "--before is earlier than --after" in capsys.readouterr().err

    def test_backfill_requires_the_service_account(
        self, factory: sessionmaker[Session], capsys: pytest.CaptureFixture[str]
    ) -> None:
        code = main(
            ["gmail", "backfill", "--after", "2026-11-01"],
            settings=Settings(
                _env_file=None, mail_source="gmail", gmail_collector_user="collector@example.com"
            ),
            session_factory=factory,
            out=io.StringIO(),
        )

        assert code == EXIT_ERROR
        assert "GOOGLE_SERVICE_ACCOUNT_FILE" in capsys.readouterr().err

    def test_collector_must_be_an_email(self) -> None:
        with pytest.raises(ValidationError):
            Settings(_env_file=None, gmail_collector_user="not-an-email")


def _service_account() -> dict[str, str]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    return {
        "type": "service_account",
        "project_id": "email-digest-test",
        "private_key_id": "test-key",
        "private_key": pem,
        "client_email": "sync@email-digest-test.iam.gserviceaccount.com",
        "client_id": "1234567890",
        "token_uri": "https://oauth2.googleapis.com/token",
    }


def _jwt_payload(body: str) -> dict[str, str]:
    assertion = parse_qs(body)["assertion"][0]
    segment = assertion.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4)))
