from datetime import UTC, datetime, timedelta
from itertools import count
from typing import Any

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (
    Classification,
    Exclusion,
    MailGroup,
    Message,
    MessageGroup,
    Thread,
    in_unknown_group,
)
from app.models.enums import (
    ExclusionKind,
    GroupMatch,
    MessageSource,
    ResultSource,
    ThreadStatus,
)

T0 = datetime(2026, 11, 2, 1, 0, tzinfo=UTC)
_ids = count(1)


def make_message(**overrides: Any) -> Message:
    n = next(_ids)
    values: dict[str, Any] = {
        "dedup_key": f"<msg-{n}@example.com>",
        "rfc_message_id": f"<msg-{n}@example.com>",
        "source": MessageSource.FILE,
        "subject": f"Subject {n}",
        "from_address": "customer@client.example",
        "internal_date": T0,
    }
    values.update(overrides)
    return Message(**values)


def make_group(**overrides: Any) -> MailGroup:
    n = next(_ids)
    values: dict[str, Any] = {"address": f"group-{n}@example.com", "name": f"Group {n}"}
    values.update(overrides)
    return MailGroup(**values)


def add_and_flush(session: Session, *objects: object) -> None:
    session.add_all(objects)
    session.flush()


def expect_integrity_error(session: Session, *objects: object) -> None:
    with pytest.raises(IntegrityError):
        add_and_flush(session, *objects)
    session.rollback()


def valid_row(session: Session, table: str) -> dict[str, Any]:
    """Column values for a valid raw insert into `table`, creating parent rows as needed."""
    if table == "thread":
        return {"status": "new"}
    message = make_message()
    if table == "message":
        return {
            "dedup_key": message.dedup_key,
            "source": "file",
            "internal_date": T0,
            "sender_kind": "customer",
        }
    add_and_flush(session, message)
    if table == "message_group":
        group = make_group()
        add_and_flush(session, group)
        return {"message_id": message.id, "mail_group_id": group.id, "matched_by": "list_id"}
    if table == "exclusion":
        return {"message_id": message.id, "kind": "marketing", "rule": "r", "source": "live"}
    raise ValueError(table)


def insert_row(session: Session, table: str, row: dict[str, Any]) -> None:
    columns = ", ".join(row)
    params = ", ".join(f":{name}" for name in row)
    session.execute(text(f"INSERT INTO {table} ({columns}) VALUES ({params})"), row)


class TestDefaults:
    def test_message_defaults(self, db_session: Session) -> None:
        message = make_message()
        add_and_flush(db_session, message)
        db_session.refresh(message)

        assert message.reference_ids == []
        assert message.to_addresses == []
        assert message.cc_addresses == []
        assert message.attachment_names == []
        assert message.raw_source is None
        assert message.original_block is None
        assert message.original_attachments == []
        assert message.gmail_label_ids == []
        assert message.headers == {}
        assert message.sender_kind is None
        assert message.created_at is not None
        assert message.updated_at is not None

    def test_server_defaults_apply_to_raw_inserts(self, db_session: Session) -> None:
        thread_id = db_session.execute(
            text("INSERT INTO thread DEFAULT VALUES RETURNING id")
        ).scalar_one()
        row = db_session.execute(
            text(
                "INSERT INTO classification (thread_id) VALUES (:thread_id) "
                "RETURNING source, needs_review, locked_fields, signals, examples_used"
            ),
            {"thread_id": thread_id},
        ).one()

        status = db_session.execute(
            text("SELECT status FROM thread WHERE id = :id"), {"id": thread_id}
        ).scalar_one()
        assert status == "new"
        assert row.source == "live"
        assert row.needs_review is False
        assert row.locked_fields == []
        assert row.signals == []
        assert row.examples_used == []

    def test_thread_and_results_defaults(self, db_session: Session) -> None:
        message = make_message()
        thread = Thread(subject="Need a quote", messages=[message])
        classification = Classification(thread=thread)
        exclusion = Exclusion(message=message, kind=ExclusionKind.MARKETING, rule="blocklist")
        add_and_flush(db_session, thread, classification, exclusion)

        assert thread.status is ThreadStatus.NEW
        assert classification.source is ResultSource.LIVE
        assert classification.needs_review is False
        assert classification.locked_fields == []
        assert classification.examples_used == []
        assert classification.effective_config_id is None
        assert exclusion.source is ResultSource.LIVE

    def test_timestamps_are_timezone_aware(self, db_session: Session) -> None:
        message = make_message(internal_date=datetime(2026, 11, 2, 9, 0, tzinfo=UTC))
        add_and_flush(db_session, message)
        db_session.refresh(message)

        assert message.internal_date == datetime(2026, 11, 2, 9, 0, tzinfo=UTC)
        assert message.created_at.tzinfo is not None


