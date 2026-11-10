from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Exclusion, MailGroup, Message, Thread
from app.models.enums import ExclusionKind, SenderKind, ThreadStatus
from app.pipeline.thread_status import (
    TRANSITIONS,
    UNREPLIED,
    ThreadEvent,
    derive_status,
    message_event,
    next_status,
    thread_events,
)
from app.pipeline.threads import claim_thread, refresh_threads
from tests.test_threads import COMPANY_DOMAINS, at, internal, msg, reply, run, thread_of

S = ThreadStatus
E = ThreadEvent
GROUPS = {"sales@example.com", "partners@groups.partner.example"}


class TestTransitions:
    @pytest.mark.parametrize(
        ("status", "event", "expected"),
        [
            (S.NEW, E.CUSTOMER_MAIL, S.NEW),
            (S.NEW, E.INTERNAL_NOTE, S.IN_PROGRESS),
            (S.NEW, E.INTERNAL_REPLY, S.REPLIED),
            (S.NEW, E.CLAIM, S.IN_PROGRESS),
            (S.IN_PROGRESS, E.CUSTOMER_MAIL, S.IN_PROGRESS),
            (S.IN_PROGRESS, E.INTERNAL_NOTE, S.IN_PROGRESS),
            (S.IN_PROGRESS, E.INTERNAL_REPLY, S.REPLIED),
            (S.IN_PROGRESS, E.CLAIM, S.IN_PROGRESS),
            (S.REPLIED, E.CUSTOMER_MAIL, S.REOPENED),
            (S.REPLIED, E.INTERNAL_NOTE, S.REPLIED),
            (S.REPLIED, E.INTERNAL_REPLY, S.REPLIED),
            (S.REPLIED, E.CLAIM, S.REPLIED),
            (S.REOPENED, E.CUSTOMER_MAIL, S.REOPENED),
            (S.REOPENED, E.INTERNAL_NOTE, S.IN_PROGRESS),
            (S.REOPENED, E.INTERNAL_REPLY, S.REPLIED),
            (S.REOPENED, E.CLAIM, S.IN_PROGRESS),
        ],
    )
    def test_next_status(self, status: S, event: E, expected: S) -> None:
        assert next_status(status, event) == expected

    def test_every_status_handles_every_event(self) -> None:
        assert set(TRANSITIONS) == set(S)
        assert all(set(row) == set(E) for row in TRANSITIONS.values())

    @pytest.mark.parametrize(
        ("events", "expected"),
        [
            ([], S.NEW),
            ([E.CUSTOMER_MAIL, E.CUSTOMER_MAIL], S.NEW),
            ([E.CUSTOMER_MAIL, E.INTERNAL_NOTE], S.IN_PROGRESS),
            ([E.CUSTOMER_MAIL, E.INTERNAL_REPLY], S.REPLIED),
            ([E.CUSTOMER_MAIL, E.INTERNAL_REPLY, E.CUSTOMER_MAIL], S.REOPENED),
            ([E.CUSTOMER_MAIL, E.INTERNAL_REPLY, E.INTERNAL_NOTE], S.REPLIED),
            ([E.CUSTOMER_MAIL, E.INTERNAL_REPLY, E.CUSTOMER_MAIL, E.CLAIM], S.IN_PROGRESS),
            ([E.CUSTOMER_MAIL, E.CLAIM, E.CUSTOMER_MAIL], S.IN_PROGRESS),
        ],
    )
    def test_derive_status(self, events: list[E], expected: S) -> None:
        assert derive_status(events) == expected

    def test_unreplied_statuses(self) -> None:
        assert set(S) - UNREPLIED == {S.REPLIED}


def stored(sender: SenderKind, *to: str, cc: tuple[str, ...] = (), **fields: object) -> Message:
    return Message(sender_kind=sender, to_addresses=list(to), cc_addresses=list(cc), **fields)


