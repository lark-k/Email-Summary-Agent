from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.digest.content import DigestScope
from app.digest.periods import previous_week_start, weekly_window
from app.digest.rules import weekly_rule_digests
from app.digest.weekly import WeeklyDigestContent, build_weekly_digest
from app.models import Category, MailGroup, RecipientRule, Thread
from app.models.enums import CategoryCode, DigestPeriod, Priority, ThreadStatus
from app.pipeline.threads import claim_thread
from tests.test_classify import prepare
from tests.test_digest_daily import finish, set_default
from tests.test_pipeline import MANIFEST, synthetic_factory
from tests.test_pipeline import run as run_samples
from tests.test_threads import COMPANY_DOMAINS, SHANGHAI, at, internal, msg, reply

TZ = ZoneInfo("Asia/Shanghai")
WEEK = date(2026, 11, 2)  # Monday


def local(month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=SHANGHAI)


def weekly(session: Session, week: date = WEEK, **scope: int | None) -> WeeklyDigestContent:
    return build_weekly_digest(session, week, tz=TZ, scope=DigestScope(**scope))


def counts(content: WeeklyDigestContent) -> dict[CategoryCode, tuple[int, int]]:
    return {
        c.category: (c.count, c.previous) for c in content.category_counts if c.count or c.previous
    }


def thread_id(session: Session, subject: str) -> int:
    found = session.scalar(select(Thread.id).where(Thread.subject == subject))
    assert found is not None
    return found


class TestPeriods:
    def test_weekly_window(self) -> None:
        assert weekly_window(WEEK, TZ) == (
            datetime(2026, 11, 1, 16, tzinfo=UTC),
            datetime(2026, 11, 8, 16, tzinfo=UTC),
        )

    def test_a_week_starts_on_monday(self) -> None:
        with pytest.raises(ValueError, match="Monday"):
            weekly_window(date(2026, 11, 3), TZ)

    @pytest.mark.parametrize(
        ("now", "covered"),
        [
            (local(11, 9, 8), date(2026, 11, 2)),
            (local(11, 9, 0), date(2026, 11, 2)),
            (local(11, 8, 23, 59), date(2026, 10, 26)),
            (local(11, 15, 23), date(2026, 11, 2)),
        ],
    )
    def test_previous_week_start(self, now: datetime, covered: date) -> None:
        assert previous_week_start(now.astimezone(UTC), TZ) == covered


class TestCounts:
    def test_categories_against_the_week_before(self, db_session: Session) -> None:
        prepare(
            db_session,
            msg("<p1@x>", local(10, 27, 9), subject="Quote request"),
            msg("<p2@x>", local(11, 1, 23, 59), subject="Demo please"),
            msg("<w1@x>", local(11, 2, 0), subject="Demo for us"),
            msg("<w2@x>", local(11, 5, 9), subject="Quote for 10 seats"),
            msg("<w3@x>", local(11, 8, 23, 59), subject="Demo next week"),
            msg("<n1@x>", local(11, 9, 0), subject="Demo later"),
        )
        finish(db_session)

        content = weekly(db_session)

        assert counts(content) == {CategoryCode.QUOTE_NEW: (1, 1), CategoryCode.DEMO: (2, 1)}
        assert (content.total, content.previous_total) == (3, 2)
        assert [c.category for c in content.category_counts] == list(CategoryCode)
        demo = next(c for c in content.category_counts if c.category is CategoryCode.DEMO)
        assert demo.change == 1
        assert (content.week_start, content.week_end) == (WEEK, date(2026, 11, 8))

    def test_a_thread_with_mail_in_both_weeks_counts_in_both(self, db_session: Session) -> None:
        prepare(
            db_session,
            msg("<q@x>", local(10, 30, 9), subject="Quote request"),
            reply("<f@x>", local(11, 3, 9), "<q@x>", body_text="Any news?"),
        )
        finish(db_session)

        assert counts(weekly(db_session)) == {CategoryCode.QUOTE_NEW: (1, 1)}

    def test_excluded_mail_is_counted(self, db_session: Session) -> None:
        prepare(
            db_session,
            msg("<a@x>", at(3, 9), subject="Automatic reply: away"),
            msg("<b@x>", local(10, 30, 9), subject="Out of office"),
        )

        content = weekly(db_session)

        assert content.excluded.system_notifications == 1
        assert content.total == 0


class TestUnrepliedHigh:
    def test_high_priority_threads_still_waiting(self, db_session: Session) -> None:
        set_default(db_session, "quote_new", Priority.HIGH)
        prepare(
            db_session,
            msg("<old@x>", local(10, 20, 9), subject="Quote old"),
            msg("<new@x>", at(3, 9), subject="Quote new"),
            msg("<rep@x>", at(3, 10), subject="Quote replied"),
            internal("<r1@example.com>", at(3, 11), "<rep@x>"),
            msg("<reo@x>", local(10, 28, 9), subject="Quote reopened"),
            internal("<r2@example.com>", local(10, 29, 9), "<reo@x>"),
            reply("<reo2@x>", at(4, 9), "<reo@x>", body_text="Still need it"),
            msg("<cl@x>", at(5, 9), subject="Quote claimed"),
            msg("<med@x>", at(5, 10), subject="Demo please"),
            msg("<late@x>", local(11, 9, 9), subject="Quote after the week"),
        )
        finish(db_session)
        claimed = db_session.get_one(Thread, thread_id(db_session, "Quote claimed"))
        claim_thread(db_session, claimed, company_domains=COMPANY_DOMAINS, at=at(5, 12))

        content = weekly(db_session)

        listed = [(i.subject, i.status) for i in content.unreplied_high]
        assert listed == [
            ("Quote claimed", ThreadStatus.IN_PROGRESS),
            ("Quote reopened", ThreadStatus.REOPENED),
            ("Quote new", ThreadStatus.NEW),
            ("Quote old", ThreadStatus.NEW),
        ]
        assert all(i.priority is Priority.HIGH for i in content.unreplied_high)
        reopened = content.unreplied_high[1]
        assert reopened.last_customer_message_at == at(4, 9)

    def test_later_customer_mail_does_not_drop_a_thread(self, db_session: Session) -> None:
        set_default(db_session, "quote_new", Priority.HIGH)
        prepare(
            db_session,
            msg("<q@x>", at(3, 9), subject="Quote request"),
            reply("<f@x>", local(11, 9, 7), "<q@x>", body_text="Any news?"),
        )
        finish(db_session)

        (item,) = weekly(db_session).unreplied_high
        assert item.last_customer_message_at == at(3, 9)

    def test_manual_priority_counts(self, db_session: Session) -> None:
        prepare(db_session, msg("<d@x>", at(3, 9), subject="Demo please"))
        finish(db_session)
        row = db_session.get_one(Thread, thread_id(db_session, "Demo please")).classification
        assert row is not None
        row.priority, row.locked_fields = Priority.HIGH, ["priority"]
        db_session.flush()

        assert [i.subject for i in weekly(db_session).unreplied_high] == ["Demo please"]


