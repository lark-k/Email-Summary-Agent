import json
from collections import defaultdict
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.connectors import FetchErrorCode, FetchFailure, FileSource, GmailMetadata
from app.connectors import NormalizedMessage as Msg
from app.models import MailGroup, Message, MessageGroup, in_unknown_group
from app.models.enums import GroupMatch, MessageSource
from app.pipeline.ingest import (
    FINGERPRINT_PREFIX,
    GroupDirectory,
    IngestErrorCode,
    dedup_key,
    ingest_messages,
    is_digest_loop,
    parse_list_id,
)

SYNTHETIC_DIR = Path(__file__).resolve().parents[3] / "evals" / "samples" / "synthetic"
DIGEST_SENDER = "digest-agent@example.com"
SHANGHAI = timezone(timedelta(hours=8))


def msg(**overrides: Any) -> Msg:
    fields: dict[str, Any] = {
        "source": MessageSource.FILE,
        "source_ref": "a.eml",
        "rfc_message_id": "<a@customer.example>",
        "subject": "Quote request",
        "from_address": "buyer@customer.example",
        "to_addresses": ["sales@example.com"],
        "internal_date": datetime(2026, 11, 5, 10, 0, tzinfo=SHANGHAI),
        "sent_at": datetime(2026, 11, 5, 10, 0, tzinfo=SHANGHAI),
        "body_text": "Please send a quote.",
    }
    return Msg(**(fields | overrides))


def via(list_id: str, **overrides: Any) -> Msg:
    return msg(headers={"list-id": [f"<{list_id}>"]}, **overrides)


class TestDedupKey:
    def test_uses_message_id(self) -> None:
        assert dedup_key(msg()) == "<a@customer.example>"

    def test_fingerprint_without_message_id(self) -> None:
        key = dedup_key(msg(rfc_message_id=None))
        assert key.startswith(FINGERPRINT_PREFIX)
        assert key == dedup_key(msg(rfc_message_id=None))

    def test_fingerprint_ignores_body_footers_and_recipient_order(self) -> None:
        a = msg(rfc_message_id=None, to_addresses=["sales@example.com", "x@example.com"])
        b = msg(
            rfc_message_id=None,
            to_addresses=["x@example.com", "sales@example.com"],
            body_text="Please send a quote.\n-- \nYou received this via Google Groups.",
            source_ref="b.eml",
        )
        assert dedup_key(a) == dedup_key(b)

    @pytest.mark.parametrize(
        "change",
        [
            {"subject": "Other"},
            {"from_address": "other@customer.example"},
            {"sent_at": datetime(2026, 11, 5, 10, 0, 1, tzinfo=SHANGHAI)},
            {"cc_addresses": ["support@example.com"]},
        ],
    )
    def test_fingerprint_changes_with_identity_fields(self, change: dict[str, Any]) -> None:
        assert dedup_key(msg(rfc_message_id=None)) != dedup_key(msg(rfc_message_id=None, **change))

    def test_fingerprint_falls_back_to_internal_date(self) -> None:
        a = msg(rfc_message_id=None, sent_at=None)
        b = msg(rfc_message_id=None, sent_at=None, internal_date=datetime(2026, 11, 6, tzinfo=UTC))
        assert dedup_key(a) != dedup_key(b)


class TestDigestLoop:
    def test_digest_header(self) -> None:
        assert is_digest_loop(msg(headers={"X-Email-Digest-Agent": "digest"}), DIGEST_SENDER)

    def test_digest_sender(self) -> None:
        assert is_digest_loop(msg(from_address="Digest-Agent@Example.com"), DIGEST_SENDER)

    def test_customer_mail(self) -> None:
        assert not is_digest_loop(msg(), DIGEST_SENDER)


