import json
from collections import defaultdict
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.connectors import FileSource, GmailMetadata
from app.connectors import NormalizedMessage as Msg
from app.models import Exclusion, MailGroup, Message, Thread
from app.models.enums import ExclusionKind, MessageSource, SenderKind, ThreadStatus
from app.pipeline.ingest import ingest_messages
from app.pipeline.threads import (
    assign_threads,
    domain_of,
    header_keys,
    refresh_threads,
    sender_kind,
)

SYNTHETIC_DIR = Path(__file__).resolve().parents[3] / "evals" / "samples" / "synthetic"
DIGEST_SENDER = "digest-agent@example.com"
COMPANY_DOMAINS = ["example.com"]
SHANGHAI = timezone(timedelta(hours=8))


def at(day: int, hour: int) -> datetime:
    return datetime(2026, 11, day, hour, 0, tzinfo=SHANGHAI)


def msg(message_id: str | None, when: datetime, **overrides: Any) -> Msg:
    fields: dict[str, Any] = {
        "source": MessageSource.FILE,
        "source_ref": f"{message_id or 'no-id'}.eml",
        "rfc_message_id": message_id,
        "subject": "Quote request",
        "from_address": "buyer@customer.example",
        "to_addresses": ["sales@example.com"],
        "internal_date": when,
        "sent_at": when,
    }
    return Msg(**(fields | overrides))


def reply(message_id: str, when: datetime, *parents: str, **overrides: Any) -> Msg:
    """A reply to the last parent, referencing all of them."""
    fields = {"in_reply_to": parents[-1], "reference_ids": list(parents)}
    return msg(message_id, when, **({"subject": "Re: Quote request"} | fields | overrides))


def internal(message_id: str, when: datetime, *parents: str, **overrides: Any) -> Msg:
    return reply(
        message_id,
        when,
        *parents,
        from_address="alice@example.com",
        to_addresses=["buyer@customer.example"],
        cc_addresses=["sales@example.com"],
        **overrides,
    )


def gmail(message_id: str, thread_id: str, when: datetime, **overrides: Any) -> Msg:
    meta = GmailMetadata(message_id=message_id.strip("<>")[:16], thread_id=thread_id)
    return msg(message_id, when, source=MessageSource.GMAIL, gmail=meta, **overrides)


def run(session: Session, *items: Msg):
    ids = ingest_messages(session, items, digest_sender=DIGEST_SENDER).message_ids
    return assign_threads(session, ids, company_domains=COMPANY_DOMAINS)


def thread_of(session: Session, message_id: str) -> int | None:
    return session.scalar(select(Message.thread_id).where(Message.rfc_message_id == message_id))


def thread_count(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(Thread)) or 0


class TestSenderKind:
    @pytest.mark.parametrize(
        ("address", "expected"),
        [
            ("alice@example.com", SenderKind.INTERNAL),
            ("alice@EXAMPLE.com", SenderKind.INTERNAL),
            ("bob@cn.example.com", SenderKind.CUSTOMER),
            ("buyer@example.com.evil.example", SenderKind.CUSTOMER),
            ("buyer@customer.example", SenderKind.CUSTOMER),
            ("not-an-address", SenderKind.CUSTOMER),
            (None, SenderKind.CUSTOMER),
        ],
    )
    def test_company_domain_is_internal(self, address: str | None, expected: SenderKind) -> None:
        assert sender_kind(address, {"example.com"}) == expected

    def test_domain_of(self) -> None:
        assert domain_of("a@B.Example") == "b.example"
        assert domain_of("a@") is None


class TestHeaderKeys:
    def test_own_key_then_parents_without_duplicates(self) -> None:
        message = Message(dedup_key="<c@x>", in_reply_to="<b@x>", reference_ids=["<a@x>", "<b@x>"])
        assert header_keys(message) == ["<c@x>", "<b@x>", "<a@x>"]


