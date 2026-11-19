from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Category, Delivery, Digest, JobRun, MailGroup, RecipientRule
from app.models.enums import (
    DeliveryStatus,
    DigestLanguage,
    DigestPeriod,
    DigestStatus,
    JobStatus,
)

# 2026-11-02 00:00 Asia/Shanghai, as UTC.
DAY_START = datetime(2026, 11, 1, 16, 0, tzinfo=UTC)
DAY_END = DAY_START + timedelta(days=1)


def make_rule(**overrides: Any) -> RecipientRule:
    values: dict[str, Any] = {
        "name": "Daily to sales",
        "period": DigestPeriod.DAILY,
        "recipients": ["lead@example.com"],
    }
    values.update(overrides)
    return RecipientRule(**values)


def make_digest(rule: RecipientRule, **overrides: Any) -> Digest:
    values: dict[str, Any] = {
        "recipient_rule": rule,
        "period": DigestPeriod.DAILY,
        "period_start": DAY_START,
        "period_end": DAY_END,
        "language": DigestLanguage.EN,
    }
    values.update(overrides)
    return Digest(**values)


def flush(session: Session, *objects: object) -> None:
    session.add_all(objects)
    session.flush()


def expect_integrity_error(session: Session, *objects: object) -> None:
    with pytest.raises(IntegrityError):
        flush(session, *objects)
    session.rollback()


class TestRecipientRule:
    def test_defaults(self, db_session: Session) -> None:
        rule = make_rule()
        flush(db_session, rule)

        assert rule.language is DigestLanguage.EN
        assert rule.skip_if_empty is False
        assert rule.enabled is True
        assert rule.include_unassigned is False
        assert rule.groups == []
        assert rule.categories == []
        assert rule.customers == []

    def test_scope_references_group_and_category(self, db_session: Session) -> None:
        group = MailGroup(address="sales@example.com", name="Sales")
        quote = db_session.scalars(select(Category).where(Category.code == "quote_new")).one()
        rule = make_rule(groups=[group], categories=[quote], language=DigestLanguage.ZH_CN)
        flush(db_session, rule)
        db_session.expire(rule)

        assert rule.groups == [group]
        assert rule.categories == [quote]
        assert rule.language is DigestLanguage.ZH_CN

    def test_requires_at_least_one_recipient(self, db_session: Session) -> None:
        expect_integrity_error(db_session, make_rule(recipients=[]))

    def test_language_rejects_unknown_code(self, db_session: Session) -> None:
        rule = make_rule()
        flush(db_session, rule)

        with pytest.raises(IntegrityError):
            db_session.execute(
                text("UPDATE recipient_rule SET language = 'fr' WHERE id = :id"), {"id": rule.id}
            )

    def test_group_in_use_cannot_be_deleted(self, db_session: Session) -> None:
        group = MailGroup(address="support@example.com", name="Support")
        flush(db_session, make_rule(groups=[group]))

        with pytest.raises(IntegrityError):
            db_session.execute(text("DELETE FROM mail_group WHERE id = :id"), {"id": group.id})


class TestDigest:
    def test_defaults(self, db_session: Session) -> None:
        digest = make_digest(make_rule())
        flush(db_session, digest)

        assert digest.revision == 1
        assert digest.status is DigestStatus.DRAFT
        assert digest.effective_config_id is None
        assert digest.deliveries == []

    def test_same_period_rule_and_revision_is_rejected(self, db_session: Session) -> None:
        rule = make_rule()
        flush(db_session, make_digest(rule))

        expect_integrity_error(db_session, make_digest(rule))

    def test_new_revision_of_same_period_is_allowed(self, db_session: Session) -> None:
        rule = make_rule()
        flush(db_session, make_digest(rule), make_digest(rule, revision=2))

        assert db_session.scalar(select(func.count()).select_from(Digest)) == 2

    def test_other_rule_or_period_is_independent(self, db_session: Session) -> None:
        rule, other_rule = make_rule(), make_rule(name="Daily to support")
        flush(
            db_session,
            make_digest(rule),
            make_digest(other_rule),
            make_digest(rule, period_start=DAY_END, period_end=DAY_END + timedelta(days=1)),
        )

        assert db_session.scalar(select(func.count()).select_from(Digest)) == 3

    def test_period_must_end_after_start(self, db_session: Session) -> None:
        expect_integrity_error(
            db_session, make_digest(make_rule(), period_start=DAY_END, period_end=DAY_END)
        )

    def test_revision_starts_at_one(self, db_session: Session) -> None:
        expect_integrity_error(db_session, make_digest(make_rule(), revision=0))

    def test_rule_with_digests_cannot_be_deleted(self, db_session: Session) -> None:
        rule = make_rule()
        flush(db_session, make_digest(rule))

        with pytest.raises(IntegrityError):
            db_session.execute(text("DELETE FROM recipient_rule WHERE id = :id"), {"id": rule.id})