class TestGroupResolution:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("<sales.example.com>", "sales.example.com"),
            ("Sales Team <Sales.Example.com>", "sales.example.com"),
            ("sales.example.com", "sales.example.com"),
            ("  ", None),
        ],
    )
    def test_parse_list_id(self, raw: str, expected: str | None) -> None:
        assert parse_list_id(raw) == expected

    @pytest.fixture
    def directory(self) -> GroupDirectory:
        return GroupDirectory(
            [
                MailGroup(id=1, address="sales@example.com", list_id="sales.example.com"),
                MailGroup(id=2, address="support@example.com", list_id="support.example.com"),
                MailGroup(id=3, address="billing@example.com", list_id=None),
            ]
        )

    def test_list_id_wins_over_recipients(self, directory: GroupDirectory) -> None:
        message = via("support.example.com", cc_addresses=["billing@example.com"])
        assert directory.resolve(message) == ([2], GroupMatch.LIST_ID)

    def test_recipients_when_list_id_is_unknown(self, directory: GroupDirectory) -> None:
        message = via("news.vendor.example", cc_addresses=["billing@example.com"])
        assert directory.resolve(message) == ([1, 3], GroupMatch.TO_CC)

    def test_unknown_group(self, directory: GroupDirectory) -> None:
        assert directory.resolve(msg(to_addresses=["partners@example.com"])) == ([], None)


@pytest.fixture
def groups(db_session: Session) -> dict[str, int]:
    rows = [
        MailGroup(address="sales@example.com", list_id="sales.example.com", name="Sales"),
        MailGroup(address="support@example.com", list_id="support.example.com", name="Support"),
        MailGroup(address="billing@example.com", list_id="billing.example.com", name="Billing"),
    ]
    db_session.add_all(rows)
    db_session.flush()
    return {g.address.partition("@")[0]: g.id for g in rows}


def ingest(session: Session, *items: Msg | FetchFailure):
    return ingest_messages(session, items, digest_sender=DIGEST_SENDER)


def links(session: Session, message_id: int) -> dict[int, GroupMatch]:
    rows = session.execute(
        select(MessageGroup.mail_group_id, MessageGroup.matched_by).where(
            MessageGroup.message_id == message_id
        )
    )
    return {group_id: matched_by for group_id, matched_by in rows}


def count(session: Session, model: type) -> int:
    return session.scalar(select(func.count()).select_from(model)) or 0


