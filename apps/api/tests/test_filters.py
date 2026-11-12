import json
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.connectors import FileSource
from app.core.config import Settings
from app.models import Exclusion, FilterEntry, MailGroup, Message, Thread
from app.models.enums import (
    ExclusionKind,
    FilterAction,
    FilterTarget,
    ResultSource,
    ThreadStatus,
)
from app.pipeline.cleaning import load_cleaning_rules
from app.pipeline.filters import (
    FilterRule,
    FilterRules,
    allow_rule,
    apply_filters,
    evaluate,
    load_filter_rules,
    marketing,
    matching_domain,
    restore_messages,
    system_notification,
)
from app.pipeline.ingest import ingest_messages
from app.pipeline.threads import assign_threads
from tests.test_threads import COMPANY_DOMAINS, at, internal, msg, reply, run, thread_of

SYNTHETIC_DIR = Path(__file__).resolve().parents[3] / "evals" / "samples" / "synthetic"
RULES = FilterRules(
    allowed_domains=frozenset({"northwind.example"}),
    allowed_senders=frozenset({"vip@promo-blast.example"}),
    blocked_domains=frozenset({"promo-blast.example"}),
    blocked_senders=frozenset({"newsletter@deals.example"}),
    blocked_keywords=("限时特惠", "Limited time offer"),
)
GROUP_HEADERS = {
    "list-id": ["<sales.example.com>"],
    "list-unsubscribe": ["<mailto:googlegroups-manage+1002+unsubscribe@googlegroups.com>"],
    "precedence": ["list"],
}


def stored(
    subject: str = "Quote request",
    sender: str = "buyer@customer.example",
    **headers: str,
) -> Message:
    merged = GROUP_HEADERS | {name.replace("_", "-"): [value] for name, value in headers.items()}
    return Message(subject=subject, from_address=sender, headers=merged, gmail_label_ids=[])


def rule_of(message: Message) -> tuple[FilterRule, str] | None:
    hit = system_notification(message)
    return (hit.rule, hit.detail) if hit else None


class TestSystemNotification:
    @pytest.mark.parametrize(
        ("message", "expected"),
        [
            (
                stored(sender="mailer-daemon@mx.globex.example"),
                (FilterRule.BOUNCE, "from: mailer-daemon@mx.globex.example"),
            ),
            (
                stored(content_type="multipart/report; report-type=delivery-status"),
                (FilterRule.BOUNCE, "content-type: multipart/report"),
            ),
            (
                stored(content_type="Multipart/Report; report-type=disposition-notification"),
                (FilterRule.BOUNCE, "content-type: multipart/report"),
            ),
            (
                stored(x_failed_recipients="gone@customer.example"),
                (FilterRule.BOUNCE, "x-failed-recipients"),
            ),
            (
                stored(auto_submitted="auto-replied"),
                (FilterRule.AUTO_SUBMITTED, "auto-submitted: auto-replied"),
            ),
            (
                stored(auto_submitted="Auto-Replied (vacation)"),
                (FilterRule.AUTO_SUBMITTED, "auto-submitted: auto-replied"),
            ),
            (stored(x_autoreply="yes"), (FilterRule.AUTO_SUBMITTED, "x-autoreply")),
            (stored(x_autorespond="1"), (FilterRule.AUTO_SUBMITTED, "x-autorespond")),
        ],
    )
    def test_header_rules(self, message: Message, expected: tuple[FilterRule, str]) -> None:
        assert rule_of(message) == expected

    def test_precedence_auto_reply_replaces_group_precedence(self) -> None:
        message = stored()
        message.headers = message.headers | {"precedence": ["auto_reply"]}
        assert rule_of(message) == (FilterRule.AUTO_SUBMITTED, "precedence: auto_reply")

    def test_bounce_wins_over_auto_submitted(self) -> None:
        message = stored(sender="mailer-daemon@mx.example", auto_submitted="auto-replied")
        assert rule_of(message) == (FilterRule.BOUNCE, "from: mailer-daemon@mx.example")

    @pytest.mark.parametrize(
        ("subject", "matched"),
        [
            ("Out of Office: SAML SSO fails", "Out of Office"),
            ("out of the office until Monday", "out of the office"),
            ("Automatic reply: Your invoice", "Automatic reply"),
            ("Auto-Reply: Quote", "Auto-Reply"),
            ("AutoReply", "AutoReply"),
            ("Auto Response: ticket", "Auto Response"),
            ("自动回复：关于续费报价", "自动回复"),
            ("自动答复: 报价", "自动答复"),
            ("自動回覆：報價", "自動回覆"),
            ("外出：11 月 5 日至 9 日", "外出："),
            ("休假: 下周返回", "休假:"),
        ],
    )
    def test_out_of_office_subjects(self, subject: str, matched: str) -> None:
        assert rule_of(stored(subject)) == (FilterRule.OUT_OF_OFFICE, f"subject: {matched}")

    @pytest.mark.parametrize(
        "message",
        [
            stored(),
            stored("Re: Out of office coverage during the holidays"),
            stored("Question about your out of office policy"),
            stored("外出培训的报价"),
            stored("休假期间的技术支持安排"),
            stored(auto_submitted="no"),
            stored(auto_submitted="auto-generated"),
            stored(x_autoreply="no"),
            stored(sender="mailer-daemon.fan@customer.example"),
            stored(content_type="multipart/mixed; boundary=x"),
            Message(subject=None, from_address=None, headers={}, gmail_label_ids=[]),
        ],
    )
    def test_customer_mail_is_kept(self, message: Message) -> None:
        assert system_notification(message) is None
        assert evaluate(message, RULES) is None

    def test_allow_list_does_not_hide_system_notifications(self) -> None:
        message = stored("Out of Office", "ben@northwind.example")
        hit = evaluate(message, RULES)
        assert hit is not None
        assert (hit.kind, hit.rule) == (ExclusionKind.SYSTEM_NOTIFICATION, FilterRule.OUT_OF_OFFICE)


