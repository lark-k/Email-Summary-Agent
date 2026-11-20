"""Mailbox preflight: permissions, the digest header, and a duplicate-free backfill."""

import io
from datetime import UTC, datetime

import httpx2
import pytest
from sqlalchemy.orm import Session

from app.cli import EXIT_ERROR, main
from app.connectors.gmail_api import GmailFetched, HistoryNotFound, HistoryPage, MessagePage
from app.connectors.gmail_check import (
    CHECKLIST,
    HttpMailboxProbe,
    ProbeDenied,
    expired_history_backfill,
    permission_checks,
    probe_raw,
)
from app.core.config import Settings


class FakeMailbox:
    def __init__(self, *, allow_read: bool, allow_send: bool) -> None:
        self.allow_read = allow_read
        self.allow_send = allow_send
        self.sent: list[bytes] = []

    def list_messages(self) -> None:
        if not self.allow_read:
            raise ProbeDenied()

    def read_message(self) -> None:
        if not self.allow_read:
            raise ProbeDenied()

    def send(self, raw: bytes) -> str:
        if not self.allow_send:
            raise ProbeDenied()
        self.sent.append(raw)
        return "sent-1"


class FakeHistory:
    def __init__(self, messages: dict[str, GmailFetched]) -> None:
        self.messages = messages

    def list_history(self, start_history_id: str, page_token: str | None) -> HistoryPage:
        raise HistoryNotFound()

    def list_messages(self, query: str, page_token: str | None) -> MessagePage:
        return MessagePage(tuple(self.messages), None)

    def get_message(self, message_id: str) -> GmailFetched | None:
        return self.messages[message_id]


def test_collector_reads_and_sender_sends_with_the_header_visible() -> None:
    raw = probe_raw()
    checks = permission_checks(
        FakeMailbox(allow_read=True, allow_send=False),
        FakeMailbox(allow_read=False, allow_send=True),
        raw,
    )

    assert [(item.name, item.ok) for item in checks] == [
        ("collector_list", True),
        ("collector_read", True),
        ("collector_cannot_send", True),
        ("sender_send", True),
        ("sender_cannot_read", True),
        ("digest_header", True),
    ]


def test_a_collector_that_can_send_fails_the_check() -> None:
    checks = permission_checks(
        FakeMailbox(allow_read=True, allow_send=True),
        FakeMailbox(allow_read=False, allow_send=True),
        probe_raw(),
    )

    assert next(item for item in checks if item.name == "collector_cannot_send").ok is False


def test_expired_history_backfill_stores_each_message_once(db_session: Session) -> None:
    when = datetime(2026, 11, 5, 2, tzinfo=UTC)
    fetched = {
        "m-1": GmailFetched("m-1", "t-1", "9", (), when, _raw("<m-1@contoso.example>", "One")),
        "m-2": GmailFetched("m-2", "t-2", "9", (), when, _raw("<m-2@contoso.example>", "Two")),
    }

    check = expired_history_backfill(
        FakeHistory(fetched), db_session, digest_sender="digest-agent@example.com"
    )

    assert check.ok is True
    assert check.detail == "backfilled 2, duplicates 0"


def test_http_probe_treats_403_as_denied_and_404_as_readable() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.method == "POST":
            return httpx2.Response(403, json={"error": {"code": 403}})
        if request.url.path.endswith("probe-missing"):
            return httpx2.Response(404, json={"error": {"code": 404}})
        return httpx2.Response(200, json={"messages": []})

    probe = HttpMailboxProbe(
        httpx2.Client(transport=httpx2.MockTransport(handler)), lambda: "Bearer t"
    )

    probe.list_messages()
    probe.read_message()
    with pytest.raises(ProbeDenied):
        probe.send(b"raw")


def test_check_command_prints_the_checklist_until_gmail_is_configured(
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = io.StringIO()

    code = main(["gmail", "check"], settings=Settings(_env_file=None), out=out)

    assert code == EXIT_ERROR
    assert "collector mailbox" in out.getvalue()
    assert "gmail.readonly" in CHECKLIST
    assert "MAIL_SOURCE=gmail and EMAIL_SENDER=gmail are required" in capsys.readouterr().err


def _raw(message_id: str, subject: str) -> bytes:
    return (
        f"From: buyer@contoso.example\r\nTo: sales@example.com\r\nSubject: {subject}\r\n"
        f"Date: Thu, 05 Nov 2026 10:00:00 +0800\r\nMessage-ID: {message_id}\r\n\r\nHello\r\n"
    ).encode()