class TestIngest:
    def test_stores_message_fields(self, db_session: Session, groups: dict[str, int]) -> None:
        report = ingest(db_session, via("sales.example.com", attachment_names=["q.pdf"]))

        assert (report.stored, report.duplicates, report.unknown_group) == (1, 0, 0)
        row = db_session.get_one(Message, report.message_ids[0])
        assert row.dedup_key == row.rfc_message_id == "<a@customer.example>"
        assert row.source == MessageSource.FILE
        assert row.source_ref == "a.eml"
        assert row.from_address == "buyer@customer.example"
        assert row.to_addresses == ["sales@example.com"]
        assert row.headers == {"list-id": ["<sales.example.com>"]}
        assert row.internal_date == datetime(2026, 11, 5, 2, 0, tzinfo=UTC)
        assert row.attachment_names == ["q.pdf"]
        assert row.thread_id is None
        assert row.gmail_message_id is None
        assert links(db_session, row.id) == {groups["sales"]: GroupMatch.LIST_ID}

    def test_gmail_metadata_is_stored(self, db_session: Session, groups: dict[str, int]) -> None:
        gmail = GmailMetadata(
            message_id="18c2f0a1", thread_id="18c2f000", history_id="42", label_ids=["INBOX"]
        )
        report = ingest(db_session, msg(source=MessageSource.GMAIL, gmail=gmail))

        row = db_session.get_one(Message, report.message_ids[0])
        assert (row.gmail_message_id, row.gmail_thread_id, row.gmail_history_id) == (
            "18c2f0a1",
            "18c2f000",
            "42",
        )
        assert row.gmail_label_ids == ["INBOX"]

    def test_multi_group_copies_are_stored_once(
        self, db_session: Session, groups: dict[str, int]
    ) -> None:
        report = ingest(
            db_session,
            via("sales.example.com", source_ref="a.sales.eml"),
            via("support.example.com", source_ref="a.support.eml"),
        )

        assert (report.stored, report.duplicates) == (1, 1)
        assert count(db_session, Message) == 1
        assert links(db_session, report.message_ids[0]) == {
            groups["sales"]: GroupMatch.LIST_ID,
            groups["support"]: GroupMatch.LIST_ID,
        }
        assert db_session.get_one(Message, report.message_ids[0]).source_ref == "a.sales.eml"

    def test_reimport_changes_nothing(self, db_session: Session, groups: dict[str, int]) -> None:
        items = [via("sales.example.com"), via("support.example.com", source_ref="b.eml")]
        first = ingest(db_session, *items)
        second = ingest(db_session, *items)

        assert (second.stored, second.duplicates) == (0, 2)
        assert second.message_ids == first.message_ids
        assert (count(db_session, Message), count(db_session, MessageGroup)) == (1, 2)

    def test_missing_message_id_uses_fingerprint(
        self, db_session: Session, groups: dict[str, int]
    ) -> None:
        report = ingest(
            db_session,
            via("sales.example.com", rfc_message_id=None),
            via("support.example.com", rfc_message_id=None, body_text="Quote please.\n--\nfooter"),
        )

        assert (report.stored, report.duplicates) == (1, 1)
        row = db_session.get_one(Message, report.message_ids[0])
        assert row.rfc_message_id is None
        assert row.dedup_key.startswith(FINGERPRINT_PREFIX)
        assert len(links(db_session, row.id)) == 2

    def test_recipient_groups(self, db_session: Session, groups: dict[str, int]) -> None:
        report = ingest(db_session, msg(cc_addresses=["SUPPORT@example.com"]))

        assert links(db_session, report.message_ids[0]) == {
            groups["sales"]: GroupMatch.TO_CC,
            groups["support"]: GroupMatch.TO_CC,
        }

    def test_disabled_group_still_matches(
        self, db_session: Session, groups: dict[str, int]
    ) -> None:
        db_session.get_one(MailGroup, groups["billing"]).enabled = False
        db_session.flush()

        report = ingest(db_session, via("billing.example.com"))

        assert links(db_session, report.message_ids[0]) == {groups["billing"]: GroupMatch.LIST_ID}

    def test_unknown_group_is_counted(self, db_session: Session, groups: dict[str, int]) -> None:
        report = ingest(
            db_session,
            msg(to_addresses=["partners@example.com"]),
            via("news.vendor.example", rfc_message_id="<b@x>", to_addresses=["me@example.com"]),
            via("sales.example.com", rfc_message_id="<c@x>"),
        )

        assert (report.stored, report.unknown_group) == (3, 2)
        unknown = db_session.scalars(select(Message.id).where(in_unknown_group())).all()
        assert sorted(unknown) == sorted(report.message_ids[:2])

    def test_later_group_copy_leaves_the_unknown_group(
        self, db_session: Session, groups: dict[str, int]
    ) -> None:
        report = ingest(
            db_session,
            msg(to_addresses=["partners@example.com"], source_ref="a.eml"),
            via("sales.example.com", source_ref="b.eml"),
        )

        assert report.unknown_group == 0
        assert links(db_session, report.message_ids[0]) == {groups["sales"]: GroupMatch.LIST_ID}

    @pytest.mark.parametrize(
        "loop",
        [
            {"headers": {"x-email-digest-agent": ["digest"]}},
            {"from_address": DIGEST_SENDER, "rfc_message_id": "<digest@example.com>"},
        ],
    )
    def test_digest_loops_are_dropped(
        self, db_session: Session, groups: dict[str, int], loop: dict[str, Any]
    ) -> None:
        report = ingest(db_session, msg(**loop))

        assert (report.loops_dropped, report.stored) == (1, 0)
        assert report.message_ids == []
        assert count(db_session, Message) == 0

    def test_fetch_failures_are_reported(self, db_session: Session, groups: dict[str, int]) -> None:
        failure = FetchFailure(source_ref="bad.eml", code=FetchErrorCode.PARSE_FAILED, detail="x")
        report = ingest(db_session, failure, msg())

        assert report.stored == 1
        assert [(f.source_ref, f.code) for f in report.failures] == [("bad.eml", "parse_failed")]

    def test_nul_characters_are_removed(self, db_session: Session, groups: dict[str, int]) -> None:
        report = ingest(db_session, msg(subject="Quote\x00", body_text="a\x00b", from_name="B\x00"))

        row = db_session.get_one(Message, report.message_ids[0])
        assert (row.subject, row.body_text, row.from_name) == ("Quote", "ab", "B")

    def test_store_failure_does_not_stop_the_batch(
        self, db_session: Session, groups: dict[str, int]
    ) -> None:
        gmail = GmailMetadata(message_id="same-gmail-id", thread_id="t")
        report = ingest(
            db_session,
            msg(source=MessageSource.GMAIL, gmail=gmail, source_ref="g1"),
            msg(source=MessageSource.GMAIL, gmail=gmail, source_ref="g2", rfc_message_id="<b@x>"),
            msg(source_ref="c.eml", rfc_message_id="<c@x>"),
        )

        assert report.stored == 2
        [failure] = report.failures
        assert (failure.source_ref, failure.code) == ("g2", IngestErrorCode.STORE_FAILED)
        assert failure.detail.startswith("UniqueViolation")
        assert "uq_message_gmail_message_id" in failure.detail
        assert "same-gmail-id" not in failure.detail
        assert count(db_session, Message) == 2


