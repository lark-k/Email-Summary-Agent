from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.delivery import FileOutbox
from app.digest.content import DigestScope
from app.digest.daily import DailyDigestContent, build_daily_digest
from app.digest.issue import send_digest
from app.digest.rules import daily_rule_digests, weekly_rule_digests
from app.models import Category, Customer, MailGroup, RecipientRule, Thread
from app.models.enums import CategoryCode, DigestLanguage, DigestPeriod, DigestStatus
from tests.api_utils import sign_in
from tests.test_classify import VALID, prepare
from tests.test_digest_daily import finish
from tests.test_digest_issue import SENDER, issue
from tests.test_threads import at, msg, reply

TZ = ZoneInfo("Asia/Shanghai")
DAY = date(2026, 11, 2)
SALES = "sales@example.com"
SUPPORT = "support@example.com"


def answer(category: str) -> dict[str, Any]:
    return VALID | {"category": category}


@pytest.fixture
def groups(db_session: Session) -> dict[str, MailGroup]:
    found = {
        SALES: MailGroup(address=SALES, name="Sales"),
        SUPPORT: MailGroup(address=SUPPORT, name="Support"),
    }
    db_session.add_all(found.values())
    db_session.flush()
    return found


@pytest.fixture
def mail(db_session: Session, groups: dict[str, MailGroup]) -> None:
    """Quote to sales, demo to support, an inquiry in both, a demo to no known group,
    an auto-reply to sales and a bounce to support."""
    prepare(
        db_session,
        msg("<q@x>", at(2, 9), subject="Quote", to_addresses=[SALES]),
        msg("<d@x>", at(2, 10), subject="Demo", to_addresses=[SUPPORT]),
        msg(
            "<i@x>",
            at(2, 11),
            subject="Inquiry",
            to_addresses=[SALES],
            body_text="Product question",
        ),
        reply("<i2@x>", at(2, 12), "<i@x>", subject="Re: Inquiry", to_addresses=[SUPPORT]),
        msg("<u@x>", at(2, 13), subject="Demo elsewhere", to_addresses=["other@partner.example"]),
        msg("<a@x>", at(2, 14), subject="Automatic reply: away", to_addresses=[SALES]),
        msg("<b@x>", at(2, 15), from_address="mailer-daemon@x.example", to_addresses=[SUPPORT]),
    )
    finish(db_session, answer("quote_new"), answer("demo"), answer("inquiry"), answer("demo"))


def category_id(session: Session, code: str) -> int:
    found = session.scalar(select(Category.id).where(Category.code == code))
    assert found is not None
    return found


def subjects(content: DailyDigestContent) -> list[str | None]:
    return sorted(i.subject or "" for i in content.items)


def build(session: Session, **scope: int | None) -> DailyDigestContent:
    return build_daily_digest(session, DAY, tz=TZ, scope=DigestScope(**scope))