class TestDelivery:
    def test_defaults(self, db_session: Session) -> None:
        delivery = Delivery(digest=make_digest(make_rule()), recipient="lead@example.com")
        flush(db_session, delivery)

        assert delivery.status is DeliveryStatus.PENDING
        assert delivery.attempts == 0
        assert delivery.provider_message_id is None

    def test_one_delivery_per_digest_and_recipient(self, db_session: Session) -> None:
        digest = make_digest(make_rule())
        flush(db_session, Delivery(digest=digest, recipient="lead@example.com"))

        expect_integrity_error(
            db_session, Delivery(digest_id=digest.id, recipient="lead@example.com")
        )

    def test_same_recipient_on_new_revision_is_a_new_delivery(self, db_session: Session) -> None:
        rule = make_rule()
        first, second = make_digest(rule), make_digest(rule, revision=2)
        flush(
            db_session,
            Delivery(digest=first, recipient="lead@example.com"),
            Delivery(digest=second, recipient="lead@example.com"),
        )

        assert db_session.scalar(select(func.count()).select_from(Delivery)) == 2

    def test_attempts_cannot_be_negative(self, db_session: Session) -> None:
        expect_integrity_error(
            db_session,
            Delivery(digest=make_digest(make_rule()), recipient="lead@example.com", attempts=-1),
        )

    def test_deleting_digest_removes_deliveries(self, db_session: Session) -> None:
        digest = make_digest(make_rule())
        flush(db_session, Delivery(digest=digest, recipient="a@example.com"))

        db_session.execute(text("DELETE FROM digest WHERE id = :id"), {"id": digest.id})

        assert db_session.scalar(select(func.count()).select_from(Delivery)) == 0


class TestJobRun:
    def test_defaults(self, db_session: Session) -> None:
        run = JobRun(job_name="sync")
        flush(db_session, run)
        db_session.refresh(run)

        assert run.status is JobStatus.RUNNING
        assert run.attempt == 1
        assert run.processed_count == 0
        assert run.details == {}
        assert run.started_at is not None
        assert run.finished_at is None

    def test_finish_cannot_precede_start(self, db_session: Session) -> None:
        expect_integrity_error(
            db_session,
            JobRun(job_name="sync", started_at=DAY_END, finished_at=DAY_START),
        )

    def test_status_rejects_unknown_code(self, db_session: Session) -> None:
        run = JobRun(job_name="sync")
        flush(db_session, run)

        with pytest.raises(IntegrityError):
            db_session.execute(
                text("UPDATE job_run SET status = 'paused' WHERE id = :id"), {"id": run.id}
            )

    def test_runs_are_listed_per_job_newest_first(self, db_session: Session) -> None:
        flush(
            db_session,
            JobRun(job_name="sync", started_at=DAY_START),
            JobRun(job_name="sync", started_at=DAY_END),
            JobRun(job_name="daily_digest", started_at=DAY_END),
        )

        started = db_session.scalars(
            select(JobRun.started_at)
            .where(JobRun.job_name == "sync")
            .order_by(JobRun.started_at.desc())
        ).all()

        assert started == [DAY_END, DAY_START]
