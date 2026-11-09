from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest
from pydantic import ValidationError

from app.connectors import (
    FetchErrorCode,
    FetchFailure,
    GmailMetadata,
    MailSource,
    NormalizedMessage,
    normalize_message_id,
    parse_message_ids,
)
from app.models.enums import MessageSource

SHANGHAI = timezone(timedelta(hours=8))


def file_message(**overrides: Any) -> NormalizedMessage:
    fields: dict[str, Any] = {
        "source": MessageSource.FILE,
        "source_ref": "customer/demo_1.eml",
        "internal_date": datetime(2026, 11, 5, 23, 59, 30, tzinfo=SHANGHAI),
    }
    return NormalizedMessage(**(fields | overrides))


def gmail_metadata(**overrides: Any) -> GmailMetadata:
    fields: dict[str, Any] = {
        "message_id": "18c2f0a1b2c3d4e5",
        "thread_id": "18c2f0a1b2c3d400",
        "history_id": "987654",
        "label_ids": ["INBOX", "CATEGORY_PROMOTIONS"],
    }
    return GmailMetadata(**(fields | overrides))


class TestMessageIds:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("<a.1@example.com>", "<a.1@example.com>"),
            ("  <a.1@example.com>\r\n", "<a.1@example.com>"),
            ("a.1@example.com", "<a.1@example.com>"),
            ("<a.1@example.com> (sent by mobile)", "<a.1@example.com>"),
            ("<CaseKept@Example.COM>", "<CaseKept@Example.COM>"),
            ("", None),
            ("   ", None),
            ("<>", None),
            (None, None),
        ],
    )
    def test_normalize(self, raw: str | None, expected: str | None) -> None:
        assert normalize_message_id(raw) == expected

    def test_references_keep_order_without_duplicates(self) -> None:
        header = "<a@x.example>\r\n <b@x.example>\t<a@x.example> <c@x.example>"
        assert parse_message_ids(header) == ("<a@x.example>", "<b@x.example>", "<c@x.example>")

    def test_bare_references(self) -> None:
        assert parse_message_ids("a@x.example b@x.example") == ("<a@x.example>", "<b@x.example>")


class TestNormalizedMessage:
    def test_minimal_file_message(self) -> None:
        msg = file_message()
        assert msg.rfc_message_id is None
        assert msg.reference_ids == ()
        assert msg.headers == {}
        assert msg.gmail is None

    def test_internal_date_is_stored_in_utc(self) -> None:
        msg = file_message()
        assert msg.internal_date == datetime(2026, 11, 5, 15, 59, 30, tzinfo=UTC)
        assert msg.internal_date.utcoffset() == timedelta(0)

    def test_sent_at_is_optional_and_converted_to_utc(self) -> None:
        assert file_message().sent_at is None
        sent = datetime(2026, 11, 2, 3, 40, 10, tzinfo=timezone(timedelta(hours=-5)))
        assert file_message(sent_at=sent).sent_at == datetime(2026, 11, 2, 8, 40, 10, tzinfo=UTC)

    @pytest.mark.parametrize("field", ["internal_date", "sent_at"])
    def test_naive_datetimes_are_rejected(self, field: str) -> None:
        with pytest.raises(ValidationError, match="timezone"):
            file_message(**{field: datetime(2026, 11, 5, 12, 0)})

    def test_internal_date_is_required(self) -> None:
        with pytest.raises(ValidationError, match="internal_date"):
            NormalizedMessage(source=MessageSource.FILE, source_ref="x.eml")

    def test_source_ref_is_required(self) -> None:
        with pytest.raises(ValidationError, match="source_ref"):
            file_message(source_ref="")

    def test_message_id_fields_are_normalized(self) -> None:
        msg = file_message(
            rfc_message_id=" demo1@stark.example ",
            in_reply_to="<a@x.example> <b@x.example>",
            reference_ids="<a@x.example>\r\n <b@x.example>",
        )
        assert msg.rfc_message_id == "<demo1@stark.example>"
        assert msg.in_reply_to == "<a@x.example>"
        assert msg.reference_ids == ("<a@x.example>", "<b@x.example>")

    def test_reference_ids_accept_a_sequence(self) -> None:
        msg = file_message(reference_ids=["<a@x.example>", "b@x.example"])
        assert msg.reference_ids == ("<a@x.example>", "<b@x.example>")

    def test_empty_message_id_becomes_none(self) -> None:
        assert file_message(rfc_message_id="  ").rfc_message_id is None

    def test_addresses_are_lowercased_and_deduplicated(self) -> None:
        msg = file_message(
            from_address=" Lucas.Moreau@Stark.Example ",
            to_addresses=["Alice.Zhang@example.com", "alice.zhang@example.com", " "],
            cc_addresses=["SALES@example.com"],
        )
        assert msg.from_address == "lucas.moreau@stark.example"
        assert msg.to_addresses == ("alice.zhang@example.com",)
        assert msg.cc_addresses == ("sales@example.com",)

    def test_blank_from_address_becomes_none(self) -> None:
        assert file_message(from_address="  ").from_address is None

    def test_header_names_are_lowercased_and_merged(self) -> None:
        msg = file_message(
            headers={
                "List-Id": "<sales.example.com>",
                "Received": ["from a", "from b"],
                "received": ["from c"],
            }
        )
        assert msg.headers == {
            "list-id": ("<sales.example.com>",),
            "received": ("from a", "from b", "from c"),
        }

    def test_is_immutable(self) -> None:
        msg = file_message()
        with pytest.raises(ValidationError, match="frozen"):
            msg.subject = "changed"  # type: ignore[misc]

    def test_unknown_fields_are_rejected(self) -> None:
        with pytest.raises(ValidationError, match="thread_id"):
            file_message(thread_id="18c2f0a1b2c3d400")