def ad_rule(message: Message, rules: FilterRules | None = None) -> tuple[FilterRule, str] | None:
    hit = marketing(message, rules or RULES)
    assert hit is None or hit.kind == ExclusionKind.MARKETING
    return (hit.rule, hit.detail) if hit else None


def labelled(*labels: str, **fields: Any) -> Message:
    message = stored(**fields)
    message.gmail_label_ids = list(labels)
    return message


def bulk(**fields: Any) -> Message:
    message = stored(**fields)
    message.headers = {"list-unsubscribe": ["<https://news.example/u>"], "precedence": ["bulk"]}
    return message


class TestMarketing:
    @pytest.mark.parametrize(
        ("message", "expected"),
        [
            (
                stored(sender="newsletter@deals.example"),
                (FilterRule.BLOCKED_SENDER, "sender: newsletter@deals.example"),
            ),
            (
                stored(sender="team@promo-blast.example"),
                (FilterRule.BLOCKED_DOMAIN, "domain: promo-blast.example"),
            ),
            (
                stored(sender="team@mail.promo-blast.example"),
                (FilterRule.BLOCKED_DOMAIN, "domain: promo-blast.example"),
            ),
            (
                stored("限时特惠：年度会员 5 折"),
                (FilterRule.BLOCKED_KEYWORD, "keyword: 限时特惠"),
            ),
            (
                stored("LIMITED TIME OFFER for you"),
                (FilterRule.BLOCKED_KEYWORD, "keyword: Limited time offer"),
            ),
            (labelled("INBOX", "SPAM"), (FilterRule.GMAIL_SPAM, "label: SPAM")),
            (
                labelled("CATEGORY_PROMOTIONS"),
                (FilterRule.GMAIL_PROMOTIONS, "label: CATEGORY_PROMOTIONS"),
            ),
            (
                bulk(),
                (FilterRule.LIST_UNSUBSCRIBE_BULK, "list-unsubscribe + precedence: bulk"),
            ),
        ],
    )
    def test_ad_rules(self, message: Message, expected: tuple[FilterRule, str]) -> None:
        assert ad_rule(message) == expected
        hit = evaluate(message, RULES)
        assert hit is not None
        assert (hit.kind, hit.rule) == (ExclusionKind.MARKETING, expected[0])

    def test_block_lists_win_over_labels_and_headers(self) -> None:
        message = labelled("SPAM", sender="newsletter@deals.example")
        message.headers = {"list-unsubscribe": ["<u>"], "precedence": ["bulk"]}
        assert ad_rule(message) == (FilterRule.BLOCKED_SENDER, "sender: newsletter@deals.example")

    def test_bulk_precedence_relayed_by_a_group_still_counts(self) -> None:
        message = stored()
        message.headers = GROUP_HEADERS | {"precedence": ["list", "bulk"]}
        assert ad_rule(message) == (
            FilterRule.LIST_UNSUBSCRIBE_BULK,
            "list-unsubscribe + precedence: bulk",
        )

    @pytest.mark.parametrize(
        "message",
        [
            stored(),
            stored(sender="newsletter@deals.example.org"),
            stored(sender="team@notpromo-blast.example"),
            stored(sender="other@deals.example"),
            stored("Quote for a time-limited offer"),
            labelled("INBOX", "CATEGORY_UPDATES", "IMPORTANT"),
            Message(
                subject=None,
                from_address=None,
                headers={"precedence": ["bulk"]},
                gmail_label_ids=[],
            ),
        ],
    )
    def test_normal_mail_is_kept(self, message: Message) -> None:
        assert ad_rule(message) is None
        assert evaluate(message, RULES) is None

    def test_group_list_headers_alone_are_not_bulk(self) -> None:
        assert ad_rule(stored()) is None

    def test_empty_rules_only_use_labels_and_headers(self) -> None:
        empty = FilterRules()
        assert ad_rule(stored(sender="newsletter@deals.example"), empty) is None
        assert ad_rule(bulk(), empty) == (
            FilterRule.LIST_UNSUBSCRIBE_BULK,
            "list-unsubscribe + precedence: bulk",
        )