@pytest.mark.usefixtures("mail")
class TestScope:
    def test_all(self, db_session: Session) -> None:
        content = build(db_session)

        assert subjects(content) == ["Demo", "Demo elsewhere", "Inquiry", "Quote"]
        assert content.excluded.system_notifications == 2
        assert (content.scope.group, content.scope.category) == (None, None)

    def test_group(self, db_session: Session, groups: dict[str, MailGroup]) -> None:
        content = build(db_session, mail_group_id=groups[SALES].id)

        assert subjects(content) == ["Inquiry", "Quote"]
        assert content.total == 2
        assert content.excluded.system_notifications == 1
        assert content.scope.group is not None
        assert (content.scope.group.address, content.scope.group.name) == (SALES, "Sales")

    def test_a_thread_in_two_groups_shows_once_with_both(
        self, db_session: Session, groups: dict[str, MailGroup]
    ) -> None:
        for address in (SALES, SUPPORT):
            content = build(db_session, mail_group_id=groups[address].id)
            (inquiry,) = [i for i in content.items if i.subject == "Inquiry"]
            assert [g.address for g in inquiry.groups] == [SALES, SUPPORT]

    def test_category(self, db_session: Session) -> None:
        content = build(db_session, category_id=category_id(db_session, "demo"))

        assert subjects(content) == ["Demo", "Demo elsewhere"]
        assert content.scope.category == CategoryCode.DEMO
        counts = {c.category: c.count for c in content.category_counts}
        assert counts[CategoryCode.DEMO] == 2 == content.total
        assert counts[CategoryCode.QUOTE_NEW] == 0
        # Excluded mail has no category; only the group narrows the counts.
        assert content.excluded.system_notifications == 2

    @pytest.mark.parametrize(
        ("group", "expected"), [(SUPPORT, ["Demo"]), (SALES, [])], ids=["match", "empty"]
    )
    def test_group_and_category_intersect(
        self,
        db_session: Session,
        groups: dict[str, MailGroup],
        group: str,
        expected: list[str],
    ) -> None:
        content = build(
            db_session,
            mail_group_id=groups[group].id,
            category_id=category_id(db_session, "demo"),
        )
        assert subjects(content) == expected


def test_pending_threads_count_as_unclassified(
    db_session: Session, groups: dict[str, MailGroup]
) -> None:
    prepare(db_session, msg("<q@x>", at(2, 9), subject="Quote"))

    unclassified = build(db_session, category_id=category_id(db_session, "unclassified"))
    quote = build(db_session, category_id=category_id(db_session, "quote_new"))

    assert [i.pending for i in unclassified.items] == [True]
    assert quote.items == []


def rule(session: Session, **fields: Any) -> RecipientRule:
    values: dict[str, Any] = {
        "name": "Everything",
        "period": DigestPeriod.DAILY,
        "recipients": ["boss@example.com"],
    }
    values.update(fields)
    group_id = values.pop("mail_group_id", None)
    category_id = values.pop("category_id", None)
    groups = values.pop("groups", None)
    categories = values.pop("categories", None)
    customers = values.pop("customers", None)
    include_unassigned = values.pop("include_unassigned", None)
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
    if include_unassigned is not None:
        found.include_unassigned = include_unassigned
    session.add(found)
    session.flush()
    return found


class TestRuleDigests:
    @pytest.mark.usefixtures("mail")
    def test_each_enabled_daily_rule_gets_its_own_digest(
        self, db_session: Session, groups: dict[str, MailGroup]
    ) -> None:
        everything = rule(db_session, recipients=["Boss@Example.com", "boss@example.com "])
        sales = rule(
            db_session,
            name="Sales quotes",
            mail_group_id=groups[SALES].id,
            category_id=category_id(db_session, "quote_new"),
            recipients=["boss@example.com", "sales-lead@example.com"],
            language=DigestLanguage.ZH_CN,
        )
        rule(db_session, name="Off", enabled=False)
        rule(db_session, name="Weekly", period=DigestPeriod.WEEKLY)

        digests = daily_rule_digests(db_session, DAY, tz=TZ)

        assert [d.rule_id for d in digests] == [everything.id, sales.id]
        first, second = digests
        assert first.recipients == ("boss@example.com",)
        assert first.language is DigestLanguage.EN
        assert first.content.total == 4
        assert second.recipients == ("boss@example.com", "sales-lead@example.com")
        assert second.language is DigestLanguage.ZH_CN
        assert subjects(second.content) == ["Quote"]
        assert second.snapshot == {
            "id": sales.id,
            "name": "Sales quotes",
            "period": "daily",
            "mail_group": {"id": groups[SALES].id, "address": SALES, "name": "Sales"},
            "mail_groups": [{"id": groups[SALES].id, "address": SALES, "name": "Sales"}],
            "category": "quote_new",
            "categories": ["quote_new"],
            "customers": [],
            "include_unassigned": False,
            "recipients": ["boss@example.com", "sales-lead@example.com"],
            "language": "zh-CN",
            "skip_if_empty": False,
        }
        assert first.snapshot["mail_group"] is None and first.snapshot["category"] is None
        assert first.snapshot["mail_groups"] == [] and first.snapshot["categories"] == []
        assert first.snapshot["customers"] == [] and first.snapshot["include_unassigned"] is False
        assert all(d.send for d in digests)

    @pytest.mark.parametrize(("skip_if_empty", "send"), [(True, False), (False, True)])
    def test_empty_digests(self, db_session: Session, skip_if_empty: bool, send: bool) -> None:
        rule(db_session, skip_if_empty=skip_if_empty)

        (digest,) = daily_rule_digests(db_session, DAY, tz=TZ)

        assert digest.content.total == 0
        assert digest.send is send

    def test_excluded_mail_alone_is_no_content(
        self, db_session: Session, groups: dict[str, MailGroup]
    ) -> None:
        prepare(db_session, msg("<a@x>", at(2, 14), subject="Automatic reply: away"))
        rule(db_session, skip_if_empty=True)

        (digest,) = daily_rule_digests(db_session, DAY, tz=TZ)

        assert digest.content.excluded.system_notifications == 1
        assert not digest.send

    def test_no_rules(self, db_session: Session) -> None:
        assert daily_rule_digests(db_session, DAY, tz=TZ) == []


