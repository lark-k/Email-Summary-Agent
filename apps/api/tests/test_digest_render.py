import json
import re
from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.orm import Session

from app.digest import i18n
from app.digest.content import (
    CategoryCount,
    DigestItem,
    ExcludedCounts,
    GroupRef,
    ScopeCustomer,
    ScopeRef,
)
from app.digest.daily import (
    CategorySection,
    DailyDigestContent,
    PrioritySection,
    build_daily_digest,
)
from app.digest.i18n import LOCALES_DIR, PLACEHOLDER, Translator, load_strings
from app.digest.render import excluded_url, render_digest
from app.digest.weekly import CategoryTrend, WeeklyDigestContent, build_weekly_digest
from app.models.enums import CategoryCode, DigestLanguage, Priority, ThreadStatus
from tests.test_pipeline import MANIFEST, synthetic_factory
from tests.test_pipeline import run as run_samples

EN, ZH = DigestLanguage.EN, DigestLanguage.ZH_CN
CONSOLE = "https://console.example.com"
TZ = "Asia/Shanghai"
DAY = date(2026, 11, 2)
SALES = GroupRef(address="sales@example.com", name="Sales")
SUPPORT = GroupRef(address="support@example.com", name="Support")
COUNTS = (
    CategoryCount(category=CategoryCode.QUOTE_NEW, name="Quote(New)", count=1),
    CategoryCount(category=CategoryCode.DEMO, name="Demo", count=0),
)


def item(thread_id: int = 7, **fields: object) -> DigestItem:
    values: dict[str, object] = {
        "thread_id": thread_id,
        "priority": Priority.HIGH,
        "category": CategoryCode.QUOTE_NEW,
        "customer": "Acme Buyer",
        "subject": "Quote for 500 pumps",
        "summary_en": "Asks for a quote on 500 pumps.",
        "summary_zh": "询价 500 台水泵。",
        "status": ThreadStatus.NEW,
        "groups": (SALES, SUPPORT),
        "last_customer_message_at": datetime(2026, 11, 2, 1, 30, tzinfo=UTC),
    }
    return DigestItem.model_validate(values | fields)


def daily(*items: DigestItem, scope: ScopeRef | None = None) -> DailyDigestContent:
    sections = tuple(
        PrioritySection(
            priority=p,
            categories=(
                CategorySection(
                    category=CategoryCode.QUOTE_NEW,
                    name="Quote(New)",
                    items=tuple(i for i in items if i.priority == p),
                ),
            ),
        )
        for p in (Priority.HIGH, Priority.MEDIUM, Priority.LOW)
        if any(i.priority == p for i in items)
    )
    return DailyDigestContent(
        business_date=DAY,
        timezone=TZ,
        period_start=datetime(2026, 11, 1, 16, tzinfo=UTC),
        period_end=datetime(2026, 11, 2, 16, tzinfo=UTC),
        scope=scope or ScopeRef(),
        sections=sections,
        category_counts=COUNTS
        if items
        else tuple(c.model_copy(update={"count": 0}) for c in COUNTS),
        excluded=ExcludedCounts(marketing=3, system_notifications=2),
        total=len(items),
    )


def weekly(*unreplied: DigestItem) -> WeeklyDigestContent:
    return WeeklyDigestContent(
        week_start=date(2026, 11, 2),
        week_end=date(2026, 11, 8),
        timezone=TZ,
        period_start=datetime(2026, 11, 1, 16, tzinfo=UTC),
        period_end=datetime(2026, 11, 8, 16, tzinfo=UTC),
        category_counts=(
            CategoryTrend(category=CategoryCode.QUOTE_NEW, name="Quote(New)", count=4, previous=1),
            CategoryTrend(category=CategoryCode.DEMO, name="Demo", count=0, previous=2),
            CategoryTrend(category=CategoryCode.INQUIRY, name="Inquiry", count=0, previous=0),
        ),
        total=4,
        previous_total=3,
        excluded=ExcludedCounts(marketing=5, system_notifications=1),
        unreplied_high=unreplied,
    )


def render(content: DailyDigestContent | WeeklyDigestContent, language: DigestLanguage = EN):
    return render_digest(content, language, console_url=CONSOLE)