class TestAllowList:
    @pytest.mark.parametrize(
        ("sender", "expected"),
        [
            ("purchasing@northwind.example", FilterRule.ALLOWED_DOMAIN),
            ("ben@eu.northwind.example", FilterRule.ALLOWED_DOMAIN),
            ("vip@promo-blast.example", FilterRule.ALLOWED_SENDER),
            ("ben@northwind.example.evil", None),
            ("buyer@customer.example", None),
        ],
    )
    def test_allow_rule(self, sender: str, expected: FilterRule | None) -> None:
        assert allow_rule(stored(sender=sender), RULES) == expected

    @pytest.mark.parametrize(
        "message",
        [
            bulk(sender="purchasing@northwind.example"),
            labelled("SPAM", sender="ben@northwind.example"),
            labelled("CATEGORY_PROMOTIONS", sender="ben@northwind.example"),
            stored("Limited time offer on renewals", "ben@northwind.example"),
            stored(sender="vip@promo-blast.example"),
        ],
    )
    def test_allow_listed_mail_is_never_an_ad(self, message: Message) -> None:
        assert ad_rule(message) is not None
        assert evaluate(message, RULES) is None

    def test_matching_domain(self) -> None:
        assert matching_domain("a.b.example", {"b.example"}) == "b.example"
        assert matching_domain("b.example", {"b.example"}) == "b.example"
        assert matching_domain("ab.example", {"b.example"}) is None
        assert matching_domain(None, {"b.example"}) is None