def category(session: Session, code: str) -> Category:
    return session.scalars(select(Category).where(Category.code == code)).one()


def named(session: Session) -> dict[str, Thread]:
    return {thread.subject or "": thread for thread in session.scalars(select(Thread))}


@pytest.mark.usefixtures("mail")
class TestManyChoices:
    def test_rules_saved_from_settings_scope_daily_and_weekly_digests(
        self, api: TestClient, db_session: Session, groups: dict[str, MailGroup], tmp_path: Path
    ) -> None:
        sign_in(api, db_session)
        contoso = Customer(name="Contoso", name_key="contoso")
        northwind = Customer(name="Northwind", name_key="northwind")
        db_session.add_all([contoso, northwind])
        db_session.flush()
        named(db_session)["Demo"].customer_id = contoso.id
        db_session.flush()

        recipient = "guest@outside.example"
        for period in ("daily", "weekly"):
            response = api.post(
                "/api/settings/recipient-rules",
                json={
                    "name": f"Customer {period}",
                    "period": period,
                    "group_ids": [groups[SALES].id, groups[SUPPORT].id],
                    "categories": ["demo", "inquiry"],
                    "customer_ids": [contoso.id, northwind.id],
                    "include_unassigned": True,
                    "recipients": [recipient],
                    "language": "zh-CN",
                    "skip_if_empty": True,
                    "enabled": True,
                },
            )
            assert response.status_code == 201, response.text

        (daily,) = daily_rule_digests(db_session, DAY, tz=TZ)
        (weekly,) = weekly_rule_digests(db_session, DAY, tz=TZ)

        assert isinstance(daily.content, DailyDigestContent)
        assert subjects(daily.content) == ["Demo", "Inquiry"]
        assert {row.category: row.count for row in weekly.content.category_counts if row.count} == {
            "demo": 1,
            "inquiry": 1,
        }
        assert daily.content.total == weekly.content.total == 2
        assert daily.recipients == weekly.recipients == (recipient,)
        assert daily.language == weekly.language == DigestLanguage.ZH_CN

        factory = sessionmaker(
            bind=db_session.connection(), join_transaction_mode="create_savepoint"
        )
        for period in (DigestPeriod.DAILY, DigestPeriod.WEEKLY):
            outbox = tmp_path / period.value
            (digest,) = issue(db_session, DAY.day, period=period)
            assert digest.language == DigestLanguage.ZH_CN
            assert [row.recipient for row in digest.deliveries] == [recipient]
            sender = FileOutbox(outbox)
            assert (
                send_digest(factory, digest.id, sender, sender_address=SENDER) == DigestStatus.SENT
            )
            assert (
                send_digest(factory, digest.id, sender, sender_address=SENDER) == DigestStatus.SENT
            )
            assert len(list(outbox.glob("*.eml"))) == 1

    def test_any_chosen_group_and_category_includes_the_thread_once(
        self, db_session: Session, groups: dict[str, MailGroup]
    ) -> None:
        rule(
            db_session,
            groups=[groups[SALES], groups[SUPPORT]],
            categories=[category(db_session, "quote_new"), category(db_session, "demo")],
        )

        (digest,) = daily_rule_digests(db_session, DAY, tz=TZ)

        assert subjects(digest.content) == ["Demo", "Quote"]
        assert len(digest.content.items) == len({item.thread_id for item in digest.content.items})

    def test_an_open_side_matches_everything_on_that_side(self, db_session: Session) -> None:
        rule(db_session, categories=[category(db_session, "demo")])

        (digest,) = daily_rule_digests(db_session, DAY, tz=TZ)

        assert subjects(digest.content) == ["Demo", "Demo elsewhere"]

    def test_customers_combine_with_unassigned_and_the_other_sides(
        self, db_session: Session, groups: dict[str, MailGroup]
    ) -> None:
        contoso = Customer(name="Contoso", name_key="contoso")
        northwind = Customer(name="Northwind", name_key="northwind")
        db_session.add_all([contoso, northwind])
        db_session.flush()
        threads = named(db_session)
        threads["Quote"].customer_id = contoso.id
        threads["Demo"].customer_id = northwind.id
        db_session.flush()
        rule(db_session, name="Contoso", customers=[contoso])
        rule(db_session, name="Loose", include_unassigned=True)
        rule(db_session, name="Either", customers=[contoso], include_unassigned=True)
        rule(db_session, name="Both", customers=[contoso, northwind])
        rule(db_session, name="Sales Contoso", groups=[groups[SALES]], customers=[contoso])
        rule(db_session, name="Sales North", groups=[groups[SALES]], customers=[northwind])

        found = {
            digest.snapshot["name"]: subjects(digest.content)
            for digest in daily_rule_digests(db_session, DAY, tz=TZ)
        }

        assert found["Contoso"] == ["Quote"]
        assert found["Loose"] == ["Demo elsewhere", "Inquiry"]
        assert found["Either"] == ["Demo elsewhere", "Inquiry", "Quote"]
        assert found["Both"] == ["Demo", "Quote"]
        assert found["Sales Contoso"] == ["Quote"]
        assert found["Sales North"] == []

    def test_one_address_still_receives_each_rule(self, db_session: Session) -> None:
        shared = ["ada@example.com"]
        rule(
            db_session,
            name="Quotes",
            categories=[category(db_session, "quote_new")],
            recipients=shared,
        )
        rule(db_session, name="Demos", categories=[category(db_session, "demo")], recipients=shared)

        digests = daily_rule_digests(db_session, DAY, tz=TZ)

        assert [digest.snapshot["name"] for digest in digests] == ["Quotes", "Demos"]
        assert all(digest.recipients == ("ada@example.com",) for digest in digests)
        assert subjects(digests[0].content) == ["Quote"]
        assert subjects(digests[1].content) == ["Demo", "Demo elsewhere"]

    def test_an_archived_category_stays_selected_but_leaves_the_digest(
        self, db_session: Session
    ) -> None:
        demo = category(db_session, "demo")
        found = rule(db_session, categories=[category(db_session, "quote_new"), demo])
        demo.archived_at = datetime.now(UTC)
        db_session.flush()

        (digest,) = daily_rule_digests(db_session, DAY, tz=TZ)

        assert subjects(digest.content) == ["Quote"]
        assert {item.code for item in found.categories} == {"demo", "quote_new"}