class TestAssignThreads:
    def test_reply_chain_is_one_thread(self, db_session: Session) -> None:
        report = run(
            db_session,
            msg("<a@x>", at(2, 10)),
            internal("<b@example.com>", at(2, 11), "<a@x>"),
            reply("<c@x>", at(2, 12), "<a@x>", "<b@example.com>"),
        )

        assert (report.assigned, report.created, report.merged) == (3, 1, 0)
        assert {thread_of(db_session, m) for m in ("<a@x>", "<b@example.com>", "<c@x>")} == {
            report.thread_ids[0]
        }

    def test_reply_imported_before_its_parent(self, db_session: Session) -> None:
        first = run(db_session, reply("<b@x>", at(2, 11), "<a@x>"))
        second = run(db_session, msg("<a@x>", at(2, 10)))

        assert (second.created, second.merged) == (0, 0)
        assert second.thread_ids == first.thread_ids
        assert thread_of(db_session, "<a@x>") == thread_of(db_session, "<b@x>")

    def test_out_of_order_within_one_batch(self, db_session: Session) -> None:
        report = run(db_session, reply("<b@x>", at(2, 11), "<a@x>"), msg("<a@x>", at(2, 10)))

        assert (report.assigned, report.created) == (2, 1)

    def test_siblings_of_a_missing_parent_share_a_thread(self, db_session: Session) -> None:
        run(db_session, reply("<b@x>", at(2, 11), "<missing@x>"))
        report = run(db_session, reply("<c@x>", at(2, 12), "<missing@x>"))

        assert report.created == 0
        assert thread_of(db_session, "<b@x>") == thread_of(db_session, "<c@x>")

    def test_same_subject_without_headers_stays_apart(self, db_session: Session) -> None:
        report = run(db_session, msg("<a@x>", at(2, 10)), msg("<b@x>", at(2, 11)))

        assert report.created == 2
        assert thread_of(db_session, "<a@x>") != thread_of(db_session, "<b@x>")

    def test_late_message_merges_threads_into_the_older_one(self, db_session: Session) -> None:
        first = run(db_session, msg("<a@x>", at(2, 10)), reply("<c@x>", at(2, 12), "<b@x>"))
        assert first.created == 2
        older = min(first.thread_ids)

        second = run(db_session, reply("<b@x>", at(2, 11), "<a@x>"))

        assert (second.created, second.merged, second.thread_ids) == (0, 1, [older])
        assert {thread_of(db_session, m) for m in ("<a@x>", "<b@x>", "<c@x>")} == {older}
        assert thread_count(db_session) == 1
        assert db_session.get_one(Thread, older).last_customer_message_at == at(2, 12)

    def test_message_without_message_id_gets_its_own_thread(self, db_session: Session) -> None:
        report = run(db_session, msg(None, at(2, 10)), msg("<a@x>", at(2, 10)))

        assert report.created == 2

    def test_already_threaded_messages_are_skipped(self, db_session: Session) -> None:
        items = (msg("<a@x>", at(2, 10)), reply("<b@x>", at(2, 11), "<a@x>"))
        first = run(db_session, *items)
        again = run(db_session, *items)

        assert (again.assigned, again.created, again.thread_ids) == (0, 0, [])
        assert thread_count(db_session) == 1
        assert assign_threads(db_session, [], company_domains=COMPANY_DOMAINS).assigned == 0
        assert first.assigned == 2

    def test_gmail_threads_by_thread_id_only(self, db_session: Session) -> None:
        report = run(
            db_session,
            msg("<local@x>", at(2, 9)),
            gmail("<g1@x>", "t-1", at(2, 10)),
            gmail("<g2@x>", "t-1", at(2, 11), subject="Different subject"),
            gmail("<g3@x>", "t-2", at(2, 12), in_reply_to="<local@x>"),
        )

        assert report.created == 3
        g1 = thread_of(db_session, "<g1@x>")
        assert g1 == thread_of(db_session, "<g2@x>")
        assert db_session.get_one(Thread, g1).gmail_thread_id == "t-1"
        assert thread_of(db_session, "<g3@x>") != thread_of(db_session, "<local@x>")

    def test_gmail_thread_is_reused_across_runs(self, db_session: Session) -> None:
        first = run(db_session, gmail("<g1@x>", "t-1", at(2, 10)))
        second = run(db_session, gmail("<g2@x>", "t-1", at(2, 11)))

        assert second.created == 0
        assert second.thread_ids == first.thread_ids

    def test_sender_kind_and_thread_times(self, db_session: Session) -> None:
        report = run(
            db_session,
            msg("<a@x>", at(2, 10)),
            internal("<b@example.com>", at(2, 11), "<a@x>"),
        )

        kinds = dict(db_session.execute(select(Message.rfc_message_id, Message.sender_kind)).all())
        assert kinds == {"<a@x>": SenderKind.CUSTOMER, "<b@example.com>": SenderKind.INTERNAL}
        thread = db_session.get_one(Thread, report.thread_ids[0])
        assert thread.subject == "Quote request"
        assert (thread.first_message_at, thread.last_message_at) == (at(2, 10), at(2, 11))
        assert thread.last_customer_message_at == at(2, 10)

    def test_subject_comes_from_the_earliest_message(self, db_session: Session) -> None:
        run(db_session, reply("<b@x>", at(2, 11), "<a@x>"))
        report = run(db_session, msg("<a@x>", at(2, 10), subject="Original"))

        assert db_session.get_one(Thread, report.thread_ids[0]).subject == "Original"

    def test_internal_only_thread_has_no_customer_time(self, db_session: Session) -> None:
        report = run(db_session, msg("<a@example.com>", at(2, 10), from_address="a@example.com"))

        thread = db_session.get_one(Thread, report.thread_ids[0])
        assert thread.last_customer_message_at is None
        assert thread.last_message_at == at(2, 10)

    def test_excluded_mail_is_not_customer_activity(self, db_session: Session) -> None:
        report = run(
            db_session,
            msg("<a@x>", at(2, 10)),
            reply("<ooo@x>", at(2, 12), "<a@x>", subject="Out of office"),
        )
        [thread_id] = report.thread_ids
        ooo = db_session.scalar(select(Message).where(Message.rfc_message_id == "<ooo@x>"))
        assert ooo is not None
        db_session.add(
            Exclusion(message_id=ooo.id, kind=ExclusionKind.SYSTEM_NOTIFICATION, rule="ooo")
        )
        db_session.flush()
        db_session.expire_all()

        refresh_threads(db_session, [thread_id], company_domains=COMPANY_DOMAINS)

        thread = db_session.get_one(Thread, thread_id)
        assert thread.last_customer_message_at == at(2, 10)
        assert thread.last_message_at == at(2, 12)