class TestFilterRulesFromSettings:
    def test_lists_are_read_from_the_environment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("ALLOWED_DOMAINS", " @Northwind.Example, northwind.example ")
        monkeypatch.setenv("ALLOWED_SENDERS", "VIP@Promo-Blast.example")
        monkeypatch.setenv("BLOCKED_DOMAINS", "promo-blast.example,")
        monkeypatch.setenv("BLOCKED_SENDERS", " Newsletter@Deals.example ")
        monkeypatch.setenv("BLOCKED_KEYWORDS", "限时特惠, Limited time offer ,")

        rules = FilterRules.from_settings(Settings(_env_file=None))

        assert rules == RULES

    def test_defaults_are_empty(self, monkeypatch: pytest.MonkeyPatch) -> None:
        for name in ("ALLOWED_DOMAINS", "ALLOWED_SENDERS", "BLOCKED_DOMAINS"):
            monkeypatch.delenv(name, raising=False)
        for name in ("BLOCKED_SENDERS", "BLOCKED_KEYWORDS"):
            monkeypatch.delenv(name, raising=False)

        assert FilterRules.from_settings(Settings(_env_file=None)) == FilterRules()


def exclusion_of(session: Session, message_id: str) -> Exclusion | None:
    return session.scalar(
        select(Exclusion).join(Message).where(Message.rfc_message_id == message_id)
    )


def filtered(session: Session, *items: Any):
    report = run(session, *items)
    ids = session.scalars(select(Message.id).where(Message.thread_id.in_(report.thread_ids)))
    return apply_filters(session, ids, rules=RULES, company_domains=COMPANY_DOMAINS)


class TestApplyFilters:
    def test_marks_and_records_the_reason(self, db_session: Session) -> None:
        report = filtered(
            db_session,
            msg("<a@x>", at(2, 10)),
            reply("<ooo@x>", at(2, 11), "<a@x>", subject="Automatic reply: Quote request"),
        )

        assert (report.checked, report.system_notifications, report.marketing) == (2, 1, 0)
        assert report.by_rule == {FilterRule.OUT_OF_OFFICE: 1}
        row = exclusion_of(db_session, "<ooo@x>")
        assert row is not None
        assert (row.kind, row.rule, row.detail, row.source) == (
            ExclusionKind.SYSTEM_NOTIFICATION,
            "out_of_office",
            "subject: Automatic reply",
            ResultSource.LIVE,
        )
        assert exclusion_of(db_session, "<a@x>") is None
        assert db_session.scalar(select(func.count()).select_from(Message)) == 2

    def test_marks_ads_and_counts_allow_list_hits(self, db_session: Session) -> None:
        report = filtered(
            db_session,
            msg("<ad@x>", at(2, 9), from_address="news@mail.promo-blast.example"),
            msg("<nw@x>", at(2, 10), from_address="ben@northwind.example", subject="限时特惠"),
            msg("<nw2@x>", at(2, 10), from_address="ben@northwind.example"),
            msg("<q@x>", at(2, 11)),
        )

        assert (report.checked, report.marketing, report.system_notifications) == (4, 1, 0)
        assert report.by_rule == {FilterRule.BLOCKED_DOMAIN: 1}
        assert report.allowed == {FilterRule.ALLOWED_DOMAIN: 1}
        row = exclusion_of(db_session, "<ad@x>")
        assert row is not None
        assert (row.kind, row.rule, row.detail) == (
            ExclusionKind.MARKETING,
            "blocked_domain",
            "domain: promo-blast.example",
        )
        assert exclusion_of(db_session, "<nw@x>") is None
        thread_id = thread_of(db_session, "<ad@x>")
        assert thread_id is not None
        assert db_session.get_one(Thread, thread_id).last_customer_message_at is None

    def test_refreshes_threads_of_excluded_mail(self, db_session: Session) -> None:
        report = filtered(
            db_session,
            msg("<a@x>", at(2, 10)),
            internal("<r@example.com>", at(2, 11), "<a@x>"),
            reply("<ooo@x>", at(2, 12), "<r@example.com>", subject="Out of Office: Re: Quote"),
        )

        thread = db_session.get_one(Thread, report.thread_ids[0])
        assert thread.status == ThreadStatus.REPLIED
        assert thread.last_customer_message_at == at(2, 10)

    def test_excluded_mail_is_skipped_on_the_next_run(self, db_session: Session) -> None:
        items = (msg("<a@x>", at(2, 10)), reply("<ooo@x>", at(2, 11), "<a@x>", subject="自动回复"))
        filtered(db_session, *items)

        ids = db_session.scalars(select(Message.id)).all()
        again = apply_filters(db_session, ids, rules=RULES, company_domains=COMPANY_DOMAINS)

        assert (again.checked, again.system_notifications, again.thread_ids) == (1, 0, [])
        assert db_session.scalar(select(func.count()).select_from(Exclusion)) == 1

    def test_existing_manual_exclusion_is_left_alone(self, db_session: Session) -> None:
        run(db_session, msg("<a@x>", at(2, 10), subject="Out of Office"))
        message_id = db_session.scalar(select(Message.id))
        assert message_id is not None
        db_session.add(
            Exclusion(
                message_id=message_id,
                kind=ExclusionKind.MARKETING,
                rule="manual",
                source=ResultSource.ANNOTATION_OVERRIDE,
            )
        )
        db_session.flush()

        report = apply_filters(
            db_session, [message_id], rules=RULES, company_domains=COMPANY_DOMAINS
        )

        assert report.checked == 0
        row = exclusion_of(db_session, "<a@x>")
        assert row is not None
        assert (row.rule, row.source) == ("manual", ResultSource.ANNOTATION_OVERRIDE)

    def test_unthreaded_mail_is_marked_too(self, db_session: Session) -> None:
        ids = ingest_messages(
            db_session, [msg("<a@x>", at(2, 10), subject="Out of Office")], digest_sender="d@x.y"
        ).message_ids

        report = apply_filters(db_session, ids, rules=RULES, company_domains=COMPANY_DOMAINS)

        assert (report.system_notifications, report.thread_ids) == (1, [])
        assert thread_of(db_session, "<a@x>") is None

    def test_no_messages(self, db_session: Session) -> None:
        assert (
            apply_filters(db_session, [], rules=RULES, company_domains=COMPANY_DOMAINS).checked == 0
        )