class TestMessageEvent:
    @pytest.mark.parametrize(
        ("message", "expected"),
        [
            (stored(SenderKind.CUSTOMER, "sales@example.com"), E.CUSTOMER_MAIL),
            (stored(SenderKind.INTERNAL, "buyer@customer.example"), E.INTERNAL_REPLY),
            (
                stored(SenderKind.INTERNAL, "bob@example.com", cc=("buyer@customer.example",)),
                E.INTERNAL_REPLY,
            ),
            (
                stored(SenderKind.INTERNAL, "bob@example.com", cc=("sales@example.com",)),
                E.INTERNAL_NOTE,
            ),
            (stored(SenderKind.INTERNAL, "partners@groups.partner.example"), E.INTERNAL_NOTE),
            (stored(SenderKind.INTERNAL, "bob@cn.example.com"), E.INTERNAL_REPLY),
            (stored(SenderKind.INTERNAL), E.INTERNAL_NOTE),
        ],
    )
    def test_event(self, message: Message, expected: E) -> None:
        assert message_event(message, {"example.com"}, GROUPS) == expected

    def test_excluded_mail_has_no_event(self) -> None:
        message = stored(SenderKind.CUSTOMER, "sales@example.com")
        message.exclusion = Exclusion(kind=ExclusionKind.MARKETING, rule="blocked_domain")
        assert message_event(message, {"example.com"}, GROUPS) is None

    def test_events_follow_time_and_claims_sort_after_mail(self) -> None:
        noon = datetime(2026, 11, 2, 12, tzinfo=UTC)
        later = stored(SenderKind.INTERNAL, "buyer@customer.example", id=2, internal_date=noon)
        earlier = stored(
            SenderKind.CUSTOMER, "sales@example.com", id=1, internal_date=noon.replace(hour=9)
        )

        events = thread_events([later, earlier], noon, {"example.com"}, GROUPS)

        assert events == [E.CUSTOMER_MAIL, E.INTERNAL_REPLY, E.CLAIM]


def status(session: Session, message_id: str) -> ThreadStatus:
    thread_id = thread_of(session, message_id)
    assert thread_id is not None
    return session.get_one(Thread, thread_id).status