class TestLocales:
    def test_both_languages_have_the_same_keys_and_placeholders(self) -> None:
        en, zh = load_strings(EN), load_strings(ZH)

        assert en.keys() == zh.keys()
        for key, text in en.items():
            assert set(PLACEHOLDER.findall(text)) == set(PLACEHOLDER.findall(zh[key])), key
            assert text.strip() and zh[key].strip(), key

    def test_every_status_and_priority_is_translated(self) -> None:
        strings = load_strings(ZH)

        for status in ThreadStatus:
            assert f"digest.status.{status.value}" in strings
        for priority in Priority:
            assert f"digest.priority.{priority.value}" in strings

    def test_locale_file_names_match_the_languages(self) -> None:
        assert {p.stem for p in LOCALES_DIR.glob("*.json")} == {
            lang.value for lang in DigestLanguage
        }

    def test_rejects_non_text_values(self, tmp_path: Path) -> None:
        (tmp_path / "en.json").write_text(json.dumps({"digest": {"count": 3}}), encoding="utf-8")

        with pytest.raises(ValueError, match=r"digest\.count"):
            load_strings(EN, tmp_path)


class TestTranslator:
    def test_fills_placeholders(self) -> None:
        assert Translator(ZH)("digest.daily.total", count=5) == "会话数：5"
        assert Translator(EN)("digest.item.lastMail", time="09:30") == "Last customer mail 09:30"

    def test_missing_translation_falls_back_to_english(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def strings(language: DigestLanguage) -> dict[str, str]:
            return {"digest.only": "English only"} if language == EN else {}

        monkeypatch.setattr(i18n, "_strings", strings)

        assert Translator(ZH)("digest.only") == "English only"

    def test_unknown_key_and_missing_value_are_errors(self) -> None:
        with pytest.raises(KeyError, match="digest.nope"):
            Translator(EN)("digest.nope")
        with pytest.raises(KeyError, match="count"):
            Translator(EN)("digest.daily.total")


class TestDaily:
    def test_english(self) -> None:
        low = item(8, priority=Priority.LOW, subject="Brochure", status=ThreadStatus.REPLIED)
        rendered = render(daily(item(), low))

        assert rendered.subject == "Daily email digest 2026-11-02: 2 conversations"
        for part in (rendered.html, rendered.text):
            assert "Customer mail received on 2026-11-02 (Asia/Shanghai)" in part
            assert "All groups and categories" in part
            assert part.index("High priority") < part.index("Low priority")
            assert "Quote for 500 pumps" in part
            assert "Asks for a quote on 500 pumps." in part
            assert "Acme Buyer" in part
            assert "Sales, Support" in part
            assert "Last customer mail 09:30" in part  # 01:30 UTC in Shanghai
            assert f"{CONSOLE}/threads/7" in part
            assert "Excluded on this day: 3 ads and 2 system notifications." in part
        assert f"{CONSOLE}/excluded?from=2026-11-02&to=2026-11-02" in rendered.text
        assert f'href="{CONSOLE}/excluded?from=2026-11-02&amp;to=2026-11-02"' in rendered.html
        assert "Medium priority" not in rendered.text
        assert '<html lang="en">' in rendered.html

    def test_chinese(self) -> None:
        rendered = render(daily(item(status=ThreadStatus.REOPENED)), ZH)

        assert rendered.subject == "每日邮件摘要 2026-11-02：1 个会话"
        for part in (rendered.html, rendered.text):
            assert "高优先级" in part
            assert "询价 500 台水泵。" in part
            assert "客户再次来信" in part
            assert "Quote(New)" in part  # category names stay in English
            assert "当天已排除 3 封广告、2 封系统通知。" in part
        assert '<html lang="zh-CN">' in rendered.html

    def test_summary_falls_back_to_the_other_language(self) -> None:
        only_zh = item(summary_en=None)
        only_en = item(summary_zh=None)

        assert "询价 500 台水泵。" in render(daily(only_zh)).text
        assert "Asks for a quote on 500 pumps." in render(daily(only_en), ZH).text

    def test_missing_fields(self) -> None:
        bare = item(subject=None, customer=None, summary_en=None, summary_zh=None, groups=())

        text = render(daily(bare)).text

        assert "(no subject)" in text
        assert "Unknown sender" in text
        assert "No summary yet." in text
        assert "No registered group" in text

    def test_ask_and_key_customer_are_marked_in_both_languages(self) -> None:
        marked = item(ask="Need a price", key_customer=True)
        plain = item(thread_id=8, subject="Plain request", ask=None, key_customer=False)

        for language, ask_label, key_label in (
            (EN, "Asks for:", "Key customer"),
            (ZH, "对方诉求：", "重点客户"),
        ):
            rendered = render(daily(marked, plain), language)

            for part in (rendered.html, rendered.text):
                assert f"{ask_label} Need a price" in part
                assert part.count(ask_label) == 1
                assert part.count(key_label) == 1

    def test_ask_is_escaped_in_html(self) -> None:
        rendered = render(daily(item(ask="<b>drop</b>")))

        assert "Asks for: <b>drop</b>" in rendered.text
        assert "Asks for: &lt;b&gt;drop&lt;/b&gt;" in rendered.html
        assert "<b>drop</b>" not in rendered.html

    def test_blank_ask_and_ordinary_customer_add_no_mark(self) -> None:
        text = render(daily(item())).text

        assert "Asks for:" not in text
        assert "Key customer" not in text

    def test_pending_items_are_marked(self) -> None:
        pending = item(
            category=CategoryCode.UNCLASSIFIED, pending=True, summary_en=None, summary_zh=None
        )

        assert "\n  [Not classified yet] No summary yet.\n" in render(daily(pending)).text

    def test_empty_day(self) -> None:
        rendered = render(daily())

        assert rendered.subject == "Daily email digest 2026-11-02: 0 conversations"
        for part in (rendered.html, rendered.text):
            assert "No customer mail on this day." in part
            assert "Conversations by category" not in part
            assert "Excluded on this day: 3 ads" in part

    def test_only_categories_with_threads_are_counted(self) -> None:
        text = render(daily(item())).text

        assert "  Quote(New): 1" in text
        assert "Demo" not in text

    def test_scoped_subject_and_links(self) -> None:
        scope = ScopeRef(group=SALES, category=CategoryCode.QUOTE_NEW)

        rendered = render(daily(item(), scope=scope))

        assert rendered.subject == (
            "Daily email digest 2026-11-02: 1 conversations (Group: Sales, Category: Quote(New))"
        )
        assert (
            f"{CONSOLE}/excluded?from=2026-11-02&to=2026-11-02&group=sales%40example.com"
            in rendered.text
        )
        assert render(daily(item(), scope=scope), ZH).subject == (
            "每日邮件摘要 2026-11-02：1 个会话（Group：Sales，类别：Quote(New)）"
        )

    def test_scope_lists_every_group_category_and_customer(self) -> None:
        scope = ScopeRef(
            groups=(SALES, SUPPORT),
            categories=(CategoryCode.QUOTE_NEW, CategoryCode.DEMO),
            customers=(ScopeCustomer(id=1, name="Contoso"),),
            include_unassigned=True,
        )

        rendered = render(daily(item(), scope=scope))

        assert rendered.subject == (
            "Daily email digest 2026-11-02: 1 conversations "
            "(Group: Sales, Support, Category: Quote(New), Demo, Customer: Contoso, Unassigned)"
        )
        assert "group=" not in rendered.text
        assert render(daily(item(), scope=scope), ZH).subject.endswith(
            "（Group：Sales，Support，类别：Quote(New)，Demo，客户：Contoso，未归属）"
        )

    def test_html_escapes_mail_content(self) -> None:
        evil = item(
            subject='<script>alert("x")</script>',
            customer="<b>Mallory</b>",
            summary_en="<img src=x onerror=alert(1)>",
            groups=(GroupRef(address="g@example.com", name="<i>G</i>"),),
        )

        rendered = render(daily(evil))

        assert "<script>" not in rendered.html
        assert "&lt;script&gt;" in rendered.html
        assert "<b>Mallory" not in rendered.html
        assert "<img" not in rendered.html
        assert "<i>G" not in rendered.html
        assert '<script>alert("x")</script>' in rendered.text

    def test_subject_is_one_line(self) -> None:
        scope = ScopeRef(group=GroupRef(address="g@example.com", name="Sales\r\nBcc: x@evil.test"))

        subject = render(daily(scope=scope)).subject

        assert "\n" not in subject and "\r" not in subject


class TestWeekly:
    def test_english(self) -> None:
        rendered = render(weekly(item(category=CategoryCode.DEMO, status=ThreadStatus.REOPENED)))

        assert rendered.subject == "Weekly email digest 2026-11-02 to 2026-11-08: 4 conversations"
        text = rendered.text
        assert "Customer mail received from 2026-11-02 to 2026-11-08 (Asia/Shanghai)" in text
        assert "  Quote(New) | 4 | 1 | +3" in text
        assert "  Demo | 0 | 2 | -2" in text
        assert "Inquiry" not in text
        assert "  Total | 4 | 3 | +1" in text
        assert "High-priority conversations still waiting for a reply (1)" in text
        assert "\n  Demo | Acme Buyer | Reopened | Sales, Support | " in text
        assert "Last customer mail 2026-11-02 09:30" in text
        assert "Excluded this week: 5 ads and 1 system notifications." in text
        assert f"{CONSOLE}/excluded?from=2026-11-02&to=2026-11-08" in text
        for part in ("+3", "-2", "Quote for 500 pumps", f"{CONSOLE}/threads/7"):
            assert part in rendered.html

    def test_chinese(self) -> None:
        rendered = render(weekly(item()), ZH)

        assert rendered.subject == "每周邮件摘要 2026-11-02 至 2026-11-08：4 个会话"
        for part in (rendered.html, rendered.text):
            assert "本周" in part and "上周" in part
            assert "仍未回复的高优先级会话 (1)" in part
            assert "询价 500 台水泵。" in part

    def test_nothing_to_report(self) -> None:
        content = weekly().model_copy(
            update={
                "category_counts": (),
                "total": 0,
                "previous_total": 0,
            }
        )

        rendered = render(content)

        for part in (rendered.html, rendered.text):
            assert "No customer mail in either week." in part
            assert "None. Every high-priority conversation has been answered." in part


class TestLate:
    LATE = item(
        9,
        subject="Late <quote>",
        category=CategoryCode.DEMO,
        last_customer_message_at=datetime(2026, 11, 1, 12, 0, tzinfo=UTC),
    )

    def test_daily(self) -> None:
        content = daily(item()).model_copy(update={"late": (self.LATE,)})

        rendered = render(content)

        for part in (rendered.html, rendered.text):
            assert "Late additions (1)" in part
            assert "after the digest of its own period was sent" in part
            assert "Last customer mail 2026-11-01 20:00" in part
            assert f"{CONSOLE}/threads/9" in part
        assert "Late &lt;quote&gt;" in rendered.html
        assert "\n  Demo | Acme Buyer | New | " in rendered.text
        assert rendered.text.index("Late additions") < rendered.text.index(
            "Conversations by category"
        )
        assert rendered.subject == "Daily email digest 2026-11-02: 1 conversations"

    def test_weekly_in_chinese(self) -> None:
        content = weekly().model_copy(update={"late": (self.LATE,)})

        text = render(content, ZH).text

        assert "迟到补充 (1)" in text
        assert "最后客户来信 2026-11-01 20:00" in text
        assert text.index("仍未回复的高优先级会话") < text.index("迟到补充")

    def test_without_late_mail_there_is_no_section(self) -> None:
        rendered = render(daily(item()))

        assert "Late additions" not in rendered.html + rendered.text

    def test_late_mail_alone_is_not_empty(self) -> None:
        assert daily().is_empty
        assert not daily().model_copy(update={"late": (self.LATE,)}).is_empty
        assert not weekly().model_copy(update={"total": 0, "late": (self.LATE,)}).is_empty


def test_excluded_url_encodes_the_group() -> None:
    url = excluded_url(CONSOLE, DAY, DAY, ScopeRef(group=GroupRef(address="a+b@x.com", name="A")))

    assert url == f"{CONSOLE}/excluded?from=2026-11-02&to=2026-11-02&group=a%2Bb%40x.com"


class TestSyntheticSamples:
    def test_every_day_and_week_renders_in_both_languages(self, db_session: Session) -> None:
        run_samples(synthetic_factory(db_session))
        tz = ZoneInfo(TZ)
        days = sorted({date.fromisoformat(e["business_date"]) for e in MANIFEST["messages"]})
        weeks = sorted({d.fromordinal(d.toordinal() - d.weekday()) for d in days})

        contents: list[DailyDigestContent | WeeklyDigestContent] = [
            build_daily_digest(db_session, d, tz=tz) for d in days
        ] + [build_weekly_digest(db_session, w, tz=tz) for w in weeks]
        listed = 0
        for content in contents:
            for language in DigestLanguage:
                rendered = render(content, language)
                items = (
                    content.items
                    if isinstance(content, DailyDigestContent)
                    else content.unreplied_high
                )
                for i in items:
                    assert f"{CONSOLE}/threads/{i.thread_id}" in rendered.text
                    assert f"/threads/{i.thread_id}" in rendered.html
                    listed += 1
                assert not re.search(r"\{\{|\}\}", rendered.html + rendered.text)
        assert listed