class TestSyntheticSamples:
    def test_filters_match_manifest(self, db_session: Session) -> None:
        manifest = json.loads((SYNTHETIC_DIR / "manifest.json").read_text(encoding="utf-8"))
        config = manifest["config"]
        rules = FilterRules.from_settings(Settings(_env_file=None, **config["filters"]))
        db_session.add_all(MailGroup(**g) for g in config["groups"])
        db_session.flush()
        ids = ingest_messages(
            db_session, FileSource([SYNTHETIC_DIR]).fetch(), digest_sender=config["digest_sender"]
        ).message_ids
        assign_threads(db_session, ids, company_domains=config["company_domains"])

        report = apply_filters(
            db_session, ids, rules=rules, company_domains=config["company_domains"]
        )

        expected = {
            e["message_id"] or e["file"]: e for e in manifest["messages"] if e["filter"] != "loop"
        }
        kinds = {e["filter"] for e in expected.values()}
        counts = {k: sum(1 for e in expected.values() if e["filter"] == k) for k in kinds}
        assert report.system_notifications == counts["system_notification"]
        assert report.marketing == counts["marketing"]
        assert report.allowed == Counter(
            e["filter_rule"]
            for e in expected.values()
            if e["filter"] == "keep" and e["filter_rule"]
        )
        for row in db_session.scalars(select(Message)):
            key = row.rfc_message_id or row.source_ref.removeprefix(SYNTHETIC_DIR.as_posix() + "/")
            entry = expected[key]
            exclusion = row.exclusion
            if entry["filter"] == "keep":
                assert exclusion is None, key
                continue
            assert exclusion is not None, key
            assert (exclusion.kind, exclusion.rule) == (
                ExclusionKind(entry["filter"]),
                entry["filter_rule"],
            ), key
            assert row.thread is not None
            assert row.thread.last_customer_message_at is None
            assert row.thread.status == ThreadStatus(manifest["threads"][entry["thread"]]["status"])


def entry(action: FilterAction, target: FilterTarget, value: str) -> FilterEntry:
    return FilterEntry(action=action, target=target, value=value)


