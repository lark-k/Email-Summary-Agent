from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.delivery import SendError
from app.models import JobRun
from app.models.enums import JobStatus
from app.worker import (
    JobAlerts,
    JobContext,
    JobError,
    JobResult,
    ScheduledJob,
    create_scheduler,
    job_lock,
    lock_key,
    run_job,
)
from app.worker.alerts import consecutive_failures
from app.worker.jobs import INTERRUPTED, UNEXPECTED_ERROR
from app.worker.main import EXIT_ERROR, EXIT_OK, main
from app.worker.scheduler import MISFIRE_GRACE_SECONDS, JobRunner
from tests.test_digest_issue import Memory

TZ = ZoneInfo("Asia/Shanghai")
NOW = datetime(2026, 11, 12, 0, 0, tzinfo=UTC)
CONSOLE = "https://console.example.com"


@pytest.fixture
def factory(db_session: Session) -> sessionmaker[Session]:
    """Sessions on the test connection, so job run records are rolled back after the test."""
    return sessionmaker(
        bind=db_session.connection(),
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
    )


def runs(session: Session, job_name: str = "sync") -> list[JobRun]:
    session.expire_all()
    return list(
        session.scalars(select(JobRun).where(JobRun.job_name == job_name).order_by(JobRun.id))
    )


def succeed(context: JobContext) -> JobResult:
    return JobResult(processed=3, details={"stored": 2, "duplicates": 1})


def fail(context: JobContext) -> JobResult:
    raise JobError("boom", "it broke")


def fail_for_good(context: JobContext) -> JobResult:
    raise JobError("delivery_failed", retryable=False)


class TestLockKey:
    def test_is_stable_and_differs_per_job(self) -> None:
        assert lock_key("sync") == lock_key("sync")
        assert lock_key("sync") != lock_key("daily_digest")

    def test_fits_a_signed_bigint(self) -> None:
        for name in ("sync", "daily_digest", "weekly_digest", "x" * 200):
            assert -(2**63) <= lock_key(name) < 2**63


class TestJobLock:
    def test_second_holder_is_refused_until_release(self, db_engine: Engine) -> None:
        with job_lock(db_engine, "sync") as first:
            assert first
            with job_lock(db_engine, "sync") as second:
                assert not second
        with job_lock(db_engine, "sync") as again:
            assert again

    def test_jobs_lock_independently(self, db_engine: Engine) -> None:
        with job_lock(db_engine, "sync") as sync, job_lock(db_engine, "daily_digest") as daily:
            assert sync and daily

    def test_holder_connection_does_not_keep_a_transaction_open(self, db_engine: Engine) -> None:
        unsigned = lock_key("sync") & (2**64 - 1)
        with job_lock(db_engine, "sync"), db_engine.connect() as observer:
            state = observer.scalar(
                text(
                    "SELECT a.state FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid "
                    "WHERE l.locktype = 'advisory' AND l.granted AND l.objsubid = 1 "
                    "AND l.classid = :classid AND l.objid = :objid"
                ),
                {"classid": unsigned >> 32, "objid": unsigned & 0xFFFFFFFF},
            )

        assert state == "idle"

    def test_released_when_the_block_raises(self, db_engine: Engine) -> None:
        with pytest.raises(RuntimeError), job_lock(db_engine, "sync"):
            raise RuntimeError("boom")
        with job_lock(db_engine, "sync") as acquired:
            assert acquired


