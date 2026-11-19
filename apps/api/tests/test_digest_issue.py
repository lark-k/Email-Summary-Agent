from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.delivery import EmailSender, FileOutbox, OutgoingEmail, SendError, SendResult
from app.digest.daily import DailyDigestContent
from app.digest.issue import (
    DELIVERY_FAILED,
    INVALID_RECIPIENT,
    MAX_ATTEMPTS,
    UNEXPECTED_ERROR,
    issue_digests,
    load_content,
    new_revision,
    retry_delay,
    send_digest,
    send_pending,
)
from app.digest.weekly import WeeklyDigestContent
from app.models import Category, Delivery, Digest, MailGroup, Message, RecipientRule
from app.models.enums import DeliveryStatus, DigestPeriod, DigestStatus
from tests.test_classify import prepare
from tests.test_threads import at, msg

TZ = ZoneInfo("Asia/Shanghai")
CONSOLE = "https://console.example.com"
SENDER = "digest-agent@example.com"
SALES = "sales@example.com"
SUPPORT = "support@example.com"
ALICE, BOB = "alice@example.com", "bob@example.com"


def day(n: int) -> date:
    return date(2026, 11, n)


def morning(n: int) -> datetime:
    """08:00 local on day `n`, when the digest of the day before is finalized."""
    return at(n, 8)


@pytest.fixture
def factory(db_session: Session) -> sessionmaker[Session]:
    return sessionmaker(
        bind=db_session.connection(),
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
    )


@pytest.fixture
def groups(db_session: Session) -> None:
    db_session.add_all(
        [MailGroup(address=SALES, name="Sales"), MailGroup(address=SUPPORT, name="Support")]
    )
    db_session.flush()


def rule(session: Session, **fields: Any) -> RecipientRule:
    values: dict[str, Any] = {
        "name": "Sales daily",
        "period": DigestPeriod.DAILY,
        "recipients": [ALICE, BOB],
    }
    values.update(fields)
    group_id = values.pop("mail_group_id", None)
    category_id = values.pop("category_id", None)
    groups = values.pop("groups", None)
    categories = values.pop("categories", None)
    customers = values.pop("customers", None)
    found = RecipientRule(**values)
    if groups is None and group_id is not None:
        groups = [session.get(MailGroup, group_id)]
    if categories is None and category_id is not None:
        categories = [session.get(Category, category_id)]
    if groups is not None:
        found.groups = list(groups)
    if categories is not None:
        found.categories = list(categories)
    if customers is not None:
        found.customers = list(customers)
    session.add(found)
    session.flush()
    return found


def mail(session: Session, *items: Any, stored: datetime | None = None) -> None:
    """Store mail as synced at `stored`, or right when it was written."""
    prepare(session, *items)
    ids = [i.rfc_message_id for i in items]
    created = stored if stored is not None else Message.internal_date
    session.execute(
        update(Message).where(Message.rfc_message_id.in_(ids)).values(created_at=created)
    )


def issue(
    session: Session, n: int, *, period: DigestPeriod = DigestPeriod.DAILY, **options: Any
) -> list[Digest]:
    now = options.pop("now", morning(n + 1 if period == DigestPeriod.DAILY else n + 7))
    return issue_digests(session, period, day(n), tz=TZ, console_url=CONSOLE, now=now, **options)


def count(session: Session, model: type) -> int:
    return session.scalar(select(func.count()).select_from(model)) or 0


class Memory(EmailSender):
    """Records sent mail; fails a recipient with the errors queued for it, in order."""

    kind = "memory"

    def __init__(self) -> None:
        self.failures: dict[str, list[Exception]] = {}
        self.sent: list[OutgoingEmail] = []

    def send(self, email: OutgoingEmail) -> SendResult:
        queued = self.failures.get(email.recipient)
        if queued:
            raise queued.pop(0)
        self.sent.append(email)
        return SendResult(provider_message_id=f"memory-{len(self.sent)}")


def failing(recipient: str, *errors: Exception) -> Memory:
    sender = Memory()
    sender.failures[recipient] = list(errors)
    return sender


def send(factory: sessionmaker[Session], sender: EmailSender, clock: datetime | None = None):
    when = clock or datetime.now(UTC)
    return send_pending(factory, sender, sender_address=SENDER, clock=lambda: when)


def later(days: int) -> datetime:
    """Past every retry delay of a delivery updated in this test."""
    return datetime.now(UTC) + timedelta(days=days)


