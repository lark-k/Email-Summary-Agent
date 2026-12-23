from collections import Counter
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.digest.daily import DailyDigestContent, build_daily_digest
from app.digest.periods import business_date, daily_window, previous_business_day
from app.models import Category, Customer, MailGroup, PriorityRule, Thread
from app.models.enums import CategoryCode, Priority, ThreadStatus
from app.pipeline.priority import BoostRules, prioritize_threads
from tests.test_classify import VALID, Recorder, all_threads, prepare, quote
from tests.test_classify import run as classify
from tests.test_pipeline import MANIFEST, synthetic_factory, thread_keys
from tests.test_pipeline import run as run_samples
from tests.test_threads import SHANGHAI, at, internal, msg, reply

TZ = ZoneInfo("Asia/Shanghai")
DAY = date(2026, 11, 2)


def finish(session: Session, *answers: dict) -> None:
    """Classify and prioritize every thread, answering in thread order."""
    classify(session, Recorder(*answers))
    prioritize_threads(session, all_threads(session), rules=BoostRules())


def digest(session: Session, day: date = DAY) -> DailyDigestContent:
    return build_daily_digest(session, day, tz=TZ)


def set_default(session: Session, code: str, priority: Priority) -> None:
    rule = session.scalar(select(PriorityRule).join(Category).where(Category.code == code))
    assert rule is not None
    rule.priority = priority


def answer(category: str, **fields: object) -> dict:
    return VALID | {"category": category} | fields


class TestPeriods:
    def test_daily_window_is_the_local_day_in_utc(self) -> None:
        assert daily_window(date(2026, 11, 5), TZ) == (
            datetime(2026, 11, 4, 16, tzinfo=UTC),
            datetime(2026, 11, 5, 16, tzinfo=UTC),
        )

    @pytest.mark.parametrize(
        ("now", "covered"),
        [
            (datetime(2026, 11, 6, 0, 0, tzinfo=UTC), date(2026, 11, 5)),  # 08:00 local
            (datetime(2026, 11, 5, 16, 0, tzinfo=UTC), date(2026, 11, 5)),  # local midnight
            (datetime(2026, 11, 5, 15, 59, tzinfo=UTC), date(2026, 11, 4)),
        ],
    )
    def test_previous_business_day(self, now: datetime, covered: date) -> None:
        assert previous_business_day(now, TZ) == covered

    def test_business_date(self) -> None:
        assert business_date(datetime(2026, 11, 5, 16, 0, tzinfo=UTC), TZ) == date(2026, 11, 6)


class TestWindow:
    def test_half_open_local_day(self, db_session: Session) -> None:
        prepare(
            db_session,
            msg("<a@x>", datetime(2026, 11, 1, 23, 59, tzinfo=SHANGHAI), subject="Before"),
            msg("<b@x>", datetime(2026, 11, 2, 0, 0, tzinfo=SHANGHAI), subject="Start"),
            msg("<c@x>", datetime(2026, 11, 2, 23, 59, tzinfo=SHANGHAI), subject="Last"),
            msg("<d@x>", datetime(2026, 11, 3, 0, 0, tzinfo=SHANGHAI), subject="Next day"),
        )
        finish(db_session)

        content = digest(db_session)

        assert sorted(i.subject or "" for i in content.items) == ["Last", "Start"]
        assert content.total == 2
        assert content.period_start == datetime(2026, 11, 1, 16, tzinfo=UTC)
        assert content.timezone == "Asia/Shanghai"

    def test_a_thread_is_listed_on_every_day_with_customer_mail(self, db_session: Session) -> None:
        prepare(db_session, quote(), reply("<f@x>", at(3, 9), "<q@x>", body_text="Any news?"))
        finish(db_session)

        assert [i.subject for i in digest(db_session).items] == ["Quote request"]
        (item,) = digest(db_session, date(2026, 11, 3)).items
        assert item.last_customer_message_at == at(3, 9)

    def test_internal_mail_alone_does_not_list_a_thread(self, db_session: Session) -> None:
        prepare(db_session, quote(), internal("<r@example.com>", at(3, 9), "<q@x>"))
        finish(db_session)

        assert digest(db_session, date(2026, 11, 3)).items == []
        (item,) = digest(db_session).items
        assert item.status is ThreadStatus.REPLIED

    def test_excluded_mail_is_counted_not_listed(self, db_session: Session) -> None:
        prepare(
            db_session,
            quote(),
            msg("<o@x>", at(2, 11), subject="Automatic reply: away"),
            msg("<o2@x>", at(3, 11), subject="Out of office"),
            msg("<b@x>", at(2, 12), from_address="mailer-daemon@customer.example"),
        )
        finish(db_session)

        content = digest(db_session)

        assert [i.subject for i in content.items] == ["Quote request"]
        assert (content.excluded.marketing, content.excluded.system_notifications) == (0, 2)


