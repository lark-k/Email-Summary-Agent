"""Gmail send uses only gmail.send, and a bounce updates the matching delivery."""

import base64
import json
from datetime import UTC, datetime
from email import policy
from email.parser import BytesParser
from pathlib import Path

import httpx2
import pytest
from sqlalchemy.orm import Session

from app.connectors import FileSource
from app.connectors.gmail_api import GMAIL_SEND_SCOPE, ServiceAccountAuthorizer
from app.delivery import OutgoingEmail, SendError
from app.delivery.gmail_sender import GmailSender
from app.models import Delivery, Digest, RecipientRule
from app.models.enums import DeliveryStatus, DigestLanguage, DigestPeriod
from app.pipeline.filters import FilterRules, apply_filters
from app.pipeline.ingest import ingest_messages, is_digest_loop
from tests.test_gmail_source import _jwt_payload, _service_account
from tests.test_threads import msg

NOW = datetime(2026, 11, 6, 1, 0, tzinfo=UTC)
SENDER = "digest-agent@example.com"


class TestGmailSender:
    def test_send_posts_html_and_text_with_the_send_scope_only(self) -> None:
        seen: dict[str, object] = {}

        def handler(request: httpx2.Request) -> httpx2.Response:
            if request.url.host == "oauth2.googleapis.com":
                seen["token"] = request.content.decode()
                return httpx2.Response(
                    200,
                    json={"access_token": "ya29.send", "expires_in": 3600, "token_type": "Bearer"},
                )
            seen["send"] = request
            return httpx2.Response(200, json={"id": "18c0sent", "threadId": "18c0thread"})

        http = httpx2.Client(transport=httpx2.MockTransport(handler))
        authorizer = ServiceAccountAuthorizer(
            _service_account(), "digest-agent@example.com", http, scope=GMAIL_SEND_SCOPE
        )
        sender = GmailSender(http, authorizer, clock=lambda: NOW)
        try:
            result = sender.send(_outgoing())
        finally:
            sender.close()

        assert result.provider_message_id == "18c0sent"
        claims = _jwt_payload(str(seen["token"]))
        assert claims["scope"] == GMAIL_SEND_SCOPE
        assert "gmail.readonly" not in claims["scope"]
        assert claims["sub"] == "digest-agent@example.com"
        request = seen["send"]
        assert isinstance(request, httpx2.Request)
        assert request.url.path.endswith("/messages/send")
        assert request.headers["authorization"] == "Bearer ya29.send"
        raw = base64.urlsafe_b64decode(json.loads(request.content)["raw"] + "==")
        parsed = BytesParser(policy=policy.default).parsebytes(raw)
        assert parsed.get_body(preferencelist=("plain",)) is not None
        assert parsed.get_body(preferencelist=("html",)) is not None

    def test_api_errors_keep_the_reason_and_whether_a_retry_can_help(self) -> None:
        denied = _sender(
            lambda request: httpx2.Response(
                403, json={"error": {"errors": [{"reason": "forbidden"}]}}
            )
        )
        limited = _sender(
            lambda request: httpx2.Response(
                429, json={"error": {"errors": [{"reason": "rateLimitExceeded"}]}}
            )
        )
        try:
            with pytest.raises(SendError) as denied_error:
                denied.send(_outgoing())
            with pytest.raises(SendError) as limited_error:
                limited.send(_outgoing())
        finally:
            denied.close()
            limited.close()

        assert denied_error.value.code == "forbidden"
        assert denied_error.value.retryable is False
        assert limited_error.value.code == "rateLimitExceeded"
        assert limited_error.value.retryable is True