def deliveries(session: Session, digest: Digest) -> dict[str, Delivery]:
    session.expire_all()
    return {d.recipient: d for d in session.get_one(Digest, digest.id).deliveries}


@pytest.mark.usefixtures("groups")
class TestIssue:
    def test_finalizes_each_rule_once(self, db_session: Session) -> None:
        sales_id = db_session.scalar(select(MailGroup.id).where(MailGroup.address == SALES))
        sales = rule(db_session, mail_group_id=sales_id)
        everything = rule(db_session, name="Everything", recipients=["Boss@Example.com "])
        mail(db_session, msg("<q@x>", at(2, 9), subject="Quote"))

        first, second = issue(db_session, 2)

        assert (first.recipient_rule_id, second.recipient_rule_id) == (sales.id, everything.id)
        assert first.status == DigestStatus.FINALIZED
        assert first.revision == 1
        assert first.finalized_at == morning(3)
        assert (first.period_start, first.period_end) == (at(2, 0), at(3, 0))
        assert first.subject == "Daily email digest 2026-11-02: 1 conversations (Group: Sales)"
        assert first.body_html and "Quote" in first.body_html
        assert first.body_text and "Quote" in first.body_text
        assert first.rule_snapshot is not None and first.rule_snapshot["name"] == "Sales daily"
        content = load_content(first)
        assert isinstance(content, DailyDigestContent)
        assert [i.subject for i in content.items] == ["Quote"]
        assert sorted(d.recipient for d in first.deliveries) == [ALICE, BOB]
        assert all(d.status == DeliveryStatus.PENDING for d in first.deliveries)
        assert [d.recipient for d in second.deliveries] == ["boss@example.com"]

    def test_issuing_again_keeps_the_finalized_digest(self, db_session: Session) -> None:
        rule(db_session)
        mail(db_session, msg("<q@x>", at(2, 9), subject="Quote"))
        (first,) = issue(db_session, 2)
        subject = first.subject
        mail(
            db_session,
            msg("<d@x>", at(2, 10), subject="Demo"),
            stored=morning(3) + timedelta(hours=1),
        )

        (again,) = issue(db_session, 2, now=morning(3) + timedelta(hours=2))

        assert again is first
        assert again.subject == subject
        assert again.finalized_at == morning(3)
        assert count(db_session, Digest) == 1
        assert count(db_session, Delivery) == 2

    def test_rules_are_issued_per_period(self, db_session: Session) -> None:
        rule(db_session)
        weekly = rule(db_session, name="Weekly", period=DigestPeriod.WEEKLY)

        (digest,) = issue(db_session, 2, period=DigestPeriod.WEEKLY)

        assert digest.recipient_rule_id == weekly.id
        assert (digest.period_start, digest.period_end) == (at(2, 0), at(9, 0))
        assert isinstance(load_content(digest), WeeklyDigestContent)

    def test_disabled_and_filtered_rules_are_skipped(self, db_session: Session) -> None:
        rule(db_session, enabled=False)
        wanted = rule(db_session, name="Wanted")
        rule(db_session, name="Other")

        digests = issue(db_session, 2, rule_ids=[wanted.id])

        assert [d.recipient_rule_id for d in digests] == [wanted.id]

    def test_empty_digest_skipped_by_its_rule_counts_as_sent(self, db_session: Session) -> None:
        skipping = rule(db_session, skip_if_empty=True)
        sending = rule(db_session, name="Always")

        quiet, empty = issue(db_session, 2)

        assert quiet.recipient_rule_id == skipping.id
        assert quiet.status == DigestStatus.SENT
        assert quiet.sent_at == quiet.finalized_at == morning(3)
        assert quiet.deliveries == []
        assert quiet.subject == "Daily email digest 2026-11-02: 0 conversations"
        assert empty.recipient_rule_id == sending.id
        assert empty.status == DigestStatus.FINALIZED
        assert len(empty.deliveries) == 2


