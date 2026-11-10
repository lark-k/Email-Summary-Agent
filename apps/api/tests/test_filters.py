import json
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.connectors import FileSource
from app.models import Exclusion, MailGroup, Message, Thread
from app.models.enums import ExclusionKind, ResultSource, ThreadStatus
from app.pipeline.filters import FilterRule, apply_filters, evaluate, system_notification
from app.pipeline.ingest import ingest_messages
from app.pipeline.threads import assign_threads
from tests.test_threads import COMPANY_DOMAINS, at, internal, msg, reply, run, thread_of

SYNTHETIC_DIR = Path(__file__).resolve().parents[3] / "evals" / "samples" / "synthetic"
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
        assert evaluate(message) is None


def exclusion_of(session: Session, message_id: str) -> Exclusion | None:
    return session.scalar(
        select(Exclusion).join(Message).where(Message.rfc_message_id == message_id)
    )


def filtered(session: Session, *items: Any):
    report = run(session, *items)
    ids = session.scalars(select(Message.id).where(Message.thread_id.in_(report.thread_ids)))
    return apply_filters(session, ids, company_domains=COMPANY_DOMAINS)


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
        again = apply_filters(db_session, ids, company_domains=COMPANY_DOMAINS)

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

        report = apply_filters(db_session, [message_id], company_domains=COMPANY_DOMAINS)

        assert report.checked == 0
        row = exclusion_of(db_session, "<a@x>")
        assert row is not None
        assert (row.rule, row.source) == ("manual", ResultSource.ANNOTATION_OVERRIDE)

    def test_unthreaded_mail_is_marked_too(self, db_session: Session) -> None:
        ids = ingest_messages(
            db_session, [msg("<a@x>", at(2, 10), subject="Out of Office")], digest_sender="d@x.y"
        ).message_ids

        report = apply_filters(db_session, ids, company_domains=COMPANY_DOMAINS)

        assert (report.system_notifications, report.thread_ids) == (1, [])
        assert thread_of(db_session, "<a@x>") is None

    def test_no_messages(self, db_session: Session) -> None:
        assert apply_filters(db_session, [], company_domains=COMPANY_DOMAINS).checked == 0


class TestSyntheticSamples:
    def test_system_notifications_match_manifest(self, db_session: Session) -> None:
        manifest = json.loads((SYNTHETIC_DIR / "manifest.json").read_text(encoding="utf-8"))
        config = manifest["config"]
        db_session.add_all(MailGroup(**g) for g in config["groups"])
        db_session.flush()
        ids = ingest_messages(
            db_session, FileSource([SYNTHETIC_DIR]).fetch(), digest_sender=config["digest_sender"]
        ).message_ids
        assign_threads(db_session, ids, company_domains=config["company_domains"])

        report = apply_filters(db_session, ids, company_domains=config["company_domains"])

        expected = {
            e["message_id"] or e["file"]: e for e in manifest["messages"] if e["filter"] != "loop"
        }
        notifications = [e for e in expected.values() if e["filter"] == "system_notification"]
        assert report.system_notifications == len(notifications)
        for row in db_session.scalars(select(Message)):
            key = row.rfc_message_id or row.source_ref.removeprefix(SYNTHETIC_DIR.as_posix() + "/")
            entry = expected[key]
            exclusion = exclusion_of(db_session, row.rfc_message_id) if row.rfc_message_id else None
            if entry["filter"] == "system_notification":
                assert exclusion is not None, key
                assert (exclusion.kind, exclusion.rule) == (
                    ExclusionKind.SYSTEM_NOTIFICATION,
                    entry["filter_rule"],
                ), key
                assert row.thread is not None
                assert row.thread.last_customer_message_at is None
                assert row.thread.status == ThreadStatus(
                    manifest["threads"][entry["thread"]]["status"]
                )
            else:
                assert exclusion is None, key