class TestRunJob:
    def test_records_a_successful_run(
        self, db_engine: Engine, factory: sessionmaker[Session], db_session: Session
    ) -> None:
        run = run_job(db_engine, factory, "sync", succeed)

        assert run is not None
        assert run.status is JobStatus.SUCCEEDED
        assert run.processed_count == 3
        assert run.details["stored"] == 2
        assert run.details["duplicates"] == 1
        assert run.details["duration_ms"] >= 0
        assert "retryable" not in run.details
        assert run.finished_at is not None and run.finished_at >= run.started_at
        assert run.error_code is None and run.error_detail is None
        assert [r.id for r in runs(db_session)] == [run.id]

    def test_passes_the_context_and_records_the_attempt(
        self, db_engine: Engine, factory: sessionmaker[Session]
    ) -> None:
        seen: list[JobContext] = []

        def job(context: JobContext) -> JobResult:
            seen.append(context)
            return JobResult()

        context = JobContext(attempt=2, scheduled_at=NOW)
        run = run_job(db_engine, factory, "sync", job, context=context)

        assert run is not None and run.attempt == 2
        assert seen == [context]

    def test_first_attempt_by_default(
        self, db_engine: Engine, factory: sessionmaker[Session]
    ) -> None:
        seen: list[JobContext] = []

        def job(context: JobContext) -> JobResult:
            seen.append(context)
            return JobResult()

        run = run_job(db_engine, factory, "sync", job)

        assert run is not None and run.attempt == 1
        assert seen[0].attempt == 1
        assert abs(seen[0].scheduled_at - datetime.now(UTC)) < timedelta(minutes=1)

    def test_job_error_keeps_code_detail_and_partial_counts(
        self, db_engine: Engine, factory: sessionmaker[Session]
    ) -> None:
        def job(context: JobContext) -> JobResult:
            partial = JobResult(processed=2, details={"sent": 2, "unsent": 1})
            raise JobError("delivery_incomplete", "1 digest not delivered", result=partial)

        run = run_job(db_engine, factory, "daily_digest", job)

        assert run is not None
        assert run.status is JobStatus.FAILED
        assert (run.error_code, run.error_detail) == (
            "delivery_incomplete",
            "1 digest not delivered",
        )
        assert run.processed_count == 2
        assert run.details["sent"] == 2
        assert run.details["retryable"] is True
        assert run.finished_at is not None

    def test_records_a_failure_a_retry_cannot_fix(
        self, db_engine: Engine, factory: sessionmaker[Session]
    ) -> None:
        run = run_job(db_engine, factory, "daily_digest", fail_for_good)

        assert run is not None
        assert run.processed_count == 0
        assert run.details["retryable"] is False

    def test_unexpected_error_keeps_only_the_exception_type(
        self, db_engine: Engine, factory: sessionmaker[Session]
    ) -> None:
        def job(context: JobContext) -> JobResult:
            raise RuntimeError("Dear support, my license key is ABC-123")

        run = run_job(db_engine, factory, "sync", job)

        assert run is not None
        assert run.status is JobStatus.FAILED
        assert (run.error_code, run.error_detail) == (UNEXPECTED_ERROR, "RuntimeError")
        assert run.details["retryable"] is True

    def test_lock_is_held_while_the_job_runs(
        self, db_engine: Engine, factory: sessionmaker[Session]
    ) -> None:
        seen: list[bool] = []

        def probe(context: JobContext) -> JobResult:
            with job_lock(db_engine, "sync") as acquired:
                seen.append(acquired)
            return JobResult()

        run_job(db_engine, factory, "sync", probe)

        assert seen == [False]
        with job_lock(db_engine, "sync") as acquired:
            assert acquired

    def test_skipped_without_record_while_another_run_holds_the_lock(
        self, db_engine: Engine, factory: sessionmaker[Session], db_session: Session
    ) -> None:
        called: list[bool] = []

        def job(context: JobContext) -> JobResult:
            called.append(True)
            return JobResult()

        with job_lock(db_engine, "sync"):
            assert run_job(db_engine, factory, "sync", job) is None

        assert called == []
        assert runs(db_session) == []

    def test_closes_runs_left_running_by_a_crashed_worker(
        self, db_engine: Engine, factory: sessionmaker[Session], db_session: Session
    ) -> None:
        stale = JobRun(job_name="sync")
        other = JobRun(job_name="daily_digest")
        db_session.add_all([stale, other])
        db_session.flush()

        run = run_job(db_engine, factory, "sync", succeed)

        closed, current = runs(db_session)
        assert closed.id == stale.id
        assert closed.status is JobStatus.FAILED
        assert closed.error_code == INTERRUPTED
        assert closed.finished_at is not None
        assert run is not None and current.id == run.id
        assert current.status is JobStatus.SUCCEEDED
        assert runs(db_session, "daily_digest")[0].status is JobStatus.RUNNING