class TestUniqueKeys:
    def test_dedup_key_is_unique(self, db_session: Session) -> None:
        add_and_flush(db_session, make_message(dedup_key="<same@example.com>"))

        expect_integrity_error(db_session, make_message(dedup_key="<same@example.com>"))

    def test_gmail_message_id_is_unique(self, db_session: Session) -> None:
        add_and_flush(db_session, make_message(gmail_message_id="18c0"))

        expect_integrity_error(db_session, make_message(gmail_message_id="18c0"))

    def test_messages_without_gmail_ids_do_not_conflict(self, db_session: Session) -> None:
        add_and_flush(db_session, make_message(), make_message())

        assert db_session.scalar(select(func.count()).select_from(Message)) == 2

    def test_gmail_thread_id_is_unique(self, db_session: Session) -> None:
        add_and_flush(db_session, Thread(gmail_thread_id="t-1"))

        expect_integrity_error(db_session, Thread(gmail_thread_id="t-1"))

    def test_group_address_is_unique(self, db_session: Session) -> None:
        add_and_flush(db_session, make_group(address="sales@example.com"))

        expect_integrity_error(db_session, make_group(address="sales@example.com"))

    def test_group_list_id_is_unique_but_optional(self, db_session: Session) -> None:
        add_and_flush(
            db_session, make_group(list_id="sales.example.com"), make_group(), make_group()
        )

        expect_integrity_error(db_session, make_group(list_id="sales.example.com"))

    def test_message_links_to_a_group_once(self, db_session: Session) -> None:
        message, group = make_message(), make_group()
        add_and_flush(db_session, message, group)
        add_and_flush(
            db_session,
            MessageGroup(message=message, mail_group=group, matched_by=GroupMatch.LIST_ID),
        )

        expect_integrity_error(
            db_session,
            MessageGroup(
                message_id=message.id, mail_group_id=group.id, matched_by=GroupMatch.TO_CC
            ),
        )

    def test_one_exclusion_per_message(self, db_session: Session) -> None:
        message = make_message()
        add_and_flush(
            db_session,
            message,
            Exclusion(message=message, kind=ExclusionKind.MARKETING, rule="blocklist"),
        )

        expect_integrity_error(
            db_session,
            Exclusion(message_id=message.id, kind=ExclusionKind.SYSTEM_NOTIFICATION, rule="bounce"),
        )

    def test_one_classification_per_thread(self, db_session: Session) -> None:
        thread = Thread()
        add_and_flush(db_session, thread, Classification(thread=thread))

        expect_integrity_error(db_session, Classification(thread_id=thread.id))