class TestSyntheticSamples:
    @pytest.fixture
    def manifest(self) -> dict[str, Any]:
        return json.loads((SYNTHETIC_DIR / "manifest.json").read_text(encoding="utf-8"))

    def test_threads_match_manifest(self, db_session: Session, manifest: dict[str, Any]) -> None:
        config = manifest["config"]
        db_session.add_all(MailGroup(**g) for g in config["groups"])
        db_session.flush()
        ingested = ingest_messages(
            db_session, FileSource([SYNTHETIC_DIR]).fetch(), digest_sender=config["digest_sender"]
        )

        report = assign_threads(
            db_session, ingested.message_ids, company_domains=config["company_domains"]
        )

        expected = {
            e["message_id"] or e["file"]: e for e in manifest["messages"] if e["thread"] is not None
        }
        members: dict[int, set[str]] = defaultdict(set)
        for row in db_session.scalars(select(Message)):
            key = row.rfc_message_id or row.source_ref.removeprefix(SYNTHETIC_DIR.as_posix() + "/")
            entry = expected[key]
            assert row.sender_kind == SenderKind(entry["sender_kind"]), key
            assert row.thread_id is not None
            members[row.thread_id].add(entry["thread"])

        assert report.created == len(manifest["threads"]) == thread_count(db_session)
        assert report.merged == 0
        assert all(len(keys) == 1 for keys in members.values()), members
        assert {next(iter(keys)) for keys in members.values()} == manifest["threads"].keys()

        by_key = {next(iter(keys)): tid for tid, keys in members.items()}
        statuses = {key: db_session.get_one(Thread, tid).status for key, tid in by_key.items()}
        assert statuses == {
            key: ThreadStatus(t["status"]) for key, t in manifest["threads"].items()
        }
        demo_2 = db_session.get_one(Thread, by_key["demo_2"])
        assert demo_2.subject == "Demo of the admin console for our IT team"
        assert demo_2.last_customer_message_at == datetime(2026, 11, 2, 7, 0, tzinfo=UTC)
        invoice = db_session.get_one(Thread, by_key["invoice_extend_2"])
        assert invoice.first_message_at == datetime(2026, 11, 2, 6, 0, tzinfo=UTC)
        assert invoice.last_customer_message_at == datetime(2026, 11, 4, 1, 0, tzinfo=UTC)
