"""A forward uses the stored original. It does not fall back to a summary."""

import pytest
from sqlalchemy.orm import Session

from app.connectors import parse_message
from app.connectors.base import MailAttachment
from app.forwarding.original import (
    ForwardError,
    ForwardFile,
    ForwardOriginal,
    ForwardRefusal,
    prepare_forward,
)
from app.models import Exclusion, Message
from app.models.enums import ExclusionKind, ResultSource
from app.pipeline.ingest import ingest_messages
from tests.test_ingest import DIGEST_SENDER, via

LIMIT = 1024


def stored(session: Session, item, *, max_bytes: int = LIMIT) -> Message:
    report = ingest_messages(session, [item], digest_sender=DIGEST_SENDER, max_bytes=max_bytes)
    return session.get_one(Message, report.message_ids[0])


def test_a_parsed_message_forwards_its_body_and_attachment(db_session: Session) -> None:
    data = (
        b"Date: Thu, 05 Nov 2026 10:20:00 +0000\r\n"
        b"From: buyer@customer.example\r\n"
        b"To: sales@example.com\r\n"
        b"Subject: Quote\r\n"
        b"Message-ID: <quote@customer.example>\r\n"
        b"Content-Type: multipart/mixed; boundary=m\r\n"
        b"\r\n"
        b"--m\r\nContent-Type: text/plain; charset=utf-8\r\n\r\nPlease send a quote.\r\n"
        b"--m\r\nContent-Type: application/pdf\r\n"
        b"Content-Disposition: attachment; filename=quote.pdf\r\n"
        b"Content-Transfer-Encoding: base64\r\n\r\nJVBERg==\r\n"
        b"--m--\r\n"
    )
    parsed = parse_message(data, source_ref="quote.eml")
    row = stored(db_session, parsed, max_bytes=len(data))

    found = prepare_forward(row, max_bytes=len(data))

    assert row.body_text == "Please send a quote."
    assert row.attachment_names == ["quote.pdf"]
    assert found == ForwardOriginal(
        raw=data,
        attachments=(ForwardFile("quote.pdf", "application/pdf", b"%PDF"),),
    )
    assert not hasattr(found, "summary")


def test_bytes_are_kept_apart_from_the_text_used_for_classification(db_session: Session) -> None:
    row = stored(
        db_session,
        via(
            "sales.example.com",
            raw_source=b"raw-bytes",
            attachment_names=["q.pdf"],
            attachments=(
                MailAttachment(filename="q.pdf", content_type="application/pdf", content=b"%PDF"),
            ),
        ),
    )

    assert row.body_text == "Please send a quote."
    assert row.raw_source == b"raw-bytes"
    assert prepare_forward(row, max_bytes=LIMIT).attachments[0].content == b"%PDF"


def test_a_message_without_an_original_is_refused(db_session: Session) -> None:
    row = stored(db_session, via("sales.example.com"))

    with pytest.raises(ForwardError) as caught:
        prepare_forward(row, max_bytes=LIMIT)

    assert caught.value.code is ForwardRefusal.ORIGINAL_MISSING
    assert row.body_text == "Please send a quote."


def test_a_named_attachment_without_bytes_is_refused(db_session: Session) -> None:
    row = stored(
        db_session,
        via(
            "sales.example.com",
            raw_source=b"raw-bytes",
            attachment_names=["q.pdf"],
            attachments=(
                MailAttachment(filename="q.pdf", content_type="application/pdf", content=None),
            ),
        ),
    )

    with pytest.raises(ForwardError) as caught:
        prepare_forward(row, max_bytes=LIMIT)

    assert caught.value.code is ForwardRefusal.ATTACHMENT_UNAVAILABLE


def test_an_oversized_original_is_not_stored_and_cannot_be_forwarded(db_session: Session) -> None:
    row = stored(
        db_session,
        via(
            "sales.example.com",
            raw_source=b"12345",
            attachment_names=["q.pdf"],
            attachments=(MailAttachment(filename="q.pdf", content=b"xx"),),
        ),
        max_bytes=4,
    )

    assert row.body_text == "Please send a quote."
    assert row.attachment_names == ["q.pdf"]
    assert row.raw_source is None
    assert row.original_attachments == []
    assert row.original_block == "too_large"
    with pytest.raises(ForwardError) as caught:
        prepare_forward(row, max_bytes=4)
    assert caught.value.code is ForwardRefusal.TOO_LARGE


def test_a_stored_original_over_a_lowered_limit_is_too_large(db_session: Session) -> None:
    row = stored(db_session, via("sales.example.com", raw_source=b"12345"))

    with pytest.raises(ForwardError) as caught:
        prepare_forward(row, max_bytes=4)

    assert caught.value.code is ForwardRefusal.TOO_LARGE


@pytest.mark.parametrize("kind", [ExclusionKind.MARKETING, ExclusionKind.SYSTEM_NOTIFICATION])
def test_ads_and_system_notifications_are_not_forwardable(
    db_session: Session, kind: ExclusionKind
) -> None:
    row = stored(db_session, via("sales.example.com", raw_source=b"raw-bytes"))
    row.exclusion = Exclusion(kind=kind, rule="rule", source=ResultSource.LIVE)
    db_session.flush()

    with pytest.raises(ForwardError) as caught:
        prepare_forward(row, max_bytes=LIMIT)
    assert caught.value.code is ForwardRefusal.NOT_FORWARDABLE

    db_session.delete(row.exclusion)
    db_session.flush()
    db_session.expire(row, ["exclusion"])
    assert prepare_forward(row, max_bytes=LIMIT).raw == b"raw-bytes"