class TestCheckConstraints:
    @pytest.mark.parametrize(
        ("table", "column", "value"),
        [
            ("thread", "status", "closed"),
            ("message_group", "matched_by", "guess"),
            ("exclusion", "kind", "spam"),
            ("exclusion", "source", "manual"),
            ("message", "sender_kind", "robot"),
        ],
    )
    def test_enum_columns_reject_unknown_codes(
        self, db_session: Session, table: str, column: str, value: str
    ) -> None:
        # Raw SQL bypasses ORM validation, so this exercises the database constraint.
        insert_row(db_session, table, valid_row(db_session, table))

        with pytest.raises(IntegrityError):
            insert_row(db_session, table, {**valid_row(db_session, table), column: value})

    @pytest.mark.parametrize("confidence", [-0.01, 1.01])
    def test_confidence_must_be_within_unit_range(
        self, db_session: Session, confidence: float
    ) -> None:
        thread = Thread()
        add_and_flush(db_session, thread)

        expect_integrity_error(db_session, Classification(thread=thread, confidence=confidence))


class TestRelationships:
    def test_thread_messages_are_ordered_by_internal_date(self, db_session: Session) -> None:
        later = make_message(internal_date=T0 + timedelta(hours=2))
        earlier = make_message(internal_date=T0)
        thread = Thread(messages=[later, earlier])
        add_and_flush(db_session, thread)
        db_session.expire(thread, ["messages"])

        assert thread.messages == [earlier, later]

    def test_message_stored_once_across_groups(self, db_session: Session) -> None:
        sales, support = make_group(), make_group()
        message = make_message(
            group_links=[
                MessageGroup(mail_group=sales, matched_by=GroupMatch.LIST_ID),
                MessageGroup(mail_group=support, matched_by=GroupMatch.TO_CC),
            ]
        )
        add_and_flush(db_session, message)

        assert db_session.scalar(select(func.count()).select_from(Message)) == 1
        assert {link.mail_group for link in message.group_links} == {sales, support}
        assert [link.message for link in sales.message_links] == [message]

    def test_deleting_message_removes_links_and_exclusion(self, db_session: Session) -> None:
        group = make_group()
        message = make_message(
            group_links=[MessageGroup(mail_group=group, matched_by=GroupMatch.LIST_ID)]
        )
        message.exclusion = Exclusion(kind=ExclusionKind.MARKETING, rule="blocklist")
        add_and_flush(db_session, message)

        db_session.delete(message)
        db_session.flush()

        assert db_session.scalar(select(func.count()).select_from(MessageGroup)) == 0
        assert db_session.scalar(select(func.count()).select_from(Exclusion)) == 0
        assert db_session.get(MailGroup, group.id) is not None

    def test_group_with_messages_cannot_be_deleted(self, db_session: Session) -> None:
        group = make_group()
        add_and_flush(
            db_session,
            make_message(
                group_links=[MessageGroup(mail_group=group, matched_by=GroupMatch.LIST_ID)]
            ),
        )

        with pytest.raises(IntegrityError):
            db_session.execute(text("DELETE FROM mail_group WHERE id = :id"), {"id": group.id})

    def test_deleting_thread_removes_classification(self, db_session: Session) -> None:
        thread = Thread()
        add_and_flush(db_session, thread, Classification(thread=thread, confidence=0.9))

        db_session.execute(text("DELETE FROM thread WHERE id = :id"), {"id": thread.id})

        assert db_session.scalar(select(func.count()).select_from(Classification)) == 0

    def test_deleting_classified_message_keeps_classification(self, db_session: Session) -> None:
        message = make_message()
        thread = Thread(messages=[message])
        add_and_flush(db_session, thread)
        classification = Classification(thread=thread, classified_message_id=message.id)
        add_and_flush(db_session, classification)

        db_session.execute(text("DELETE FROM message WHERE id = :id"), {"id": message.id})
        db_session.refresh(classification)

        assert classification.classified_message_id is None


def test_in_unknown_group_selects_messages_without_links(db_session: Session) -> None:
    group = make_group()
    linked = make_message(group_links=[MessageGroup(mail_group=group, matched_by=GroupMatch.TO_CC)])
    orphan = make_message()
    add_and_flush(db_session, linked, orphan)

    unknown = db_session.scalars(select(Message).where(in_unknown_group())).all()

    assert unknown == [orphan]
