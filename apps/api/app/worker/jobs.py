"""Job runs: one execution of a job under a Postgres advisory lock, recorded in `job_run`.

The lock is session-level, taken on its own autocommit connection and held for the whole
run, so a job runs at most once at a time however many workers are started. Postgres
releases it when the connection drops, so a crashed worker never blocks a job. A run that
finds the lock taken is skipped without a record. Rows a crashed worker left `running` are
closed as interrupted by the next run of the same job, which holds the lock.
"""

import hashlib
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from time import perf_counter
from typing import Any

import structlog
from sqlalchemy import Engine, func, text, update
from sqlalchemy.orm import Session, sessionmaker

from app.core.db import session_scope
from app.models import JobRun
from app.models.enums import JobStatus

logger = structlog.get_logger(__name__)

INTERRUPTED = "interrupted"
UNEXPECTED_ERROR = "unexpected_error"
LOCK_NAMESPACE = "email-digest-agent:job:"


@dataclass(frozen=True, slots=True)
class JobResult:
    # Items the job handled, e.g. messages synced or digests sent.
    processed: int = 0
    # Per-step counts, stored in `job_run.details` together with the duration.
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class JobContext:
    attempt: int
    # When the first attempt started; retries keep it, so they cover the same period.
    scheduled_at: datetime


class JobError(Exception):
    """A failure the job reports by code; `detail` must not quote mail content.

    `result` keeps the counts of a job that failed part way; a non-retryable failure is
    not retried and alerts at once.
    """

    def __init__(
        self,
        code: str,
        detail: str | None = None,
        *,
        retryable: bool = True,
        result: JobResult | None = None,
    ) -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail
        self.retryable = retryable
        self.result = result


Job = Callable[[JobContext], JobResult]


def _utcnow() -> datetime:
    return datetime.now(UTC)


def lock_key(job_name: str) -> int:
    """Stable signed 64-bit advisory lock key of a job."""
    digest = hashlib.sha256(f"{LOCK_NAMESPACE}{job_name}".encode()).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


@contextmanager
def job_lock(engine: Engine, job_name: str) -> Iterator[bool]:
    """Yields whether the job's lock was acquired; it is held until the block exits."""
    key = lock_key(job_name)
    with engine.connect() as connection:
        connection.execution_options(isolation_level="AUTOCOMMIT")
        acquired = bool(connection.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": key}))
        try:
            yield acquired
        finally:
            if acquired:
                try:
                    connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})
                except Exception:
                    # A pooled connection must never keep the lock.
                    connection.invalidate()
                    raise


def run_job(
    engine: Engine,
    factory: sessionmaker[Session],
    job_name: str,
    job: Job,
    *,
    context: JobContext | None = None,
) -> JobRun | None:
    """Run `job` unless it is already running; the recorded run, or None when skipped.

    A failed run has `details["retryable"]`.
    """
    context = context or JobContext(attempt=1, scheduled_at=_utcnow())
    with job_lock(engine, job_name) as acquired:
        if not acquired:
            logger.info("job_skipped", job=job_name, reason="locked")
            return None
        with session_scope(factory) as session:
            _close_interrupted(session, job_name)
            run = JobRun(job_name=job_name, attempt=context.attempt)
            session.add(run)
            session.flush()
        with structlog.contextvars.bound_contextvars(job=job_name, job_run_id=run.id):
            logger.info("job_started", attempt=context.attempt)
            started = perf_counter()
            result = JobResult()
            error: JobError | None = None
            try:
                result = job(context)
            except JobError as exc:
                error = exc
                result = exc.result or result
            except Exception as exc:
                # The exception text could quote mail content, so only its type is kept.
                error = JobError(UNEXPECTED_ERROR, type(exc).__name__)
            duration_ms = round((perf_counter() - started) * 1000)
            with session_scope(factory) as session:
                run = _finish(session, run.id, result, error, duration_ms)
            (logger.error if error else logger.info)(
                "job_finished",
                status=run.status.value,
                processed=run.processed_count,
                duration_ms=duration_ms,
                error_code=run.error_code,
            )
        return run


def _finished_now() -> Any:
    return func.greatest(func.now(), JobRun.started_at)


def _close_interrupted(session: Session, job_name: str) -> None:
    closed = session.execute(
        update(JobRun)
        .where(JobRun.job_name == job_name, JobRun.status == JobStatus.RUNNING)
        .values(status=JobStatus.FAILED, finished_at=_finished_now(), error_code=INTERRUPTED)
    ).rowcount
    if closed:
        logger.warning("job_runs_interrupted", job=job_name, count=closed)


def _finish(
    session: Session,
    run_id: int,
    result: JobResult,
    error: JobError | None,
    duration_ms: int,
) -> JobRun:
    run = session.get_one(JobRun, run_id)
    run.finished_at = _finished_now()
    run.processed_count = result.processed
    details = {**result.details, "duration_ms": duration_ms}
    if error is None:
        run.status = JobStatus.SUCCEEDED
    else:
        run.status = JobStatus.FAILED
        run.error_code = error.code
        run.error_detail = error.detail
        details["retryable"] = error.retryable
    run.details = details
    session.flush()
    session.refresh(run)
    return run
