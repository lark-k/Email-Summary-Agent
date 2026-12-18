"""The worker's scheduled jobs: sync, classify, send, and the daily and weekly digests.

A digest job first runs a sync of its own, waiting while a scheduled sync holds the lock,
then runs classification until no thread is pending, then finalizes the period's digests
under the sync lock and sends them. Sync and classification share `DIGEST_WAIT_MINUTES`;
past it nothing is sent and the job fails without retry, for an admin to run again.
Deliveries that fail are retried with the job; a digest that ran out of attempts needs a
new revision. The digest jobs move when an admin changes the send time in the console.
"""

import time
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from datetime import time as dt_time
from typing import Any
from zoneinfo import ZoneInfo

import structlog
from apscheduler.schedulers.base import BaseScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.connectors import GmailSyncError, MailSource, create_mail_source
from app.core.config import Settings
from app.core.console_settings import load_send_time
from app.core.db import session_scope
from app.delivery import EmailSender, create_email_sender
from app.digest.issue import DELIVERY_FAILED, issue_digests, send_digest, send_pending
from app.digest.periods import previous_business_day, previous_week_start
from app.learning.configs import processing_config
from app.learning.embeddings import embed_configured_examples
from app.learning.suggestions import mine_suggestions
from app.llm import Classifier, LLMClient, create_classifier, create_llm_client
from app.models import EffectiveConfig
from app.models.enums import DigestPeriod, DigestStatus, JobStatus
from app.pipeline.classify import threads_to_classify
from app.pipeline.dispatch import dispatch
from app.pipeline.dispatch import enabled as dispatch_enabled
from app.pipeline.run import PipelineConfig, PipelineReport, classify_pending, prepare_messages
from app.worker.jobs import Job, JobContext, JobError, JobResult, job_lock, run_job
from app.worker.scheduler import ScheduledJob

SYNC = "sync"
CLASSIFY = "classify"
LICENSE_DISPATCH = "license_dispatch"
SEND = "send"
MINE_SUGGESTIONS = "mine_suggestions"
EMBED_EXAMPLES = "embed_examples"
RETAIN = "retain"
DAILY_DIGEST = "daily_digest"
WEEKLY_DIGEST = "weekly_digest"
DIGEST_RETRIES = 3
POLL_SECONDS = 30.0
# Not a job: it never runs through `run_job` or writes `job_run`.
SEND_TIME_WATCH = "send_time_watch"
SEND_TIME_CHECK_SECONDS = 60

logger = structlog.get_logger(__name__)

TOKEN_BUDGET_EXHAUSTED = "token_budget_exhausted"
CLASSIFICATION_FAILED = "classification_failed"
SYNC_FAILED = "sync_failed"
GMAIL_BACKFILL_PAUSED = "gmail_backfill_paused"
DIGEST_WAIT_TIMEOUT = "digest_wait_timeout"
DELIVERY_INCOMPLETE = "delivery_incomplete"


def _utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(slots=True)
class WorkerServices:
    settings: Settings
    engine: Engine
    factory: sessionmaker[Session]
    source: MailSource
    sender: EmailSender
    config: PipelineConfig
    clock: Callable[[], datetime] = field(default=_utcnow)
    sleep: Callable[[float], None] = field(default=time.sleep)
    poll_seconds: float = POLL_SECONDS

    @classmethod
    def from_settings(
        cls, settings: Settings, engine: Engine, factory: sessionmaker[Session]
    ) -> "WorkerServices":
        """Raises ValueError for a configuration the worker cannot run with."""
        with ExitStack() as cleanup:
            source = create_mail_source(settings, factory)
            cleanup.callback(source.close)
            sender = create_email_sender(settings, factory)
            cleanup.callback(sender.close)
            config = PipelineConfig.from_settings(settings)
            # Validate the initial snapshot at startup. Each job opens its own clients.
            with _classification_clients(settings, factory):
                pass
            cleanup.pop_all()
        return cls(settings, engine, factory, source, sender, config)

    def close(self) -> None:
        self.source.close()
        self.sender.close()