@pytest.mark.usefixtures("groups")
class TestFrozen:
    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("subject", "Changed"),
            ("body_html", "<p>changed</p>"),
            ("content", {}),
            ("rule_snapshot", {}),
            ("language", "zh-CN"),
            ("finalized_at", datetime(2026, 11, 4, tzinfo=UTC)),
            ("revision", 2),
            ("effective_config_id", -1),
            ("effective_config_hash", "0" * 64),
            ("status", DigestStatus.DRAFT),
        ],
    )
    def test_finalized_digest_cannot_change(
        self, db_session: Session, field: str, value: Any
    ) -> None:
        rule(db_session)
        (digest,) = issue(db_session, 2)

        setattr(digest, field, value)
        with (
            pytest.raises(IntegrityError, match="finalized and cannot change"),
            db_session.begin_nested(),
        ):
            db_session.flush()

    def test_status_and_errors_may_change(self, db_session: Session) -> None:
        rule(db_session)
        (digest,) = issue(db_session, 2)

        digest.status = DigestStatus.FAILED
        digest.error_code = DELIVERY_FAILED
        db_session.flush()

        digest.status = DigestStatus.SENT
        digest.sent_at = morning(3)
        db_session.flush()

    def test_drafts_may_change(self, db_session: Session) -> None:
        found = rule(db_session)
        draft = Digest(
            recipient_rule_id=found.id,
            period=DigestPeriod.DAILY,
            period_start=at(2, 0),
            period_end=at(3, 0),
            language="en",
        )
        db_session.add(draft)
        db_session.flush()

        draft.subject = "Work in progress"
        db_session.flush()

    def test_finalized_needs_its_content(self, db_session: Session) -> None:
        found = rule(db_session)
        db_session.add(
            Digest(
                recipient_rule_id=found.id,
                period=DigestPeriod.DAILY,
                period_start=at(2, 0),
                period_end=at(3, 0),
                language="en",
                status=DigestStatus.FINALIZED,
                finalized_at=morning(3),
            )
        )

        with (
            pytest.raises(IntegrityError, match="finalized_is_complete"),
            db_session.begin_nested(),
        ):
            db_session.flush()

    def test_sent_needs_its_time(self, db_session: Session) -> None:
        rule(db_session)
        (digest,) = issue(db_session, 2)
        delivery = digest.deliveries[0]

        delivery.status = DeliveryStatus.SENT
        with pytest.raises(IntegrityError, match="sent_has_time"), db_session.begin_nested():
            db_session.flush()