class TestScope:
    def test_group_and_category(self, db_session: Session) -> None:
        sales = MailGroup(address="sales@example.com", name="Sales")
        support = MailGroup(address="support@example.com", name="Support")
        db_session.add_all([sales, support])
        db_session.flush()
        set_default(db_session, "quote_new", Priority.HIGH)
        prepare(
            db_session,
            msg("<q@x>", at(3, 9), subject="Quote request", to_addresses=[sales.address]),
            msg("<d@x>", at(3, 10), subject="Demo please", to_addresses=[support.address]),
            msg("<d2@x>", local(10, 28, 9), subject="Demo again", to_addresses=[sales.address]),
        )
        finish(db_session)

        by_sales = weekly(db_session, mail_group_id=sales.id)
        by_support = weekly(db_session, mail_group_id=support.id)
        demo_id = db_session.scalar(select(Category.id).where(Category.code == "demo"))
        by_demo = weekly(db_session, category_id=demo_id)

        assert counts(by_sales) == {CategoryCode.QUOTE_NEW: (1, 0), CategoryCode.DEMO: (0, 1)}
        assert [i.subject for i in by_sales.unreplied_high] == ["Quote request"]
        assert counts(by_support) == {CategoryCode.DEMO: (1, 0)}
        assert by_support.unreplied_high == ()
        assert counts(by_demo) == {CategoryCode.DEMO: (1, 1)}
        assert by_demo.unreplied_high == ()
        assert by_sales.scope.group is not None and by_sales.scope.group.name == "Sales"


class TestEmpty:
    def test_backlog_alone_is_content(self, db_session: Session) -> None:
        set_default(db_session, "quote_new", Priority.HIGH)
        prepare(db_session, msg("<q@x>", local(10, 20, 9), subject="Quote request"))
        finish(db_session)

        content = weekly(db_session)

        assert content.total == 0
        assert not content.is_empty

    def test_nothing(self, db_session: Session) -> None:
        content = weekly(db_session)
        assert content.is_empty
        assert (content.total, content.previous_total, content.unreplied_high) == (0, 0, ())

    def test_content_round_trips_through_json(self, db_session: Session) -> None:
        prepare(db_session, msg("<q@x>", at(3, 9), subject="Quote request"))
        finish(db_session)
        content = weekly(db_session)

        stored = content.model_dump(mode="json")

        assert stored["week_start"] == "2026-11-02"
        assert WeeklyDigestContent.model_validate(stored) == content


class TestRuleDigests:
    def test_only_weekly_rules(self, db_session: Session) -> None:
        set_default(db_session, "quote_new", Priority.HIGH)
        prepare(db_session, msg("<q@x>", local(10, 20, 9), subject="Quote request"))
        finish(db_session)
        rules = [
            RecipientRule(name=name, period=period, recipients=["boss@example.com"], **extra)
            for name, period, extra in [
                ("Daily", DigestPeriod.DAILY, {}),
                ("Weekly", DigestPeriod.WEEKLY, {"skip_if_empty": True}),
                ("Weekly demo", DigestPeriod.WEEKLY, {"skip_if_empty": True}),
            ]
        ]
        demo_id = db_session.scalar(select(Category.id).where(Category.code == "demo"))
        rules[2].category_id = demo_id
        db_session.add_all(rules)
        db_session.flush()

        digests = weekly_rule_digests(db_session, WEEK, tz=TZ)

        assert [d.rule_id for d in digests] == [rules[1].id, rules[2].id]
        assert [d.send for d in digests] == [True, False]
        assert isinstance(digests[0].content, WeeklyDigestContent)
        assert digests[0].snapshot["period"] == "weekly"


def test_synthetic_samples_match_the_manifest(db_session: Session) -> None:
    run_samples(synthetic_factory(db_session))

    content = weekly(db_session)

    in_week = {
        e["thread"]
        for e in MANIFEST["messages"]
        if e["sender_kind"] == "customer"
        and e["filter"] == "keep"
        and WEEK <= date.fromisoformat(e["business_date"]) <= date(2026, 11, 8)
    }
    assert in_week
    expected: dict[CategoryCode, tuple[int, int]] = {}
    for key in in_week:
        code = CategoryCode(MANIFEST["threads"][key]["category"])
        expected[code] = (expected.get(code, (0, 0))[0] + 1, 0)
    assert counts(content) == expected
    assert content.total == len(in_week)
    assert content.unreplied_high == ()