class TestThreadStatus:
    def test_customer_mail_only_is_new(self, db_session: Session) -> None:
        run(db_session, msg("<a@x>", at(2, 10)), reply("<b@x>", at(2, 11), "<a@x>"))

        assert status(db_session, "<a@x>") == S.NEW

    def test_reply_then_customer_writes_again(self, db_session: Session) -> None:
        run(db_session, msg("<a@x>", at(2, 10)), internal("<r1@example.com>", at(2, 11), "<a@x>"))
        assert status(db_session, "<a@x>") == S.REPLIED

        run(db_session, reply("<b@x>", at(3, 9), "<a@x>", "<r1@example.com>"))
        assert status(db_session, "<a@x>") == S.REOPENED

        run(db_session, internal("<r2@example.com>", at(3, 10), "<b@x>"))
        assert status(db_session, "<a@x>") == S.REPLIED

    def test_internal_note_marks_in_progress(self, db_session: Session) -> None:
        note = reply(
            "<n@example.com>",
            at(2, 11),
            "<a@x>",
            from_address="alice@example.com",
            to_addresses=["bob@example.com"],
            cc_addresses=["sales@example.com"],
        )
        run(db_session, msg("<a@x>", at(2, 10)), note)

        assert status(db_session, "<a@x>") == S.IN_PROGRESS

    def test_reopened_then_internal_note_is_in_progress(self, db_session: Session) -> None:
        run(
            db_session,
            msg("<a@x>", at(2, 10)),
            internal("<r@example.com>", at(2, 11), "<a@x>"),
            reply("<b@x>", at(3, 9), "<r@example.com>"),
            reply(
                "<n@example.com>",
                at(3, 10),
                "<b@x>",
                from_address="alice@example.com",
                to_addresses=["sales@example.com"],
            ),
        )

        assert status(db_session, "<a@x>") == S.IN_PROGRESS

    def test_older_mail_arriving_late_does_not_reopen(self, db_session: Session) -> None:
        run(db_session, internal("<r@example.com>", at(2, 11), "<a@x>"))
        assert status(db_session, "<r@example.com>") == S.REPLIED

        run(db_session, msg("<a@x>", at(2, 10)))

        assert status(db_session, "<a@x>") == S.REPLIED

    def test_excluded_customer_mail_does_not_reopen(self, db_session: Session) -> None:
        report = run(
            db_session,
            msg("<a@x>", at(2, 10)),
            internal("<r@example.com>", at(2, 11), "<a@x>"),
            reply("<ooo@x>", at(2, 12), "<r@example.com>", subject="Out of office"),
        )
        assert status(db_session, "<a@x>") == S.REOPENED
        ooo = db_session.scalar(select(Message.id).where(Message.rfc_message_id == "<ooo@x>"))
        assert ooo is not None
        db_session.add(
            Exclusion(message_id=ooo, kind=ExclusionKind.SYSTEM_NOTIFICATION, rule="out_of_office")
        )
        db_session.flush()
        db_session.expire_all()

        refresh_threads(db_session, report.thread_ids, company_domains=COMPANY_DOMAINS)

        assert status(db_session, "<a@x>") == S.REPLIED

    def test_claim_is_an_event_that_survives_replays(self, db_session: Session) -> None:
        report = run(db_session, msg("<a@x>", at(2, 10)))
        thread = db_session.get_one(Thread, report.thread_ids[0])

        assert claim_thread(db_session, thread, company_domains=COMPANY_DOMAINS, at=at(2, 12)) == (
            S.IN_PROGRESS
        )
        assert thread.claimed_at == at(2, 12)
        assert thread.claimed_at.tzinfo == UTC

        run(db_session, reply("<b@x>", at(2, 13), "<a@x>"))
        assert thread.status == S.IN_PROGRESS

        run(db_session, internal("<r@example.com>", at(2, 14), "<b@x>"))
        assert thread.status == S.REPLIED

        run(db_session, reply("<c@x>", at(3, 9), "<r@example.com>"))
        assert thread.status == S.REOPENED

        claim_thread(db_session, thread, company_domains=COMPANY_DOMAINS, at=at(3, 10))
        assert thread.status == S.IN_PROGRESS

    def test_claim_before_late_mail_is_replayed_in_order(self, db_session: Session) -> None:
        report = run(db_session, msg("<a@x>", at(2, 10)))
        thread = db_session.get_one(Thread, report.thread_ids[0])
        claim_thread(db_session, thread, company_domains=COMPANY_DOMAINS, at=at(2, 12))

        run(db_session, internal("<r@example.com>", at(2, 11), "<a@x>"))

        assert thread.status == S.REPLIED

    def test_claim_on_replied_thread_changes_nothing(self, db_session: Session) -> None:
        report = run(
            db_session, msg("<a@x>", at(2, 10)), internal("<r@example.com>", at(2, 11), "<a@x>")
        )
        thread = db_session.get_one(Thread, report.thread_ids[0])

        assert claim_thread(db_session, thread, company_domains=COMPANY_DOMAINS) == S.REPLIED
        assert thread.claimed_at is not None

    def test_merge_keeps_the_latest_claim(self, db_session: Session) -> None:
        first = run(db_session, msg("<a@x>", at(2, 10)), reply("<c@x>", at(2, 12), "<b@x>"))
        older, newer = sorted(first.thread_ids)
        claim_thread(
            db_session,
            db_session.get_one(Thread, newer),
            company_domains=COMPANY_DOMAINS,
            at=at(2, 13),
        )

        run(db_session, reply("<b@x>", at(2, 11), "<a@x>"))

        thread = db_session.get_one(Thread, older)
        assert (thread.claimed_at, thread.status) == (at(2, 13), S.IN_PROGRESS)

    def test_reply_to_a_group_on_another_domain_is_a_note(self, db_session: Session) -> None:
        db_session.add(MailGroup(address="partners@groups.partner.example", name="Partners"))
        db_session.flush()
        note = reply(
            "<n@example.com>",
            at(2, 11),
            "<a@x>",
            from_address="alice@example.com",
            to_addresses=["partners@groups.partner.example"],
        )
        run(db_session, msg("<a@x>", at(2, 10)), note)

        assert status(db_session, "<a@x>") == S.IN_PROGRESS