class TestSyntheticSamples:
    @pytest.fixture
    def manifest(self) -> dict[str, Any]:
        return json.loads((SYNTHETIC_DIR / "manifest.json").read_text(encoding="utf-8"))

    @pytest.fixture
    def synthetic_groups(self, db_session: Session, manifest: dict[str, Any]) -> dict[str, int]:
        rows = [MailGroup(**g) for g in manifest["config"]["groups"]]
        db_session.add_all(rows)
        db_session.flush()
        return {g.address: g.id for g in rows}

    def run(self, session: Session, manifest: dict[str, Any]):
        source = FileSource([SYNTHETIC_DIR])
        return ingest_messages(
            session, source.fetch(), digest_sender=manifest["config"]["digest_sender"]
        )

    def test_matches_manifest(
        self, db_session: Session, manifest: dict[str, Any], synthetic_groups: dict[str, int]
    ) -> None:
        entries = manifest["messages"]
        kept = [e for e in entries if e["filter"] != "loop"]
        copies = [e for e in kept if "duplicate_of" in e]

        report = self.run(db_session, manifest)

        assert report.failures == []
        assert report.loops_dropped == len(entries) - len(kept)
        assert report.duplicates == len(copies)
        assert report.stored == len(kept) - len(copies)
        assert report.unknown_group == sum(1 for e in kept if not e["groups"])

        expected: dict[str, dict[int, GroupMatch]] = defaultdict(dict)
        for e in kept:
            key = e["message_id"] or e["file"]
            for address in e["groups"]:
                expected[key][synthetic_groups[address]] = GroupMatch(e["group_match"])

        rows = db_session.scalars(select(Message)).all()
        assert len(rows) == report.stored
        for row in rows:
            key = row.rfc_message_id or row.source_ref.removeprefix(SYNTHETIC_DIR.as_posix() + "/")
            assert links(db_session, row.id) == expected.get(key, {}), key

        stored_ids = {r.rfc_message_id for r in rows}
        for e in entries:
            if e["filter"] == "loop":
                assert e["message_id"] not in stored_ids

    def test_reimport_is_idempotent(
        self, db_session: Session, manifest: dict[str, Any], synthetic_groups: dict[str, int]
    ) -> None:
        first = self.run(db_session, manifest)
        before = (count(db_session, Message), count(db_session, MessageGroup))

        second = self.run(db_session, manifest)

        assert second.stored == 0
        assert second.duplicates == first.stored + first.duplicates
        assert (count(db_session, Message), count(db_session, MessageGroup)) == before