@pytest.mark.usefixtures("groups")
class TestSend:
    def test_delivers_to_every_recipient(
        self, db_session: Session, factory: sessionmaker[Session]
    ) -> None:
        rule(db_session)
        mail(db_session, msg("<q@x>", at(2, 9), subject="Quote"))
        (digest,) = issue(db_session, 2)
        sender = Memory()
        now = datetime(2026, 11, 3, 0, 1, tzinfo=UTC)

        assert send(factory, sender, now) == {digest.id: DigestStatus.SENT}

        assert sorted(e.recipient for e in sender.sent) == [ALICE, BOB]
        email = sender.sent[0]
        assert email.reference == f"digest-{digest.id}-r1"
        assert email.sender == SENDER
        assert (email.subject, email.html, email.text) == (
            digest.subject,
            digest.body_html,
            digest.body_text,
        )
        for d in deliveries(db_session, digest).values():
            assert d.status == DeliveryStatus.SENT
            assert d.attempts == 1
            assert d.sent_at == now
            assert d.provider_message_id and d.provider_message_id.startswith("memory-")
        db_session.refresh(digest)
        assert (digest.status, digest.sent_at) == (DigestStatus.SENT, now)

    def test_sending_again_sends_nothing(
        self, db_session: Session, factory: sessionmaker[Session]
    ) -> None:
        rule(db_session)
        issue(db_session, 2)
        send(factory, Memory())
        sender = Memory()

        assert send(factory, sender) == {}
        issue(db_session, 2)
        assert send(factory, sender) == {}
        assert sender.sent == []

    def test_failed_delivery_is_retried_on_the_same_row_after_a_delay(
        self, db_session: Session, factory: sessionmaker[Session]
    ) -> None:
        rule(db_session)
        (digest,) = issue(db_session, 2)
        sender = failing(ALICE, SendError("outbox_write_failed", "disk full"))

        assert send(factory, sender) == {digest.id: DigestStatus.FINALIZED}
        alice = deliveries(db_session, digest)[ALICE]
        assert (alice.status, alice.attempts) == (DeliveryStatus.FAILED, 1)
        assert (alice.error_code, alice.error_detail) == ("outbox_write_failed", "disk full")
        assert deliveries(db_session, digest)[BOB].status == DeliveryStatus.SENT

        assert send(factory, sender) == {digest.id: DigestStatus.FINALIZED}
        assert deliveries(db_session, digest)[ALICE].attempts == 1  # not due yet

        assert send(factory, sender, later(1)) == {digest.id: DigestStatus.SENT}
        alice = deliveries(db_session, digest)[ALICE]
        assert (alice.status, alice.attempts, alice.error_code) == (DeliveryStatus.SENT, 2, None)
        assert [e.recipient for e in sender.sent] == [BOB, ALICE]
        assert count(db_session, Delivery) == 2

    def test_retries_run_out(self, db_session: Session, factory: sessionmaker[Session]) -> None:
        rule(db_session, recipients=[ALICE])
        (digest,) = issue(db_session, 2)
        sender = failing(ALICE, *(SendError("busy") for _ in range(MAX_ATTEMPTS + 1)))

        statuses = [send(factory, sender, later(n)).get(digest.id) for n in range(MAX_ATTEMPTS)]

        assert statuses == [DigestStatus.FINALIZED] * (MAX_ATTEMPTS - 1) + [DigestStatus.FAILED]
        assert deliveries(db_session, digest)[ALICE].attempts == MAX_ATTEMPTS
        db_session.refresh(digest)
        assert digest.error_code == DELIVERY_FAILED
        assert send(factory, sender, later(9)) == {}

    def test_permanent_errors_are_not_retried(
        self, db_session: Session, factory: sessionmaker[Session]
    ) -> None:
        rule(db_session)
        (digest,) = issue(db_session, 2)
        sender = failing(ALICE, SendError("rejected", retryable=False))

        assert send(factory, sender) == {digest.id: DigestStatus.FAILED}

        found = deliveries(db_session, digest)
        assert (found[ALICE].status, found[ALICE].attempts) == (DeliveryStatus.FAILED, MAX_ATTEMPTS)
        assert found[BOB].status == DeliveryStatus.SENT

    def test_unexpected_errors_are_recorded_and_retried(
        self, db_session: Session, factory: sessionmaker[Session]
    ) -> None:
        rule(db_session, recipients=[ALICE])
        (digest,) = issue(db_session, 2)

        send(factory, failing(ALICE, RuntimeError("boom")))

        alice = deliveries(db_session, digest)[ALICE]
        assert (alice.error_code, alice.error_detail) == (UNEXPECTED_ERROR, "RuntimeError")
        assert alice.attempts == 1

    def test_invalid_stored_recipient_fails_permanently(
        self, db_session: Session, factory: sessionmaker[Session]
    ) -> None:
        rule(db_session, recipients=["not-an-address"])
        (digest,) = issue(db_session, 2)

        assert send(factory, Memory()) == {digest.id: DigestStatus.FAILED}
        assert deliveries(db_session, digest)["not-an-address"].error_code == INVALID_RECIPIENT

    def test_writes_the_outbox(
        self, db_session: Session, factory: sessionmaker[Session], tmp_path: Path
    ) -> None:
        rule(db_session, recipients=[ALICE])
        (digest,) = issue(db_session, 2)

        send_digest(factory, digest.id, FileOutbox(tmp_path), sender_address=SENDER)

        eml = tmp_path / f"digest-{digest.id}-r1--{ALICE}.eml"
        assert deliveries(db_session, digest)[ALICE].provider_message_id == eml.resolve().as_posix()
        assert eml.with_suffix(".html").read_text(encoding="utf-8") == digest.body_html

    def test_retry_delays_grow(self) -> None:
        assert [retry_delay(n) for n in (1, 2, 3)] == [
            timedelta(minutes=2),
            timedelta(minutes=4),
            timedelta(minutes=8),
        ]


@pytest.mark.usefixtures("groups")
class TestRevision:
    def test_new_revision_sends_the_period_again(
        self, db_session: Session, factory: sessionmaker[Session]
    ) -> None:
        found = rule(db_session)
        mail(db_session, msg("<q@x>", at(2, 9), subject="Quote"))
        (first,) = issue(db_session, 2)
        send(factory, Memory())
        mail(db_session, msg("<d@x>", at(2, 10), subject="Demo"), stored=at(3, 9))

        draft = new_revision(db_session, first)
        (second,) = issue(db_session, 2, now=at(3, 10), rule_ids=[found.id])
        sender = Memory()
        send(factory, sender)

        assert second is draft
        db_session.refresh(second)
        assert (second.revision, second.status) == (2, DigestStatus.SENT)
        assert second.finalized_at == at(3, 10)
        assert sorted(i.subject or "" for i in load_content(second).items) == ["Demo", "Quote"]
        assert {e.reference for e in sender.sent} == {f"digest-{second.id}-r2"}
        db_session.refresh(first)
        assert [i.subject for i in load_content(first).items] == ["Quote"]
        assert count(db_session, Delivery) == 4

    def test_only_from_the_latest_finalized_revision(self, db_session: Session) -> None:
        rule(db_session)
        (first,) = issue(db_session, 2)
        draft = new_revision(db_session, first)

        with pytest.raises(ValueError, match="draft"):
            new_revision(db_session, draft)
        with pytest.raises(ValueError, match="not the latest"):
            new_revision(db_session, first)