class TestStoredEntries:
    def test_add_to_the_environment_lists(self) -> None:
        allow, block = FilterAction.ALLOW, FilterAction.BLOCK
        merged = RULES.with_entries(
            [
                entry(allow, FilterTarget.DOMAIN, "contoso.example"),
                entry(allow, FilterTarget.SENDER, "news@promo.example"),
                entry(block, FilterTarget.DOMAIN, "spam.example"),
                entry(block, FilterTarget.SENDER, "bulk@x.example"),
                entry(block, FilterTarget.KEYWORD, "Flash sale"),
                entry(block, FilterTarget.KEYWORD, "限时特惠"),
            ]
        )

        assert merged.allowed_domains == {"northwind.example", "contoso.example"}
        assert merged.allowed_senders == {"vip@promo-blast.example", "news@promo.example"}
        assert merged.blocked_domains == {"promo-blast.example", "spam.example"}
        assert merged.blocked_senders == {"newsletter@deals.example", "bulk@x.example"}
        assert merged.blocked_keywords == ("限时特惠", "Limited time offer", "Flash sale")

    def test_no_entries_change_nothing(self) -> None:
        assert RULES.with_entries([]) == RULES

    def test_loaded_for_each_run(self, db_session: Session) -> None:
        assert load_filter_rules(db_session, RULES) == RULES

        db_session.add(entry(FilterAction.ALLOW, FilterTarget.SENDER, "news@promo.example"))
        db_session.flush()

        rules = load_filter_rules(db_session, RULES)
        assert "news@promo.example" in rules.allowed_senders
        assert evaluate(bulk(sender="news@promo.example"), rules) is None

    @pytest.mark.parametrize(
        ("action", "target", "value"),
        [
            (FilterAction.ALLOW, FilterTarget.KEYWORD, "sale"),
            (FilterAction.ALLOW, FilterTarget.SENDER, "News@promo.example"),
            (FilterAction.BLOCK, FilterTarget.DOMAIN, ""),
        ],
        ids=["allow_keyword", "uppercase", "empty"],
    )
    def test_constraints(
        self, db_session: Session, action: FilterAction, target: FilterTarget, value: str
    ) -> None:
        db_session.add(entry(action, target, value))

        with pytest.raises(IntegrityError):
            db_session.flush()
        db_session.rollback()

    def test_keywords_keep_their_case_and_entries_are_unique(self, db_session: Session) -> None:
        db_session.add(entry(FilterAction.BLOCK, FilterTarget.KEYWORD, "Flash Sale"))
        db_session.flush()
        db_session.add(entry(FilterAction.BLOCK, FilterTarget.KEYWORD, "Flash Sale"))

        with pytest.raises(IntegrityError):
            db_session.flush()
        db_session.rollback()


class TestRestore:
    def test_deletes_the_exclusion_cleans_and_refreshes(self, db_session: Session) -> None:
        run(
            db_session,
            msg("<q@x>", at(2, 9), subject="Automatic reply: away", body_text="Hi\n\n-- \nBob"),
        )
        apply_filters(
            db_session,
            [message_id(db_session, "<q@x>")],
            rules=RULES,
            company_domains=COMPANY_DOMAINS,
        )
        exclusion = db_session.scalars(select(Exclusion)).one()
        message = exclusion.message
        assert message.cleaned_body is None

        restored = restore_messages(
            db_session,
            [exclusion],
            company_domains=COMPANY_DOMAINS,
            cleaning=load_cleaning_rules(),
        )

        assert restored == [message.id]
        db_session.expire_all()
        assert db_session.scalar(select(Exclusion)) is None
        assert message.cleaned_body == "Hi"
        assert message.thread is not None
        assert message.thread.last_customer_message_at == message.internal_date

    def test_nothing_to_restore(self, db_session: Session) -> None:
        assert (
            restore_messages(
                db_session, [], company_domains=COMPANY_DOMAINS, cleaning=load_cleaning_rules()
            )
            == []
        )


def message_id(session: Session, rfc_message_id: str) -> int:
    return session.scalars(select(Message.id).where(Message.rfc_message_id == rfc_message_id)).one()