@contextmanager
def _classification_clients(
    settings: Settings, factory: sessionmaker[Session]
) -> Iterator[tuple[EffectiveConfig, LLMClient, Classifier | None]]:
    with session_scope(factory) as session:
        effective = processing_config(session, settings)
    with ExitStack() as cleanup:
        client = create_llm_client(settings, factory, effective_config=effective.snapshot)
        cleanup.callback(client.close)
        classifier = create_classifier(settings, effective.snapshot)
        if classifier is not None:
            cleanup.callback(classifier.close)
        yield effective, client, classifier


def _steps(report: PipelineReport) -> dict[str, Any]:
    return {
        "steps": {
            s.name: {"processed": s.processed, "duration_ms": s.duration_ms, **s.counts}
            for s in report.steps
        }
    }


def sync_job(services: WorkerServices) -> Job:
    """Fetch new mail, then thread, filter and clean; processed counts new messages."""

    def run(context: JobContext) -> JobResult:
        try:
            report = prepare_messages(
                services.factory, services.source.fetch(), config=services.config
            )
        except GmailSyncError as exc:
            raise JobError(SYNC_FAILED, exc.code) from exc
        progress = services.source.finish_sync()
        details = _steps(report)
        if progress:
            details["gmail"] = progress
        result = JobResult(processed=report.ingest.stored, details=details)
        if progress and progress.get("paused") is True:
            raise JobError(
                GMAIL_BACKFILL_PAUSED,
                "listing stopped at the page or time limit; the next sync resumes",
                result=result,
            )
        return result

    return run


def classify_job(services: WorkerServices) -> Job:
    """Classify pending threads and set priorities; processed counts classified threads.

    Fails when the token budget ran out or threads failed, so a lasting problem alerts.
    """

    def run(context: JobContext) -> JobResult:
        with ExitStack() as clients:
            try:
                effective, client, classifier = clients.enter_context(
                    _classification_clients(services.settings, services.factory)
                )
            except ValueError as exc:
                raise JobError(
                    CLASSIFICATION_FAILED, "model clients could not be configured"
                ) from exc
            report = classify_pending(
                services.factory,
                config=services.config,
                client=client,
                classifier=classifier,
                effective=effective,
            )
        c = report.classification
        result = JobResult(processed=c.classified, details=_steps(report))
        if c.budget_exhausted:
            raise JobError(TOKEN_BUDGET_EXHAUSTED, result=result)
        failed = c.failed + c.license_failed + len(report.failed_threads)
        if failed:
            raise JobError(CLASSIFICATION_FAILED, f"{failed} threads failed", result=result)
        return result

    return run


def digest_job(services: WorkerServices, period: DigestPeriod) -> Job:
    def run(context: JobContext) -> JobResult:
        s = services
        tz = s.settings.tz
        day: date = (
            previous_business_day(context.scheduled_at, tz)
            if period == DigestPeriod.DAILY
            else previous_week_start(context.scheduled_at, tz)
        )
        deadline = s.clock() + timedelta(minutes=s.settings.digest_wait_minutes)
        details: dict[str, Any] = {"day": day.isoformat()}
        _sync_before_digest(s, deadline, details)
        while True:
            _wait_for_classification(s, deadline, details)
            # Late additions rely on no sync running while a digest is finalized.
            with job_lock(s.engine, SYNC) as held:
                ids = _issue_if_classified(s, period, day) if held else None
            if ids is not None:
                break
            _check_deadline(s, deadline, details, "sync did not finish in time")
            if not held:
                s.sleep(s.poll_seconds)

        statuses = Counter(
            send_digest(
                s.factory, i, s.sender, sender_address=s.settings.digest_sender, clock=s.clock
            )
            for i in ids
        )
        details.update(
            digests=len(ids),
            sent=statuses[DigestStatus.SENT],
            unsent=statuses[DigestStatus.FINALIZED],
            failed=statuses[DigestStatus.FAILED],
        )
        result = JobResult(processed=len(ids), details=details)
        if statuses[DigestStatus.FAILED]:
            raise JobError(
                DELIVERY_FAILED,
                f"{statuses[DigestStatus.FAILED]} digests failed",
                retryable=False,
                result=result,
            )
        if statuses[DigestStatus.FINALIZED]:
            raise JobError(
                DELIVERY_INCOMPLETE,
                f"{statuses[DigestStatus.FINALIZED]} digests not fully delivered",
                result=result,
            )
        return result

    return run


