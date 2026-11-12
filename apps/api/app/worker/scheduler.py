"""APScheduler setup: every scheduled job runs through `run_job`.

A failed run is retried after 2, 4, then 8 minutes, up to the job's `retries`, unless the
failure is not retryable. Retries live in memory only; a worker restart drops them.
"""

from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import structlog
from apscheduler.schedulers.base import BaseScheduler
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.base import BaseTrigger
from apscheduler.triggers.date import DateTrigger
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.digest.issue import retry_delay
from app.models.enums import JobStatus
from app.worker.alerts import JobAlerts
from app.worker.jobs import Job, JobContext, run_job

logger = structlog.get_logger(__name__)

# A run that starts this late, e.g. because the worker was down, still runs once.
MISFIRE_GRACE_SECONDS = 600


def _utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class ScheduledJob:
    # Also the advisory lock and `job_run.job_name`.
    name: str
    # Give cron triggers an explicit timezone: APScheduler applies the scheduler's only to
    # triggers added by alias.
    trigger: BaseTrigger
    job: Job
    retries: int = 0
    # Run once right after the worker starts instead of waiting for the first trigger.
    start_now: bool = False


class JobRunner:
    """The callable APScheduler invokes: runs the job, then schedules a retry or alerts."""

    def __init__(
        self,
        scheduler: BaseScheduler,
        engine: Engine,
        factory: sessionmaker[Session],
        *,
        alerts: JobAlerts | None = None,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self.scheduler = scheduler
        self.engine = engine
        self.factory = factory
        self.alerts = alerts
        self.clock = clock

    def __call__(self, scheduled: ScheduledJob, context: JobContext | None = None) -> None:
        context = context or JobContext(attempt=1, scheduled_at=self.clock())
        run = run_job(self.engine, self.factory, scheduled.name, scheduled.job, context=context)
        if run is None or run.status != JobStatus.FAILED:
            return
        if run.details.get("retryable", True) and context.attempt <= scheduled.retries:
            # The same delays as delivery retries, so a digest retry finds its failed
            # deliveries due.
            at = self.clock() + retry_delay(context.attempt)
            self.scheduler.add_job(
                self,
                DateTrigger(at),
                args=(scheduled, JobContext(context.attempt + 1, context.scheduled_at)),
                id=f"{scheduled.name}-retry",
                name=f"{scheduled.name} retry",
                replace_existing=True,
            )
            logger.info(
                "job_retry_scheduled",
                job=scheduled.name,
                attempt=context.attempt + 1,
                at=at.isoformat(),
            )
        if self.alerts is not None:
            self.alerts.notify(run)


def create_scheduler(
    engine: Engine,
    factory: sessionmaker[Session],
    jobs: Sequence[ScheduledJob],
    *,
    tz: ZoneInfo,
    alerts: JobAlerts | None = None,
    scheduler_cls: type[BaseScheduler] = BlockingScheduler,
) -> BaseScheduler:
    """A scheduler that never overlaps a job with itself and runs missed runs once."""
    duplicates = [name for name, n in Counter(j.name for j in jobs).items() if n > 1]
    if duplicates:
        raise ValueError(f"duplicate job names: {', '.join(sorted(duplicates))}")
    scheduler = scheduler_cls(
        timezone=tz,
        job_defaults={
            "max_instances": 1,
            "coalesce": True,
            "misfire_grace_time": MISFIRE_GRACE_SECONDS,
        },
    )
    runner = JobRunner(scheduler, engine, factory, alerts=alerts)
    for scheduled in jobs:
        options = {"next_run_time": datetime.now(tz)} if scheduled.start_now else {}
        scheduler.add_job(
            runner,
            scheduled.trigger,
            args=(scheduled,),
            id=scheduled.name,
            name=scheduled.name,
            **options,
        )
    return scheduler