class TestBounces:
    def test_a_quoted_message_id_bounces_only_that_recipient(
        self, db_session: Session, tmp_path: Path
    ) -> None:
        digest, alice, bob = _sent_digest(db_session, "alice@example.com", "bob@example.com")
        mail = _outgoing(reference=f"digest-{digest.id}-r1", recipient="alice@example.com")
        path = tmp_path / "bounce.eml"
        path.write_bytes(_bounce(digest.id, mail.message_id))

        report = ingest_messages(db_session, FileSource([path]).fetch(), digest_sender=SENDER)
        apply_filters(db_session, report.message_ids, rules=FilterRules(), company_domains=())

        assert alice.status is DeliveryStatus.BOUNCED
        assert alice.error_code == "bounced"
        assert alice.error_detail is None
        assert bob.status is DeliveryStatus.SENT

    def test_one_delivery_matches_the_reference_alone(self, db_session: Session) -> None:
        (
            digest,
            only,
        ) = _sent_digest(db_session, "only@example.com")
        message = msg(
            "<bounce-only@x>",
            NOW,
            from_address="mailer-daemon@googlemail.com",
            subject="Delivery Status Notification",
            body_text=f"Original reference digest-{digest.id}-r1",
        )
        stored = ingest_messages(db_session, [message], digest_sender=SENDER)
        apply_filters(db_session, stored.message_ids, rules=FilterRules(), company_domains=())

        assert only.status is DeliveryStatus.BOUNCED

    def test_a_shared_reference_without_a_recipient_changes_nobody(
        self, db_session: Session
    ) -> None:
        digest, alice, bob = _sent_digest(db_session, "alice@example.com", "bob@example.com")
        message = msg(
            "<bounce-both@x>",
            NOW,
            from_address="mailer-daemon@googlemail.com",
            body_text=f"digest-{digest.id}-r1",
        )
        stored = ingest_messages(db_session, [message], digest_sender=SENDER)
        apply_filters(db_session, stored.message_ids, rules=FilterRules(), company_domains=())

        assert alice.status is DeliveryStatus.SENT
        assert bob.status is DeliveryStatus.SENT

    def test_a_bounce_that_quotes_our_header_is_not_dropped_as_a_loop(self) -> None:
        notice = msg(
            "<bounce@x>",
            NOW,
            from_address="mailer-daemon@googlemail.com",
            headers={"X-Email-Digest-Agent": ("digest-4-r1",)},
        )

        assert is_digest_loop(notice, SENDER) is False
        own = msg("<own@x>", NOW, from_address=SENDER)
        assert is_digest_loop(own, SENDER) is True


def _outgoing(**overrides: object) -> OutgoingEmail:
    values: dict[str, object] = {
        "reference": "digest-4-r1",
        "sender": SENDER,
        "recipient": "ada@example.com",
        "subject": "Daily digest",
        "html": "<p>Hello</p>",
        "text": "Hello",
    }
    values.update(overrides)
    return OutgoingEmail(**values)


def _sender(handler) -> GmailSender:
    class _Auth:
        scopes = (GMAIL_SEND_SCOPE,)

        def authorization(self) -> str:
            return "Bearer send-token"

    http = httpx2.Client(transport=httpx2.MockTransport(handler))
    return GmailSender(http, _Auth())


def _sent_digest(session: Session, *recipients: str) -> tuple[Digest, Delivery, ...]:
    rule = RecipientRule(name="Daily", period=DigestPeriod.DAILY, recipients=list(recipients))
    digest = Digest(
        recipient_rule=rule,
        period=DigestPeriod.DAILY,
        period_start=datetime(2026, 11, 4, 16, tzinfo=UTC),
        period_end=datetime(2026, 11, 5, 16, tzinfo=UTC),
        language=DigestLanguage.EN,
        revision=1,
    )
    rows = [
        Delivery(
            digest=digest,
            recipient=recipient,
            status=DeliveryStatus.SENT,
            attempts=1,
            provider_message_id=f"gmail-{recipient}",
            sent_at=NOW,
        )
        for recipient in recipients
    ]
    session.add(digest)
    session.flush()
    return digest, *rows


def _bounce(digest_id: int, message_id: str) -> bytes:
    reference = f"digest-{digest_id}-r1"
    return (
        "From: Mail Delivery Subsystem <mailer-daemon@googlemail.com>\r\n"
        "To: digest-agent@example.com\r\n"
        "Subject: Delivery Status Notification (Failure)\r\n"
        "Date: Fri, 06 Nov 2026 09:00:00 +0800\r\n"
        "Message-ID: <bounce@googlemail.com>\r\n"
        "MIME-Version: 1.0\r\n"
        'Content-Type: multipart/report; report-type=delivery-status; boundary="b"\r\n'
        "\r\n"
        "--b\r\n"
        "Content-Type: text/plain; charset=utf-8\r\n"
        "\r\n"
        "The message was not delivered.\r\n"
        "--b\r\n"
        "Content-Type: message/rfc822-headers\r\n"
        "\r\n"
        f"Message-ID: {message_id}\r\n"
        f"X-Email-Digest-Agent: {reference}\r\n"
        "\r\n"
        "--b--\r\n"
    ).encode()