class TestScheduler:
    def test_registers_jobs_without_overlap(
        self, db_engine: Engine, factory: sessionmaker[Session], db_session: Session
    ) -> None:
        scheduled = ScheduledJob("sync", IntervalTrigger(minutes=5, timezone=TZ), succeed)
        scheduler = create_scheduler(
            db_engine, factory, [scheduled], tz=TZ, scheduler_cls=BackgroundScheduler
        )
        scheduler.start(paused=True)
        try:
            (job,) = scheduler.get_jobs()
            assert (job.id, job.name) == ("sync", "sync")
            assert job.max_instances == 1
            assert job.coalesce is True
            assert job.misfire_grace_time == MISFIRE_GRACE_SECONDS
            assert job.next_run_time > datetime.now(TZ) + timedelta(minutes=4)
            assert scheduler.timezone == TZ

            job.func(*job.args, **job.kwargs)
        finally:
            scheduler.shutdown(wait=False)

        (run,) = runs(db_session)
        assert run.status is JobStatus.SUCCEEDED

    def test_start_now_runs_first_at_start(
        self, db_engine: Engine, factory: sessionmaker[Session]
    ) -> None:
        scheduled = ScheduledJob(
            "sync", IntervalTrigger(minutes=5, timezone=TZ), succeed, start_now=True
        )
        scheduler = create_scheduler(
            db_engine, factory, [scheduled], tz=TZ, scheduler_cls=BackgroundScheduler
        )
        scheduler.start(paused=True)
        try:
            (job,) = scheduler.get_jobs()
            assert job.next_run_time <= datetime.now(TZ)
        finally:
            scheduler.shutdown(wait=False)

    def test_rejects_duplicate_job_names(
        self, db_engine: Engine, factory: sessionmaker[Session]
    ) -> None:
        trigger = IntervalTrigger(minutes=5, timezone=TZ)
        with pytest.raises(ValueError, match="duplicate job names: sync"):
            create_scheduler(
                db_engine,
                factory,
                [ScheduledJob("sync", trigger, succeed), ScheduledJob("sync", trigger, succeed)],
                tz=TZ,
            )


class TestRetries:
    @pytest.fixture
    def scheduler(self) -> BackgroundScheduler:
        return BackgroundScheduler(timezone=TZ)

    @pytest.fixture
    def runner(
        self,
        scheduler: BackgroundScheduler,
        db_engine: Engine,
        factory: sessionmaker[Session],
    ) -> JobRunner:
        return JobRunner(scheduler, db_engine, factory, clock=lambda: NOW)

    def scheduled(self, job: Any, retries: int = 3) -> ScheduledJob:
        return ScheduledJob("daily_digest", IntervalTrigger(days=1), job, retries=retries)

    def test_retries_after_2_4_then_8_minutes_keeping_the_schedule_time(
        self, runner: JobRunner, scheduler: BackgroundScheduler
    ) -> None:
        scheduled = self.scheduled(fail)
        first = NOW - timedelta(hours=1)

        for attempt, minutes in ((1, 2), (2, 4), (3, 8)):
            runner(scheduled, JobContext(attempt, first))

            retry = scheduler.get_jobs()[-1]
            assert retry.id == "daily_digest-retry"
            assert isinstance(retry.trigger, DateTrigger)
            assert retry.trigger.run_date == NOW + timedelta(minutes=minutes)
            assert retry.args == (scheduled, JobContext(attempt + 1, first))

    def test_stops_after_the_last_retry(
        self, runner: JobRunner, scheduler: BackgroundScheduler, db_session: Session
    ) -> None:
        runner(self.scheduled(fail), JobContext(4, NOW))

        assert scheduler.get_jobs() == []
        assert runs(db_session, "daily_digest")[0].attempt == 4

    def test_first_run_starts_at_attempt_one(
        self, runner: JobRunner, scheduler: BackgroundScheduler
    ) -> None:
        scheduled = self.scheduled(fail)

        runner(scheduled)

        assert scheduler.get_jobs()[0].args == (scheduled, JobContext(2, NOW))

    @pytest.mark.parametrize(("job", "retries"), [(succeed, 3), (fail_for_good, 3), (fail, 0)])
    def test_no_retry(
        self, runner: JobRunner, scheduler: BackgroundScheduler, job: Any, retries: int
    ) -> None:
        runner(self.scheduled(job, retries))

        assert scheduler.get_jobs() == []

    def test_no_retry_when_skipped(
        self, runner: JobRunner, scheduler: BackgroundScheduler, db_engine: Engine
    ) -> None:
        with job_lock(db_engine, "daily_digest"):
            runner(self.scheduled(fail))

        assert scheduler.get_jobs() == []


