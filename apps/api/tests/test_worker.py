from zoneinfo import ZoneInfo

import pytest
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.models import JobRun
from app.models.enums import JobStatus
from app.worker import (
    JobError,
    JobResult,
    ScheduledJob,
    create_scheduler,
    job_lock,
    lock_key,
    run_job,
)
from app.worker.jobs import INTERRUPTED, UNEXPECTED_ERROR
from app.worker.main import EXIT_ERROR, EXIT_OK, main
from app.worker.scheduler import MISFIRE_GRACE_SECONDS

TZ = ZoneInfo("Asia/Shanghai")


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


def succeed() -> JobResult:
    return JobResult(processed=3, details={"stored": 2, "duplicates": 1})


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
        assert run.finished_at is not None and run.finished_at >= run.started_at
        assert run.error_code is None and run.error_detail is None
        assert [r.id for r in runs(db_session)] == [run.id]

    def test_records_the_attempt(self, db_engine: Engine, factory: sessionmaker[Session]) -> None:
        run = run_job(db_engine, factory, "sync", succeed, attempt=2)

        assert run is not None and run.attempt == 2

    def test_job_error_keeps_code_and_detail(
        self, db_engine: Engine, factory: sessionmaker[Session]
    ) -> None:
        def fail() -> JobResult:
            raise JobError("classification_timeout", "waited 30 minutes")

        run = run_job(db_engine, factory, "daily_digest", fail)

        assert run is not None
        assert run.status is JobStatus.FAILED
        assert (run.error_code, run.error_detail) == ("classification_timeout", "waited 30 minutes")
        assert run.processed_count == 0
        assert run.finished_at is not None

    def test_unexpected_error_keeps_only_the_exception_type(
        self, db_engine: Engine, factory: sessionmaker[Session]
    ) -> None:
        def fail() -> JobResult:
            raise RuntimeError("Dear support, my license key is ABC-123")

        run = run_job(db_engine, factory, "sync", fail)

        assert run is not None
        assert run.status is JobStatus.FAILED
        assert (run.error_code, run.error_detail) == (UNEXPECTED_ERROR, "RuntimeError")

    def test_lock_is_held_while_the_job_runs(
        self, db_engine: Engine, factory: sessionmaker[Session]
    ) -> None:
        seen: list[bool] = []

        def probe() -> JobResult:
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

        def job() -> JobResult:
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
            assert scheduler.timezone == TZ

            job.func(*job.args, **job.kwargs)
        finally:
            scheduler.shutdown(wait=False)

        (run,) = runs(db_session)
        assert run.status is JobStatus.SUCCEEDED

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