class TestOrder:
    def test_priority_then_category_then_latest_mail(self, db_session: Session) -> None:
        prepare(
            db_session,
            msg("<d1@x>", at(2, 9), subject="Demo A"),
            msg("<q1@x>", at(2, 10), subject="Quote A"),
            msg("<d2@x>", at(2, 11), subject="Demo B"),
            msg("<s1@x>", at(2, 12), subject="Desktop crash"),
            msg("<q2@x>", at(2, 13), subject="Quote B"),
        )
        set_default(db_session, "quote_new", Priority.HIGH)
        set_default(db_session, "tech_support_others_desktop", Priority.LOW)
        finish(
            db_session,
            answer("demo"),
            answer("quote_new"),
            answer("demo"),
            answer("tech_support_others_desktop"),
            answer("quote_new"),
        )

        content = digest(db_session)

        layout = [
            (s.priority, c.category, [i.subject for i in c.items])
            for s in content.sections
            for c in s.categories
        ]
        assert layout == [
            (Priority.HIGH, CategoryCode.QUOTE_NEW, ["Quote B", "Quote A"]),
            (Priority.MEDIUM, CategoryCode.DEMO, ["Demo B", "Demo A"]),
            (Priority.LOW, CategoryCode.TECH_SUPPORT_OTHERS_DESKTOP, ["Desktop crash"]),
        ]
        assert content.sections[0].categories[0].name == "Quote( New)"

    def test_categories_follow_sort_order_and_ties_use_the_thread_id(
        self, db_session: Session
    ) -> None:
        prepare(
            db_session,
            msg("<i1@x>", at(2, 9), subject="Inquiry A", body_text="Product question"),
            msg("<i2@x>", at(2, 9), subject="Inquiry B", body_text="Another question"),
            msg("<t1@x>", at(2, 10), subject="Reset"),
        )
        finish(db_session, answer("inquiry"), answer("inquiry"), answer("tech_support_reset"))

        (section,) = digest(db_session).sections
        assert [c.category for c in section.categories] == [
            CategoryCode.TECH_SUPPORT_RESET,
            CategoryCode.INQUIRY,
        ]
        items = section.categories[1].items
        assert [i.thread_id for i in items] == sorted(i.thread_id for i in items)

    def test_same_input_same_content(self, db_session: Session) -> None:
        prepare(db_session, quote(), msg("<d@x>", at(2, 11), subject="Demo please"))
        finish(db_session)

        assert digest(db_session) == digest(db_session)