@pytest.mark.usefixtures("groups")
class TestLate:
    def late(self, digest: Digest) -> list[str]:
        return [i.subject or "" for i in load_content(digest).late]

    def test_mail_synced_after_its_digest_goes_into_the_next_one(self, db_session: Session) -> None:
        rule(db_session)
        mail(db_session, msg("<q@x>", at(2, 9), subject="Quote"))
        issue(db_session, 2)
        mail(db_session, msg("<l@x>", at(2, 20), subject="Late quote"), stored=at(3, 9))
        mail(db_session, msg("<t@x>", at(3, 10), subject="Today"))

        (digest,) = issue(db_session, 3)
        content = load_content(digest)

        assert isinstance(content, DailyDigestContent)
        assert self.late(digest) == ["Late quote"]
        assert content.late[0].last_customer_message_at == at(2, 20)
        assert [i.subject for i in content.items] == ["Today"]
        assert content.total == 1
        assert "Late additions (1)" in (digest.body_text or "")
        assert "2026-11-02 20:00" in (digest.body_text or "")

    def test_late_mail_is_reported_once(self, db_session: Session) -> None:
        rule(db_session)
        issue(db_session, 2)
        mail(db_session, msg("<l@x>", at(2, 20), subject="Late quote"), stored=at(3, 9))
        issue(db_session, 3)

        (digest,) = issue(db_session, 4)

        assert self.late(digest) == []

    def test_mail_listed_in_time_is_not_late(self, db_session: Session) -> None:
        rule(db_session)
        mail(db_session, msg("<q@x>", at(2, 9), subject="Quote"), stored=at(2, 9))
        issue(db_session, 2)

        (digest,) = issue(db_session, 3)

        assert self.late(digest) == []

    def test_periods_without_a_digest_have_no_late_mail(self, db_session: Session) -> None:
        """History older than the first issue is not reported as late."""
        rule(db_session)
        issue(db_session, 2)
        mail(db_session, msg("<old@x>", at(1, 9), subject="Old"), stored=at(3, 9))

        (digest,) = issue(db_session, 3)

        assert self.late(digest) == []

    def test_first_issue_has_no_late_mail(self, db_session: Session) -> None:
        rule(db_session)
        mail(db_session, msg("<old@x>", at(1, 9), subject="Old"), stored=at(3, 9))

        (digest,) = issue(db_session, 3)

        assert self.late(digest) == []

    def test_late_mail_follows_the_rule_scope(self, db_session: Session) -> None:
        sales_id = db_session.scalar(select(MailGroup.id).where(MailGroup.address == SALES))
        rule(db_session, mail_group_id=sales_id)
        issue(db_session, 2)
        mail(
            db_session,
            msg("<s@x>", at(2, 20), subject="Sales late"),
            msg("<o@x>", at(2, 21), subject="Support late", to_addresses=[SUPPORT]),
            stored=at(3, 9),
        )

        (digest,) = issue(db_session, 3)

        assert self.late(digest) == ["Sales late"]

    def test_late_mail_alone_is_not_empty(self, db_session: Session) -> None:
        rule(db_session, skip_if_empty=True, recipients=[ALICE])
        issue(db_session, 2)
        mail(db_session, msg("<l@x>", at(2, 20), subject="Late quote"), stored=at(3, 9))

        (digest,) = issue(db_session, 3)

        assert digest.status == DigestStatus.FINALIZED
        assert len(digest.deliveries) == 1

    def test_weekly(self, db_session: Session) -> None:
        rule(db_session, period=DigestPeriod.WEEKLY)
        issue(db_session, 2, period=DigestPeriod.WEEKLY)
        mail(db_session, msg("<l@x>", at(6, 20), subject="Late quote"), stored=at(9, 9))

        (digest,) = issue(db_session, 9, period=DigestPeriod.WEEKLY)

        assert self.late(digest) == ["Late quote"]
        assert "2026-11-06 20:00" in (digest.body_text or "")