class TestGmailMetadata:
    def test_kept_as_explicit_metadata(self) -> None:
        msg = file_message(
            source=MessageSource.GMAIL, source_ref="18c2f0a1b2c3d4e5", gmail=gmail_metadata()
        )
        assert msg.gmail == GmailMetadata(
            message_id="18c2f0a1b2c3d4e5",
            thread_id="18c2f0a1b2c3d400",
            history_id="987654",
            label_ids=("INBOX", "CATEGORY_PROMOTIONS"),
        )

    def test_required_for_gmail_messages(self) -> None:
        with pytest.raises(ValidationError, match="need Gmail metadata"):
            file_message(source=MessageSource.GMAIL)

    def test_rejected_for_file_messages(self) -> None:
        with pytest.raises(ValidationError, match="only gmail messages"):
            file_message(gmail=gmail_metadata())

    @pytest.mark.parametrize("field", ["message_id", "thread_id"])
    def test_ids_are_required(self, field: str) -> None:
        with pytest.raises(ValidationError, match=field):
            gmail_metadata(**{field: ""})

    def test_history_id_and_labels_are_optional(self) -> None:
        metadata = GmailMetadata(message_id="m", thread_id="t")
        assert metadata.history_id is None
        assert metadata.label_ids == ()

    def test_ids_fit_the_message_columns(self) -> None:
        with pytest.raises(ValidationError, match="message_id"):
            gmail_metadata(message_id="x" * 65)
        with pytest.raises(ValidationError, match="history_id"):
            gmail_metadata(history_id="9" * 33)


class StubSource(MailSource):
    kind = MessageSource.FILE

    def __init__(self, items: list[NormalizedMessage | FetchFailure]) -> None:
        self.items = items

    def fetch(self) -> Iterator[NormalizedMessage | FetchFailure]:
        yield from self.items


class TestMailSource:
    def test_is_abstract(self) -> None:
        with pytest.raises(TypeError):
            MailSource()  # type: ignore[abstract]

    def test_failures_do_not_stop_the_batch(self) -> None:
        failure = FetchFailure(
            source_ref="broken.eml", code=FetchErrorCode.PARSE_FAILED, detail="bad header"
        )
        items = [file_message(), failure, file_message(source_ref="customer/inquiry_1.eml")]

        fetched = list(StubSource(items).fetch())

        assert fetched == items
        assert [type(i).__name__ for i in fetched] == [
            "NormalizedMessage",
            "FetchFailure",
            "NormalizedMessage",
        ]

    def test_failure_codes(self) -> None:
        assert {c.value for c in FetchErrorCode} == {
            "read_failed",
            "parse_failed",
            "unsupported_file",
        }
        with pytest.raises(ValidationError, match="code"):
            FetchFailure(source_ref="x.eml", code="exploded")  # type: ignore[arg-type]