class TestAlerts:
    @pytest.fixture
    def sender(self) -> Memory:
        return Memory()

    def alerts(
        self,
        factory: sessionmaker[Session],
        sender: Memory,
        recipients: tuple[str, ...] = ("ops@example.com", "lead@example.com"),
    ) -> JobAlerts:
        return JobAlerts(
            factory,
            sender,
            sender_address="digest-agent@example.com",
            recipients=list(recipients),
            after_failures=3,
            console_url=CONSOLE,
            tz=TZ,
        )

    def run(self, db_engine: Engine, factory: sessionmaker[Session], job: Any) -> JobRun:
        run = run_job(db_engine, factory, "sync", job)
        assert run is not None
        return run

    def test_alerts_once_when_failures_reach_the_threshold(
        self, db_engine: Engine, factory: sessionmaker[Session], sender: Memory
    ) -> None:
        alerts = self.alerts(factory, sender)

        due = [alerts.notify(self.run(db_engine, factory, fail)) for _ in range(5)]

        assert due == [False, False, True, False, False]
        assert [m.recipient for m in sender.sent] == ["ops@example.com", "lead@example.com"]

    def test_a_success_resets_the_count(
        self, db_engine: Engine, factory: sessionmaker[Session], sender: Memory
    ) -> None:
        alerts = self.alerts(factory, sender)
        for job in (fail, fail, succeed, fail, fail):
            assert not alerts.notify(self.run(db_engine, factory, job))

        assert alerts.notify(self.run(db_engine, factory, fail))

    def test_a_failure_a_retry_cannot_fix_alerts_at_once(
        self, db_engine: Engine, factory: sessionmaker[Session], sender: Memory
    ) -> None:
        assert self.alerts(factory, sender).notify(self.run(db_engine, factory, fail_for_good))
        assert len(sender.sent) == 2

    def test_successful_run_never_alerts(
        self, db_engine: Engine, factory: sessionmaker[Session], sender: Memory
    ) -> None:
        assert not self.alerts(factory, sender).notify(self.run(db_engine, factory, succeed))

    def test_message_names_the_job_and_error(
        self, db_engine: Engine, factory: sessionmaker[Session], sender: Memory
    ) -> None:
        run = self.run(db_engine, factory, fail_for_good)
        self.alerts(factory, sender, ("ops@example.com",)).notify(run)

        (email,) = sender.sent
        assert email.reference == f"job-alert-{run.id}"
        assert email.sender == "digest-agent@example.com"
        assert email.subject == "Job sync failed: delivery_failed"
        assert "Job: sync\n" in email.text
        assert f"Run: {run.id} (attempt 1)\n" in email.text
        assert "Consecutive failures: 1\n" in email.text
        assert "Error: delivery_failed\n" in email.text
        assert "+08:00" in email.text
        assert f"Job log: {CONSOLE}/jobs" in email.text
        assert "Job: sync" in email.html

    def test_without_recipients_only_logs(
        self, db_engine: Engine, factory: sessionmaker[Session], sender: Memory
    ) -> None:
        alerts = self.alerts(factory, sender, ())

        assert alerts.notify(self.run(db_engine, factory, fail_for_good))
        assert sender.sent == []

    def test_send_errors_are_swallowed(
        self, db_engine: Engine, factory: sessionmaker[Session], sender: Memory
    ) -> None:
        sender.failures["ops@example.com"] = [SendError("outbox_write_failed")]

        assert self.alerts(factory, sender).notify(self.run(db_engine, factory, fail_for_good))
        assert [m.recipient for m in sender.sent] == ["lead@example.com"]

    def test_a_run_in_progress_does_not_break_the_streak(
        self, db_engine: Engine, factory: sessionmaker[Session], db_session: Session
    ) -> None:
        self.run(db_engine, factory, fail)
        self.run(db_engine, factory, fail)
        db_session.add(JobRun(job_name="sync"))
        db_session.flush()

        with factory() as session:
            assert consecutive_failures(session, "sync", limit=10) == 2


class TestMain:
    def test_starts_and_stops(self, database_url: str) -> None:
        settings = Settings(_env_file=None, database_url=database_url)
        scheduled = ScheduledJob("sync", IntervalTrigger(hours=1, timezone=TZ), succeed)

        code = main(settings=settings, jobs=[scheduled], scheduler_cls=BackgroundScheduler)

        assert code == EXIT_OK

    def test_exits_with_error_when_the_database_is_unreachable(self) -> None:
        settings = Settings(
            _env_file=None, database_url="postgresql+psycopg://u:p@127.0.0.1:1/missing"
        )

        assert main(settings=settings) == EXIT_ERROR

    def test_exits_with_error_for_an_unusable_configuration(self, database_url: str) -> None:
        settings = Settings(_env_file=None, database_url=database_url, mail_source="gmail")

        assert main(settings=settings) == EXIT_ERROR
