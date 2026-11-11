from datetime import UTC, datetime
from email import message_from_bytes
from email.policy import default
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.connectors import FileSource, NormalizedMessage, parse_message
from app.core.config import Settings
from app.core.mail import DIGEST_HEADER
from app.delivery import (
    EmailSender,
    FileOutbox,
    OutgoingEmail,
    SendError,
    build_mime,
    create_email_sender,
)
from app.delivery.file_outbox import WRITE_FAILED
from app.pipeline.ingest import ingest_messages

SENT_AT = datetime(2026, 11, 3, 0, 0, tzinfo=UTC)


def email(**fields: object) -> OutgoingEmail:
    values: dict[str, object] = {
        "reference": "digest-12-r1",
        "sender": "digest-agent@example.com",
        "recipient": "alice@example.com",
        "subject": "每日邮件摘要 2026-11-02：2 个会话",
        "html": "<p>两个会话</p>",
        "text": "两个会话\n",
    }
    return OutgoingEmail.model_validate(values | fields)


def outbox(directory: Path) -> FileOutbox:
    return FileOutbox(directory, clock=lambda: SENT_AT)


def parsed(path: Path) -> NormalizedMessage:
    result = parse_message(path.read_bytes(), source_ref=path.as_posix())
    assert isinstance(result, NormalizedMessage)
    return result


class TestOutgoingEmail:
    def test_addresses_are_normalized(self) -> None:
        mail = email(recipient=" Alice@Example.COM ", sender="Digest-Agent@Example.com")

        assert (mail.recipient, mail.sender) == ("alice@example.com", "digest-agent@example.com")

    @pytest.mark.parametrize(
        "recipient",
        [
            "",
            "alice",
            "alice@",
            "a@b.com, c@d.com",
            "Alice <alice@example.com>",
            "alice@example.com\r\nBcc: eve@evil.test",
        ],
    )
    def test_one_plain_address_only(self, recipient: str) -> None:
        with pytest.raises(ValidationError):
            email(recipient=recipient)

    @pytest.mark.parametrize("reference", ["", "digest 12", "../digest", "a" * 101])
    def test_reference_is_file_and_header_safe(self, reference: str) -> None:
        with pytest.raises(ValidationError):
            email(reference=reference)

    def test_subject_is_one_line(self) -> None:
        assert email(subject="Daily\r\nBcc: eve@evil.test ").subject == "Daily Bcc: eve@evil.test"

    def test_message_id_is_stable_per_delivery(self) -> None:
        first = email().message_id

        assert first == email(html="<p>retry</p>").message_id
        assert first.startswith("<digest-12-r1.") and first.endswith("@example.com>")
        assert first != email(recipient="bob@example.com").message_id
        assert first != email(reference="digest-12-r2").message_id


class TestBuildMime:
    def test_text_and_html_alternatives(self) -> None:
        raw = build_mime(email(), sent_at=SENT_AT).as_bytes()
        message = message_from_bytes(raw, policy=default)

        assert message.get_content_type() == "multipart/alternative"
        assert [p.get_content_type() for p in message.iter_parts()] == ["text/plain", "text/html"]
        assert message["Subject"] == "每日邮件摘要 2026-11-02：2 个会话"
        assert message["From"] == "Email Summary Agent <digest-agent@example.com>"
        assert message["To"] == "alice@example.com"
        assert message["Message-ID"] == email().message_id
        assert message[DIGEST_HEADER] == "digest-12-r1"
        assert message["Auto-Submitted"] == "auto-generated"
        assert message["Date"] == "Tue, 03 Nov 2026 00:00:00 +0000"
        assert b"\r\n" in raw

    def test_parses_back_unchanged(self, tmp_path: Path) -> None:
        path = tmp_path / "a.eml"
        path.write_bytes(build_mime(email(), sent_at=SENT_AT).as_bytes())

        message = parsed(path)

        assert message.subject == "每日邮件摘要 2026-11-02：2 个会话"
        assert message.from_address == "digest-agent@example.com"
        assert message.to_addresses == ("alice@example.com",)
        assert message.body_text is not None and "两个会话" in message.body_text
        assert message.body_html is not None and "<p>两个会话</p>" in message.body_html


