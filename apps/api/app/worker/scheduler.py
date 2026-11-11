"""APScheduler setup: every scheduled job runs through `run_job`."""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from apscheduler.schedulers.base import BaseScheduler
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.base import BaseTrigger
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.worker.jobs import Job, run_job

# A run that starts this late, e.g. because the worker was down, still runs once.
MISFIRE_GRACE_SECONDS = 600


@dataclass(frozen=True, slots=True)
class ScheduledJob:
    # Also the advisory lock and `job_run.job_name`.
    name: str
    # Give cron triggers an explicit timezone: APScheduler applies the scheduler's only to
    # triggers added by alias.
    trigger: BaseTrigger
    job: Job


def create_scheduler(
    engine: Engine,
    factory: sessionmaker[Session],
    jobs: Sequence[ScheduledJob],
    *,
    tz: ZoneInfo,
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
    for scheduled in jobs:
        scheduler.add_job(
            run_job,
            scheduled.trigger,
            args=(engine, factory, scheduled.name, scheduled.job),
            id=scheduled.name,
            name=scheduled.name,
        )
    return scheduler
