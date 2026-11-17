from datetime import date
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.digest.content import DigestScope
from app.digest.daily import DailyDigestContent, build_daily_digest
from app.digest.rules import daily_rule_digests
from app.models import Category, MailGroup, RecipientRule
from app.models.enums import CategoryCode, DigestLanguage, DigestPeriod
from tests.test_classify import VALID, prepare
from tests.test_digest_daily import finish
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
        msg("<i@x>", at(2, 11), subject="Inquiry", to_addresses=[SALES]),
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
    found = RecipientRule(**(values | fields))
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
            "category": "quote_new",
            "recipients": ["boss@example.com", "sales-lead@example.com"],
            "language": "zh-CN",
            "skip_if_empty": False,
        }
        assert first.snapshot["mail_group"] is None and first.snapshot["category"] is None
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