class TestItems:
    def test_fields(self, db_session: Session) -> None:
        db_session.add_all(
            [
                MailGroup(address="sales@example.com", name="Sales"),
                MailGroup(address="billing@example.com", name="Billing"),
            ]
        )
        db_session.flush()
        prepare(
            db_session,
            quote(),
            reply("<f@x>", at(2, 12), "<q@x>", to_addresses=["billing@example.com"]),
        )
        finish(db_session, answer("quote_new", customer="Contoso", summary_zh="询价。"))

        (item,) = digest(db_session).items

        assert item.customer == "Contoso"
        assert item.ask == "A quote"
        assert item.key_customer is False
        assert (item.summary_en, item.summary_zh) == (VALID["summary_en"], "询价。")
        assert item.status is ThreadStatus.NEW
        assert [(g.address, g.name) for g in item.groups] == [
            ("billing@example.com", "Billing"),
            ("sales@example.com", "Sales"),
        ]
        assert item.last_customer_message_at == at(2, 12)
        assert not item.pending

    def test_ask_and_key_customer(self, db_session: Session) -> None:
        key = Customer(name="Northwind", name_key="northwind", key_customer=True)
        plain = Customer(name="Contoso", name_key="contoso")
        db_session.add_all([key, plain])
        db_session.flush()
        prepare(
            db_session,
            msg("<key@x>", at(2, 10), subject="Key mail"),
            msg("<plain@x>", at(2, 11), subject="Plain mail"),
        )
        finish(db_session, answer("quote_new"), answer("inquiry"))
        threads = {thread.subject: thread for thread in db_session.scalars(select(Thread))}
        threads["Key mail"].customer_id = key.id
        threads["Key mail"].classification.ask = "Need a price"
        threads["Plain mail"].customer_id = plain.id
        threads["Plain mail"].classification.ask = "   "
        db_session.flush()

        by_subject = {item.subject: item for item in digest(db_session).items}

        assert by_subject["Key mail"].ask == "Need a price"
        assert by_subject["Key mail"].key_customer is True
        assert by_subject["Plain mail"].ask is None
        assert by_subject["Plain mail"].key_customer is False

    def test_customer_falls_back_to_the_sender(self, db_session: Session) -> None:
        prepare(db_session, quote(from_name="Mark Ellis"))
        finish(db_session, answer("quote_new", customer=None))

        (item,) = digest(db_session).items
        assert item.customer == "Mark Ellis"
        assert item.groups == ()

    def test_unclassified_threads_are_listed_as_pending(self, db_session: Session) -> None:
        prepare(db_session, quote())

        content = digest(db_session)

        (item,) = content.items
        assert (item.category, item.priority, item.pending) == (
            CategoryCode.UNCLASSIFIED,
            Priority.MEDIUM,
            True,
        )
        assert item.customer == "buyer@customer.example"
        assert item.summary_en is None


class TestTotals:
    def test_every_category_is_counted(self, db_session: Session) -> None:
        prepare(
            db_session,
            msg("<d1@x>", at(2, 9), subject="Demo A"),
            msg("<d2@x>", at(2, 10), subject="Demo B"),
            quote(),
        )
        finish(db_session)

        content = digest(db_session)

        assert [c.category for c in content.category_counts] == list(CategoryCode)
        counts = {c.category: c.count for c in content.category_counts}
        assert counts[CategoryCode.DEMO] == 2
        assert counts[CategoryCode.QUOTE_NEW] == 1
        assert sum(counts.values()) == content.total == 3

    def test_empty_day(self, db_session: Session) -> None:
        content = digest(db_session)

        assert (content.sections, content.total) == ((), 0)
        assert all(c.count == 0 for c in content.category_counts)
        assert (content.excluded.marketing, content.excluded.system_notifications) == (0, 0)

    def test_content_round_trips_through_json(self, db_session: Session) -> None:
        prepare(db_session, quote())
        finish(db_session)
        content = digest(db_session)

        stored = content.model_dump(mode="json")

        assert stored["business_date"] == "2026-11-02"
        assert stored["sections"][0]["priority"] == "medium"
        assert DailyDigestContent.model_validate(stored) == content


class TestSyntheticSamples:
    def test_threads_and_exclusions_match_the_manifest(self, db_session: Session) -> None:
        run_samples(synthetic_factory(db_session))
        key_of = {thread_id: key for key, thread_id in thread_keys(db_session).items()}

        days = sorted({e["business_date"] for e in MANIFEST["messages"]})
        assert len(days) > 1
        for day in days:
            content = digest(db_session, date.fromisoformat(day))

            on_day = [e for e in MANIFEST["messages"] if e["business_date"] == day]
            expected = {
                e["thread"]
                for e in on_day
                if e["sender_kind"] == "customer" and e["filter"] == "keep"
            }
            assert {key_of[i.thread_id] for i in content.items} == expected, day
            assert content.total == len(expected), day
            for item in content.items:
                category = MANIFEST["threads"][key_of[item.thread_id]]["category"]
                assert (item.category, item.pending) == (category, False), day
            excluded = Counter(e["filter"] for e in on_day)
            assert content.excluded.marketing == excluded["marketing"], day
            assert content.excluded.system_notifications == excluded["system_notification"], day