class TestFileOutbox:
    def test_writes_eml_and_html(self, tmp_path: Path) -> None:
        result = outbox(tmp_path / "out").send(email())

        eml = tmp_path / "out" / "digest-12-r1--alice@example.com.eml"
        assert result.provider_message_id == eml.resolve().as_posix()
        assert eml.with_suffix(".html").read_text(encoding="utf-8") == "<p>两个会话</p>"
        assert parsed(eml).rfc_message_id == email().message_id

    def test_retry_overwrites_the_same_files(self, tmp_path: Path) -> None:
        sender = outbox(tmp_path)
        first = sender.send(email(html="<p>first</p>"))

        second = sender.send(email(html="<p>second</p>"))

        assert second == first
        assert sorted(p.name for p in tmp_path.iterdir()) == [
            "digest-12-r1--alice@example.com.eml",
            "digest-12-r1--alice@example.com.html",
        ]
        assert (tmp_path / "digest-12-r1--alice@example.com.html").read_text() == "<p>second</p>"

    def test_one_file_pair_per_recipient_and_revision(self, tmp_path: Path) -> None:
        sender = outbox(tmp_path)
        sender.send(email())
        sender.send(email(recipient="bob+digest@example.com"))
        sender.send(email(reference="digest-12-r2"))

        assert sorted(p.name for p in tmp_path.glob("*.eml")) == [
            "digest-12-r1--alice@example.com.eml",
            "digest-12-r1--bob+digest@example.com.eml",
            "digest-12-r2--alice@example.com.eml",
        ]

    def test_write_failure(self, tmp_path: Path) -> None:
        blocked = tmp_path / "not-a-dir"
        blocked.write_text("", encoding="utf-8")

        with pytest.raises(SendError) as caught:
            outbox(blocked).send(email())

        assert caught.value.code == WRITE_FAILED
        assert caught.value.retryable

    def test_no_partial_files_after_a_failure(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def fail(*_: object) -> None:
            raise PermissionError("locked")

        monkeypatch.setattr("app.delivery.file_outbox.os.replace", fail)

        with pytest.raises(SendError):
            outbox(tmp_path).send(email())

        assert list(tmp_path.iterdir()) == []


class TestLoopProtection:
    def test_outbox_files_import_as_mail(self, tmp_path: Path) -> None:
        outbox(tmp_path).send(email())

        (message,) = FileSource([tmp_path]).fetch()

        assert isinstance(message, NormalizedMessage)
        assert message.headers[DIGEST_HEADER.lower()] == ("digest-12-r1",)

    @pytest.mark.parametrize(
        "digest_sender", ["digest-agent@example.com", "someone-else@example.com"]
    )
    def test_reimported_digests_are_dropped(
        self, tmp_path: Path, db_session: Session, digest_sender: str
    ) -> None:
        """The header alone is enough, even after `DIGEST_SENDER` changed."""
        sender = outbox(tmp_path)
        sender.send(email())
        sender.send(email(recipient="bob@example.com"))

        report = ingest_messages(
            db_session, FileSource([tmp_path]).fetch(), digest_sender=digest_sender
        )

        assert (report.loops_dropped, report.stored) == (2, 0)


class TestFactory:
    def test_file_sender_uses_the_outbox_dir(self, tmp_path: Path) -> None:
        sender = create_email_sender(Settings(_env_file=None, outbox_dir=tmp_path))

        assert isinstance(sender, FileOutbox)
        assert isinstance(sender, EmailSender)
        assert sender.directory == tmp_path

    def test_gmail_is_not_available_yet(self) -> None:
        with pytest.raises(ValueError, match="EMAIL_SENDER=gmail"):
            create_email_sender(Settings(_env_file=None, email_sender="gmail"))