def send_job(services: WorkerServices) -> Job:
    """Deliver finalized digests not out yet; processed counts the digests attempted.

    This sends revisions an admin resent and picks up deliveries a digest job left, also
    after a worker restart. Fails without retry when a digest ran out of attempts.
    """

    def run(context: JobContext) -> JobResult:
        s = services
        statuses = Counter(
            send_pending(
                s.factory, s.sender, sender_address=s.settings.digest_sender, clock=s.clock
            ).values()
        )
        result = JobResult(
            processed=statuses.total(),
            details={
                "digests": statuses.total(),
                "sent": statuses[DigestStatus.SENT],
                "unsent": statuses[DigestStatus.FINALIZED],
                "failed": statuses[DigestStatus.FAILED],
            },
        )
        if statuses[DigestStatus.FAILED]:
            raise JobError(
                DELIVERY_FAILED,
                f"{statuses[DigestStatus.FAILED]} digests failed",
                retryable=False,
                result=result,
            )
        return result

    return run


def _check_deadline(
    s: WorkerServices, deadline: datetime, details: dict[str, Any], detail: str
) -> None:
    if s.clock() >= deadline:
        raise JobError(
            DIGEST_WAIT_TIMEOUT, detail, retryable=False, result=JobResult(details=details)
        )


def _issue_if_classified(s: WorkerServices, period: DigestPeriod, day: date) -> list[int] | None:
    """Finalize the period's digests unless mail synced since is still unclassified."""
    with session_scope(s.factory) as session:
        if threads_to_classify(session):
            return None
        digests = issue_digests(
            session,
            period,
            day,
            tz=s.settings.tz,
            console_url=s.settings.console_base_url,
            settings=s.settings,
            now=s.clock(),
        )
        return [d.id for d in digests]


def _sync_before_digest(s: WorkerServices, deadline: datetime, details: dict[str, Any]) -> None:
    job = sync_job(s)
    while (run := run_job(s.engine, s.factory, SYNC, job)) is None:
        _check_deadline(s, deadline, details, "sync did not finish in time")
        s.sleep(s.poll_seconds)
    details["sync_run_id"] = run.id
    if run.status == JobStatus.FAILED:
        raise JobError(SYNC_FAILED, run.error_code, result=JobResult(details=details))


def _wait_for_classification(
    s: WorkerServices, deadline: datetime, details: dict[str, Any]
) -> None:
    job = classify_job(s)
    details["classify_runs"] = 0
    while True:
        with session_scope(s.factory) as session:
            pending = len(threads_to_classify(session))
        if not pending:
            details.pop("pending_threads", None)
            return
        details["pending_threads"] = pending
        _check_deadline(s, deadline, details, f"{pending} threads still unclassified")
        run = run_job(s.engine, s.factory, CLASSIFY, job)
        if run is not None:
            details["classify_runs"] += 1
        if run is None or run.status == JobStatus.FAILED or run.processed_count == 0:
            s.sleep(s.poll_seconds)


def send_time(services: WorkerServices) -> dt_time:
    """The digest send time saved in the console, else the one from the environment."""
    with session_scope(services.factory) as session:
        return load_send_time(session, services.settings.digest_send_time)


def digest_triggers(at: dt_time, tz: ZoneInfo) -> dict[str, CronTrigger]:
    return {
        DAILY_DIGEST: CronTrigger(hour=at.hour, minute=at.minute, timezone=tz),
        WEEKLY_DIGEST: CronTrigger(day_of_week="mon", hour=at.hour, minute=at.minute, timezone=tz),
    }


def suggestion_job(services: WorkerServices) -> Job:
    def run(context: JobContext) -> JobResult:
        with session_scope(services.factory) as session:
            counts = mine_suggestions(session, services.settings, now=context.scheduled_at)
        return JobResult(processed=counts["created"], details=counts)

    return run


def embed_job(services: WorkerServices) -> Job:
    """Recompute example vectors that are missing or were built for another model."""

    def run(context: JobContext) -> JobResult:
        with session_scope(services.factory) as session:
            count = embed_configured_examples(session, services.settings)
        return JobResult(processed=count, details={"embedded": count})

    return run


def retain_job(services: WorkerServices) -> Job:
    """Drop expired bodies, example text, evaluation text and log details."""

    def run(context: JobContext) -> JobResult:
        from app.learning.retention import apply_retention

        with session_scope(services.factory) as session:
            counts = apply_retention(session, services.settings, now=context.scheduled_at)
        return JobResult(processed=sum(counts.values()), details=counts)

    return run


def license_dispatch_job(services: WorkerServices) -> Job:
    def run(context: JobContext) -> JobResult:
        counts = dispatch(services.factory, services.settings)
        return JobResult(
            processed=counts.get("delivered", 0) + counts.get("refreshed", 0), details=counts
        )

    return run


def default_jobs(services: WorkerServices, at: dt_time | None = None) -> list[ScheduledJob]:
    """The worker's jobs; digests go out at `at`, by default the current send time."""
    settings = services.settings
    tz = settings.tz
    triggers = digest_triggers(at or send_time(services), tz)
    jobs = [
        ScheduledJob(
            RETAIN,
            CronTrigger(hour=4, minute=15, timezone=tz),
            retain_job(services),
        ),
        ScheduledJob(
            EMBED_EXAMPLES,
            IntervalTrigger(minutes=settings.embedding_interval_minutes, timezone=tz),
            embed_job(services),
        ),
        ScheduledJob(
            MINE_SUGGESTIONS,
            CronTrigger(
                hour=settings.suggestion_hour, minute=settings.suggestion_minute, timezone=tz
            ),
            suggestion_job(services),
            retries=3,
        ),
        ScheduledJob(
            SYNC,
            IntervalTrigger(minutes=settings.sync_interval_minutes, timezone=tz),
            sync_job(services),
            start_now=True,
        ),
        ScheduledJob(
            CLASSIFY,
            IntervalTrigger(minutes=settings.classify_interval_minutes, timezone=tz),
            classify_job(services),
            start_now=True,
        ),
        ScheduledJob(
            SEND,
            IntervalTrigger(minutes=settings.send_interval_minutes, timezone=tz),
            send_job(services),
            start_now=True,
        ),
        ScheduledJob(
            DAILY_DIGEST,
            triggers[DAILY_DIGEST],
            digest_job(services, DigestPeriod.DAILY),
            retries=DIGEST_RETRIES,
        ),
        ScheduledJob(
            WEEKLY_DIGEST,
            triggers[WEEKLY_DIGEST],
            digest_job(services, DigestPeriod.WEEKLY),
            retries=DIGEST_RETRIES,
        ),
    ]
    if dispatch_enabled(settings):
        jobs.append(
            ScheduledJob(
                LICENSE_DISPATCH,
                IntervalTrigger(seconds=15, timezone=tz),
                license_dispatch_job(services),
                start_now=True,
            )
        )
    return jobs


class SendTimeWatch:
    """Moves the digest jobs when an admin changes the send time, without a restart."""

    def __init__(self, services: WorkerServices, scheduler: BaseScheduler, at: dt_time) -> None:
        self.services = services
        self.scheduler = scheduler
        # The time the digest jobs are scheduled at.
        self.at = at

    def __call__(self) -> None:
        at = send_time(self.services)
        if at == self.at:
            return
        for name, trigger in digest_triggers(at, self.services.settings.tz).items():
            self.scheduler.reschedule_job(name, trigger=trigger)
        logger.info(
            "digest_send_time_changed", previous=self.at.isoformat(), send_time=at.isoformat()
        )
        self.at = at


def watch_send_time(services: WorkerServices, scheduler: BaseScheduler, at: dt_time) -> None:
    """Check the send time every minute; `at` is the time `default_jobs` scheduled."""
    scheduler.add_job(
        SendTimeWatch(services, scheduler, at),
        IntervalTrigger(seconds=SEND_TIME_CHECK_SECONDS, timezone=services.settings.tz),
        id=SEND_TIME_WATCH,
        name=SEND_TIME_WATCH,
    )
