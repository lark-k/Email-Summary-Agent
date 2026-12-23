from collections.abc import Iterator, Sequence
from contextlib import AbstractContextManager
from copy import deepcopy
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from pydantic import SecretStr
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.connectors import FileSource, MailSource, NormalizedMessage, create_mail_source
from app.core.config import Settings
from app.delivery import SendError
from app.digest.issue import DELIVERY_FAILED
from app.learning.activation import rollback_config
from app.learning.configs import active_config, ensure_active, save_snapshot
from app.llm import (
    ClassificationRequest,
    FakeLLM,
    LLMClient,
    LLMError,
    LLMResponse,
    OpenAICompatClient,
    TokenLimitExceeded,
)
from app.models import (
    AppSetting,
    AppUser,
    Category,
    Classification,
    Digest,
    EffectiveConfig,
    JobRun,
    MailGroup,
    Message,
)
from app.models.enums import (
    DigestPeriod,
    DigestStatus,
    JobStatus,
    MessageSource,
    Priority,
    UserRole,
)
from app.pipeline.run import PipelineConfig, prepare_messages
from app.worker import JobContext, job_lock, run_job
from app.worker.scheduler import create_scheduler
from app.worker.tasks import (
    CLASSIFICATION_FAILED,
    CLASSIFY,
    DAILY_DIGEST,
    DELIVERY_INCOMPLETE,
    DIGEST_RETRIES,
    DIGEST_WAIT_TIMEOUT,
    MINE_SUGGESTIONS,
    POLL_SECONDS,
    SEND,
    SEND_TIME_WATCH,
    SYNC,
    SYNC_FAILED,
    TOKEN_BUDGET_EXHAUSTED,
    WEEKLY_DIGEST,
    SendTimeWatch,
    WorkerServices,
    classify_job,
    default_jobs,
    digest_job,
    send_job,
    send_time,
    sync_job,
    watch_send_time,
)
from tests.api_utils import add_user
from tests.test_classify import Recorder as BaseRecorder
from tests.test_digest_issue import Memory, issue, mail, rule
from tests.test_threads import at, msg


class Recorder(BaseRecorder):
    provider = "fake"


TZ = ZoneInfo("Asia/Shanghai")
CONSOLE = "https://console.example.com"
SENDER = "digest-agent@example.com"
SALES = "sales@example.com"
ALICE, BOB = "alice@example.com", "bob@example.com"
# Digests sent at 08:00 on Tuesday 2026-11-03 cover Monday 2026-11-02, the first day of
# the week the weekly digest sent on Monday 2026-11-09 covers.
DAILY_AT = at(3, 8)
WEEKLY_AT = at(9, 8)
SETTINGS = Settings(
    _env_file=None,
    company_domains=["example.com"],
    digest_sender=SENDER,
    console_base_url=CONSOLE,
    digest_wait_minutes=30,
)


class ListSource(MailSource):
    kind = MessageSource.FILE

    def __init__(self, *items: NormalizedMessage) -> None:
        self.items = list(items)

    def fetch(self) -> Iterator[NormalizedMessage]:
        yield from self.items


class BrokenSource(MailSource):
    kind = MessageSource.FILE

    def fetch(self) -> Iterator[NormalizedMessage]:
        raise RuntimeError("mailbox unreachable")


class Clock:
    """Starts at the real time, so delivery retry delays match the database clock."""

    def __init__(self) -> None:
        self.now = datetime.now(UTC)
        self.sleeps: list[float] = []
        self.on_sleep: list[Any] = []

    def __call__(self) -> datetime:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += timedelta(seconds=seconds)
        if self.on_sleep:
            self.on_sleep.pop(0)()


@pytest.fixture
def factory(db_session: Session) -> sessionmaker[Session]:
    return sessionmaker(
        bind=db_session.connection(),
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
    )


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def sender() -> Memory:
    return Memory()


@pytest.fixture
def make(
    db_engine: Engine,
    factory: sessionmaker[Session],
    clock: Clock,
    sender: Memory,
    monkeypatch: pytest.MonkeyPatch,
) -> Any:
    def make(
        *items: NormalizedMessage,
        source: MailSource | None = None,
        client: LLMClient | None = None,
        settings: Settings = SETTINGS,
    ) -> WorkerServices:
        if client is not None:
            monkeypatch.setattr("app.worker.tasks.create_llm_client", lambda *a, **kw: client)
        return WorkerServices(
            settings=settings,
            engine=db_engine,
            factory=factory,
            source=source or ListSource(*items),
            sender=sender,
            config=PipelineConfig.from_settings(settings),
            clock=clock,
            sleep=clock.sleep,
        )

    return make


@pytest.fixture
def sales(db_session: Session) -> int:
    group = MailGroup(address=SALES, name="Sales")
    db_session.add(group)
    db_session.flush()
    return group.id


def quote(message_id: str = "<q@customer.example>", when: datetime | None = None) -> Any:
    return msg(message_id, when or at(2, 10), body_text="Please send a quote for 25 seats.")


def runs(session: Session, job_name: str) -> list[JobRun]:
    session.expire_all()
    return list(
        session.scalars(select(JobRun).where(JobRun.job_name == job_name).order_by(JobRun.id))
    )


def digests(session: Session) -> list[Digest]:
    session.expire_all()
    return list(session.scalars(select(Digest).order_by(Digest.id)))


def run_digest(
    services: WorkerServices,
    period: DigestPeriod = DigestPeriod.DAILY,
    *,
    attempt: int = 1,
    scheduled_at: datetime = DAILY_AT,
) -> JobRun:
    name = DAILY_DIGEST if period == DigestPeriod.DAILY else WEEKLY_DIGEST
    run = run_job(
        services.engine,
        services.factory,
        name,
        digest_job(services, period),
        context=JobContext(attempt, scheduled_at),
    )
    assert run is not None
    return run


def hold(engine: Engine, job_name: str) -> AbstractContextManager[bool]:
    lock = job_lock(engine, job_name)
    assert lock.__enter__()
    return lock


def release(lock: AbstractContextManager[bool]) -> Any:
    return lambda: lock.__exit__(None, None, None)


class TestSyncJob:
    def test_stores_and_prepares_new_mail(self, make: Any, db_session: Session) -> None:
        run = run_job(*_job(make(quote()), sync_job))

        assert run is not None and run.status is JobStatus.SUCCEEDED
        assert run.processed_count == 1
        assert set(run.details["steps"]) == {"ingest", "threads", "filters", "customers", "clean"}
        assert run.details["steps"]["ingest"]["stored"] == 1
        message = db_session.scalars(select(Message)).one()
        assert message.thread_id is not None
        assert message.cleaned_body is not None

    def test_mail_already_stored_counts_nothing(self, make: Any) -> None:
        services = make(quote())
        run_job(*_job(services, sync_job))

        run = run_job(*_job(services, sync_job))

        assert run is not None and run.processed_count == 0
        assert run.details["steps"]["ingest"]["duplicates"] == 1


class TestClassifyJob:
    def test_classifies_pending_threads(self, make: Any, db_session: Session) -> None:
        services = make(quote())
        run_job(*_job(services, sync_job))

        run = run_job(*_job(services, classify_job))

        assert run is not None and run.status is JobStatus.SUCCEEDED
        assert run.processed_count == 1
        assert set(run.details["steps"]) == {"classify", "priority"}
        assert db_session.scalars(select(Classification)).one().priority is not None

    def test_pins_workflows_summary_and_priority_until_the_next_run(
        self,
        db_engine: Engine,
        factory: sessionmaker[Session],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from app.llm import create_llm_client
        from app.pipeline.workflow_config import Workflows
        from tests.test_workflows import Models

        settings = SETTINGS.model_copy(update={"llm_api_key": SecretStr("test")})
        calls: list[tuple[str, str, str]] = []
        models = Models()
        models.platform, models.license = "quote_new", "unclassified"

        def summarize(
            client: OpenAICompatClient,
            request: ClassificationRequest,
            *,
            errors: Sequence[str] = (),
            decision: str | None = None,
        ) -> LLMResponse:
            calls.append((client.provider, client.model, decision or ""))
            return FakeLLM().classify(request, errors=errors, decision=decision)

        monkeypatch.setattr("app.pipeline.inference._local", models)
        monkeypatch.setattr(OpenAICompatClient, "classify", summarize)
        services = WorkerServices.from_settings(settings, db_engine, factory)
        try:
            with factory.begin() as session:
                original = active_config(session)
                assert original is not None
                snapshot = deepcopy(original.snapshot)
                snapshot["workflows"] = Workflows().model_dump(mode="json")
                snapshot["model"].update(
                    llm_provider="openai",
                    llm_model="test-summary",
                )
                category_id = session.scalars(
                    select(Category.id).where(Category.code == "quote_new")
                ).one()
                snapshot["priority"]["defaults"][str(category_id)] = Priority.HIGH.value
                target = _restore_snapshot(session, settings, snapshot)

            def create_during_switch(settings, factory, *, effective_config):
                client = create_llm_client(settings, factory, effective_config=effective_config)
                if client.provider == "openai":
                    with factory.begin() as session:
                        user = session.scalars(select(AppUser)).one()
                        rollback_config(session, settings, user_id=user.id, target_id=original.id)
                return client

            monkeypatch.setattr("app.worker.tasks.create_llm_client", create_during_switch)
            job = _job(services, classify_job)
            prepare_messages(factory, [quote("<changed@customer.example>")], config=services.config)

            run = run_job(*job)

            assert run is not None and run.processed_count == 1
            assert models.calls == {"license": 1, "platform": 1}
            assert calls == [("openai", "test-summary", "quote_new")]
            with factory() as session:
                changed = session.scalars(select(Classification)).one()
                assert changed.effective_config_hash == target.content_hash
                assert changed.category_scores
                assert changed.priority is Priority.HIGH
            prepare_messages(
                factory, [quote("<restored@customer.example>")], config=services.config
            )
            calls.clear()

            run = run_job(*job)

            assert run is not None and run.processed_count == 1
            assert calls == []
            with factory() as session:
                restored = session.scalars(
                    select(Classification).where(Classification.effective_config_id == original.id)
                ).one()
                assert restored.effective_config_hash == original.content_hash
                assert restored.category_scores
                assert restored.priority is Priority.MEDIUM
        finally:
            services.close()

    def test_fails_without_writing_a_result_when_the_summary_client_cannot_be_created(
        self, db_engine: Engine, factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        settings = SETTINGS.model_copy(update={"llm_api_key": None})
        services = WorkerServices.from_settings(settings, db_engine, factory)
        try:
            with factory.begin() as session:
                original = active_config(session)
                assert original is not None
                snapshot = deepcopy(original.snapshot)
                snapshot["model"].update(llm_provider="openai")
                _restore_snapshot(session, settings, snapshot)
            prepare_messages(factory, [quote()], config=services.config)
            run = run_job(*_job(services, classify_job))

            assert run is not None and run.status is JobStatus.FAILED
            assert run.error_code == CLASSIFICATION_FAILED and run.processed_count == 0
            with factory() as session:
                assert session.scalars(select(Classification)).first() is None
        finally:
            services.close()

    def test_fails_when_the_token_budget_is_used_up(self, make: Any) -> None:
        services = make(quote(), client=Recorder(TokenLimitExceeded("limit")))
        run_job(*_job(services, sync_job))

        run = run_job(*_job(services, classify_job))

        assert run is not None and run.status is JobStatus.FAILED
        assert run.error_code == TOKEN_BUDGET_EXHAUSTED
        assert run.details["steps"]["classify"]["budget_exhausted"] == 1
        assert run.details["retryable"] is True

    def test_fails_when_threads_fail(self, make: Any) -> None:
        services = make(quote(), client=Recorder(LLMError("down")))
        run_job(*_job(services, sync_job))

        run = run_job(*_job(services, classify_job))

        assert run is not None
        assert (run.error_code, run.error_detail) == (CLASSIFICATION_FAILED, "1 threads failed")


def _job(services: WorkerServices, build: Any) -> tuple[Any, ...]:
    name = SYNC if build is sync_job else CLASSIFY
    return services.engine, services.factory, name, build(services)


def _restore_snapshot(
    session: Session, settings: Settings, snapshot: dict[str, Any]
) -> EffectiveConfig:
    target = save_snapshot(session, snapshot)
    admin = add_user(session, "admin@example.com", UserRole.ADMIN)
    restored, _ = rollback_config(session, settings, user_id=admin.id, target_id=target.id)
    return restored


@pytest.mark.usefixtures("sales")
class TestDigestJob:
    def test_syncs_classifies_finalizes_and_sends(
        self, make: Any, db_session: Session, sender: Memory, sales: int
    ) -> None:
        rule(db_session, mail_group_id=sales)

        run = run_digest(make(quote()))

        assert run.status is JobStatus.SUCCEEDED
        assert run.processed_count == 1
        assert run.details["day"] == "2026-11-02"
        assert (run.details["digests"], run.details["sent"]) == (1, 1)
        assert run.details["classify_runs"] == 1
        (sync,) = runs(db_session, SYNC)
        assert run.details["sync_run_id"] == sync.id
        assert runs(db_session, CLASSIFY)[0].processed_count == 1
        (digest,) = digests(db_session)
        assert digest.status is DigestStatus.SENT
        assert (digest.period, digest.period_start) == (DigestPeriod.DAILY, at(2, 0))
        assert sorted(m.recipient for m in sender.sent) == [ALICE, BOB]

    def test_weekly_covers_the_previous_week(self, make: Any, db_session: Session) -> None:
        rule(db_session, period=DigestPeriod.WEEKLY)

        run = run_digest(make(quote()), DigestPeriod.WEEKLY, scheduled_at=WEEKLY_AT)

        assert run.status is JobStatus.SUCCEEDED
        assert run.details["day"] == "2026-11-02"
        (digest,) = digests(db_session)
        assert digest.period is DigestPeriod.WEEKLY
        assert (digest.period_start, digest.period_end) == (at(2, 0), at(9, 0))

    def test_retry_covers_the_period_of_the_first_attempt(
        self, make: Any, db_session: Session
    ) -> None:
        rule(db_session)

        run = run_digest(make(quote()), attempt=3, scheduled_at=at(3, 23) + timedelta(minutes=59))

        assert run.details["day"] == "2026-11-02"

    def test_without_rules_there_is_nothing_to_send(self, make: Any, sender: Memory) -> None:
        run = run_digest(make(quote()))

        assert run.status is JobStatus.SUCCEEDED
        assert (run.processed_count, run.details["digests"]) == (0, 0)
        assert sender.sent == []

    def test_waits_while_a_scheduled_sync_runs(
        self, make: Any, db_session: Session, db_engine: Engine, clock: Clock
    ) -> None:
        rule(db_session)
        clock.on_sleep.append(release(hold(db_engine, SYNC)))

        run = run_digest(make(quote()))

        assert run.status is JobStatus.SUCCEEDED
        assert clock.sleeps == [POLL_SECONDS]
        assert len(runs(db_session, SYNC)) == 1

    def test_fails_unsent_when_the_sync_never_frees(
        self, make: Any, db_session: Session, db_engine: Engine, clock: Clock, sender: Memory
    ) -> None:
        rule(db_session)
        lock = hold(db_engine, SYNC)
        try:
            run = run_digest(make(quote()))
        finally:
            release(lock)()

        assert run.status is JobStatus.FAILED
        assert run.error_code == DIGEST_WAIT_TIMEOUT
        assert run.details["retryable"] is False
        assert len(clock.sleeps) == 30 * 60 / POLL_SECONDS
        assert digests(db_session) == [] and sender.sent == []

    def test_fails_when_its_sync_fails(self, make: Any, db_session: Session) -> None:
        rule(db_session)

        run = run_digest(make(source=BrokenSource()))

        assert (run.error_code, run.error_detail) == (SYNC_FAILED, "unexpected_error")
        assert run.details["retryable"] is True
        assert runs(db_session, SYNC)[0].status is JobStatus.FAILED
        assert digests(db_session) == []

    def test_waits_until_classification_succeeds(
        self, make: Any, db_session: Session, clock: Clock
    ) -> None:
        rule(db_session)

        run = run_digest(make(quote(), client=Recorder(LLMError("down"))))

        assert run.status is JobStatus.SUCCEEDED
        assert run.details["classify_runs"] == 2
        assert "pending_threads" not in run.details
        assert clock.sleeps == [POLL_SECONDS]
        first, second = runs(db_session, CLASSIFY)
        assert (first.status, second.status) == (JobStatus.FAILED, JobStatus.SUCCEEDED)

    def test_fails_unsent_when_classification_does_not_finish_in_time(
        self, make: Any, db_session: Session, sender: Memory
    ) -> None:
        rule(db_session)
        client = Recorder(*[LLMError("down")] * 100)

        run = run_digest(make(quote(), client=client))

        assert run.status is JobStatus.FAILED
        assert (run.error_code, run.error_detail) == (
            DIGEST_WAIT_TIMEOUT,
            "1 threads still unclassified",
        )
        assert run.details["pending_threads"] == 1
        assert run.details["retryable"] is False
        assert digests(db_session) == [] and sender.sent == []

    def test_finalizes_only_while_no_sync_runs(
        self, make: Any, db_session: Session, db_engine: Engine, clock: Clock
    ) -> None:
        rule(db_session)
        locks: list[AbstractContextManager[bool]] = []

        def classify_while_a_sync_starts(request: Any) -> dict[str, Any]:
            locks.append(hold(db_engine, SYNC))
            clock.on_sleep.append(release(locks[0]))
            return FakeLLM().classify(request).content  # type: ignore[return-value]

        run = run_digest(make(quote(), client=Recorder(classify_while_a_sync_starts)))

        assert run.status is JobStatus.SUCCEEDED
        assert clock.sleeps == [POLL_SECONDS]
        assert digests(db_session)[0].status is DigestStatus.SENT

    def test_a_retry_resends_failed_deliveries(
        self, make: Any, db_session: Session, sender: Memory, clock: Clock
    ) -> None:
        rule(db_session)
        sender.failures[BOB] = [SendError("outbox_write_failed")]
        services = make(quote())

        first = run_digest(services)

        assert first.status is JobStatus.FAILED
        assert first.error_code == DELIVERY_INCOMPLETE
        assert first.details["retryable"] is True
        assert (first.details["sent"], first.details["unsent"]) == (0, 1)
        assert [m.recipient for m in sender.sent] == [ALICE]

        clock.now += timedelta(minutes=3)
        second = run_digest(services, attempt=2)

        assert second.status is JobStatus.SUCCEEDED
        assert [m.recipient for m in sender.sent] == [ALICE, BOB]
        (digest,) = digests(db_session)
        assert digest.status is DigestStatus.SENT

    def test_a_digest_out_of_attempts_is_not_retried(
        self, make: Any, db_session: Session, sender: Memory
    ) -> None:
        rule(db_session)
        sender.failures[BOB] = [SendError("rejected", retryable=False)]

        run = run_digest(make(quote()))

        assert run.error_code == DELIVERY_FAILED
        assert run.details["retryable"] is False
        assert run.details["failed"] == 1
        assert digests(db_session)[0].status is DigestStatus.FAILED


class TestSendJob:
    def run(self, services: WorkerServices) -> JobRun:
        run = run_job(services.engine, services.factory, SEND, send_job(services))
        assert run is not None
        return run

    def test_delivers_finalized_digests(
        self, make: Any, db_session: Session, sender: Memory
    ) -> None:
        rule(db_session)
        mail(db_session, quote())
        issue(db_session, 2)

        run = self.run(make())

        assert run.status is JobStatus.SUCCEEDED
        assert run.processed_count == 1
        assert {k: run.details[k] for k in ("digests", "sent", "unsent", "failed")} == {
            "digests": 1,
            "sent": 1,
            "unsent": 0,
            "failed": 0,
        }
        assert sorted(m.recipient for m in sender.sent) == [ALICE, BOB]
        assert digests(db_session)[0].status is DigestStatus.SENT

    def test_nothing_to_send(self, make: Any, sender: Memory) -> None:
        run = self.run(make())

        assert (run.status, run.processed_count) == (JobStatus.SUCCEEDED, 0)
        assert sender.sent == []

    def test_waiting_retries_are_not_a_failure(
        self, make: Any, db_session: Session, sender: Memory
    ) -> None:
        sender.failures[ALICE] = [SendError("delivery_failed", retryable=True)]
        rule(db_session)
        mail(db_session, quote())
        issue(db_session, 2)

        run = self.run(make())

        assert run.status is JobStatus.SUCCEEDED
        assert (run.details["sent"], run.details["unsent"]) == (0, 1)

    def test_fails_without_retry_when_a_digest_failed(
        self, make: Any, db_session: Session, sender: Memory
    ) -> None:
        sender.failures[ALICE] = [SendError("bad_address", retryable=False)]
        rule(db_session, recipients=[ALICE])
        mail(db_session, quote())
        issue(db_session, 2)

        run = self.run(make())

        assert (run.status, run.error_code) == (JobStatus.FAILED, DELIVERY_FAILED)
        assert run.details["retryable"] is False
        assert digests(db_session)[0].status is DigestStatus.FAILED


class TestDefaultJobs:
    def test_mining_time_is_configurable(self, make: Any) -> None:
        settings = SETTINGS.model_copy(update={"suggestion_hour": 21, "suggestion_minute": 45})
        jobs = {j.name: j for j in default_jobs(make(settings=settings))}
        assert jobs[MINE_SUGGESTIONS].trigger.get_next_fire_time(None, at(2, 22)) == at(
            3, 21
        ).replace(minute=45)

    def test_schedule(self, make: Any) -> None:
        jobs = {j.name: j for j in default_jobs(make())}

        assert set(jobs) == {
            SYNC,
            CLASSIFY,
            SEND,
            DAILY_DIGEST,
            WEEKLY_DIGEST,
            MINE_SUGGESTIONS,
            "retain",
        }
        mining = jobs[MINE_SUGGESTIONS]
        assert isinstance(mining.trigger, CronTrigger)
        assert mining.trigger.get_next_fire_time(None, at(2, 4)) == at(3, 3)
        assert not mining.start_now
        sync, classify, send = jobs[SYNC], jobs[CLASSIFY], jobs[SEND]
        assert isinstance(sync.trigger, IntervalTrigger)
        assert sync.trigger.interval == timedelta(minutes=5)
        assert isinstance(classify.trigger, IntervalTrigger)
        assert classify.trigger.interval == timedelta(minutes=1)
        assert isinstance(send.trigger, IntervalTrigger)
        assert send.trigger.interval == timedelta(minutes=1)
        assert sync.start_now and classify.start_now and send.start_now
        assert (sync.retries, classify.retries, send.retries) == (0, 0, 0)

        wednesday = datetime(2026, 11, 11, 9, 0, tzinfo=TZ)
        daily, weekly = jobs[DAILY_DIGEST], jobs[WEEKLY_DIGEST]
        assert isinstance(daily.trigger, CronTrigger)
        assert daily.trigger.get_next_fire_time(None, wednesday) == datetime(
            2026, 11, 12, 8, 0, tzinfo=TZ
        )
        assert weekly.trigger.get_next_fire_time(None, wednesday) == datetime(
            2026, 11, 16, 8, 0, tzinfo=TZ
        )
        assert (daily.retries, weekly.retries) == (DIGEST_RETRIES, DIGEST_RETRIES)
        assert not daily.start_now

    def test_follows_the_settings(self, make: Any) -> None:
        settings = SETTINGS.model_copy(
            update={
                "sync_interval_minutes": 10,
                "send_interval_minutes": 3,
                "digest_send_time": time(7, 30),
                "timezone": "UTC",
            }
        )
        jobs = {j.name: j for j in default_jobs(make(settings=settings))}

        assert jobs[SYNC].trigger.interval == timedelta(minutes=10)  # type: ignore[attr-defined]
        assert jobs[SEND].trigger.interval == timedelta(minutes=3)  # type: ignore[attr-defined]
        after = datetime(2026, 11, 11, 9, 0, tzinfo=UTC)
        assert jobs[DAILY_DIGEST].trigger.get_next_fire_time(None, after) == datetime(
            2026, 11, 12, 7, 30, tzinfo=UTC
        )

    def test_uses_the_send_time_saved_in_the_console(self, make: Any, db_session: Session) -> None:
        db_session.add(AppSetting(id=1, digest_send_time=time(9, 15)))
        db_session.flush()
        services = make()

        jobs = {j.name: j for j in default_jobs(services)}

        assert send_time(services) == time(9, 15)
        assert _next_fire(jobs[DAILY_DIGEST].trigger) == datetime(2026, 11, 11, 9, 15, tzinfo=TZ)
        assert _next_fire(jobs[WEEKLY_DIGEST].trigger) == datetime(2026, 11, 16, 9, 15, tzinfo=TZ)

    def test_given_send_time(self, make: Any) -> None:
        jobs = {j.name: j for j in default_jobs(make(), time(6, 45))}

        assert _next_fire(jobs[DAILY_DIGEST].trigger) == datetime(2026, 11, 11, 6, 45, tzinfo=TZ)


def _next_fire(trigger: Any, after: datetime = datetime(2026, 11, 11, 6, 0, tzinfo=TZ)) -> Any:
    return trigger.get_next_fire_time(None, after)


class TestSendTimeWatch:
    @pytest.fixture
    def scheduler(self, make: Any, db_engine: Engine) -> Iterator[Any]:
        services = make()
        scheduler = create_scheduler(
            db_engine,
            services.factory,
            default_jobs(services, time(8, 0)),
            tz=TZ,
            scheduler_cls=BackgroundScheduler,
        )
        watch_send_time(services, scheduler, time(8, 0))
        yield scheduler, services

    def watch(self, scheduler: Any) -> SendTimeWatch:
        watch = scheduler.get_job(SEND_TIME_WATCH).func
        assert isinstance(watch, SendTimeWatch)
        return watch

    def test_checks_every_minute(self, scheduler: Any) -> None:
        sched, _ = scheduler
        job = sched.get_job(SEND_TIME_WATCH)

        assert job.trigger.interval == timedelta(minutes=1)

    def test_moves_the_digests_to_a_new_send_time(
        self, scheduler: Any, db_session: Session
    ) -> None:
        sched, _ = scheduler
        db_session.add(AppSetting(id=1, digest_send_time=time(9, 30)))
        db_session.flush()

        self.watch(sched)()

        daily, weekly = sched.get_job(DAILY_DIGEST), sched.get_job(WEEKLY_DIGEST)
        assert _next_fire(daily.trigger) == datetime(2026, 11, 11, 9, 30, tzinfo=TZ)
        assert _next_fire(weekly.trigger) == datetime(2026, 11, 16, 9, 30, tzinfo=TZ)
        assert self.watch(sched).at == time(9, 30)
        assert daily.args[0].name == DAILY_DIGEST

    def test_leaves_the_digests_while_the_time_is_unchanged(self, scheduler: Any) -> None:
        sched, _ = scheduler
        before = sched.get_job(DAILY_DIGEST).trigger

        self.watch(sched)()

        assert sched.get_job(DAILY_DIGEST).trigger is before


class TestServices:
    def test_server_refuses_fake_settings_and_offline_snapshot(self, db_engine, factory):
        real = Settings(_env_file=None, llm_api_key="test", llm_require_real=True)
        with pytest.raises(ValueError, match="LLM_PROVIDER"):
            WorkerServices.from_settings(
                real.model_copy(update={"llm_provider": "fake"}), db_engine, factory
            )
        with factory.begin() as session:
            assert active_config(session) is None
            initial = ensure_active(session, SETTINGS)
        with pytest.raises(ValueError, match="simulated summaries"):
            WorkerServices.from_settings(real, db_engine, factory)
        with factory() as session:
            assert active_config(session).id == initial.id

    def test_server_refuses_a_pinned_endpoint_for_a_different_service(self, db_engine, factory):
        real = Settings(_env_file=None, llm_api_key="test", llm_require_real=True)
        with factory.begin() as session:
            ensure_active(session, real)
        changed = real.model_copy(update={"llm_base_url": "https://other.example"})
        with pytest.raises(ValueError, match="LLM_BASE_URL"):
            WorkerServices.from_settings(changed, db_engine, factory)

    def test_from_settings_uses_the_local_implementations(
        self, db_engine: Engine, factory: sessionmaker[Session], tmp_path: Path
    ) -> None:
        settings = SETTINGS.model_copy(update={"mail_import_dir": tmp_path})

        services = WorkerServices.from_settings(settings, db_engine, factory)
        try:
            assert isinstance(services.source, FileSource)
            assert services.source.paths == [tmp_path]
            with factory() as session:
                active = active_config(session)
                assert active is not None and active.snapshot["model"]["llm_provider"] == "fake"
            assert services.sender.kind == "file"
        finally:
            services.close()

    def test_rejects_an_unusable_configuration(
        self, db_engine: Engine, factory: sessionmaker[Session]
    ) -> None:
        settings = SETTINGS.model_copy(update={"llm_provider": "openai"})

        with pytest.raises(ValueError, match="LLM_API_KEY"):
            WorkerServices.from_settings(settings, db_engine, factory)


class TestMailSource:
    def test_file_source_reads_the_import_dir(self, tmp_path: Path) -> None:
        source = create_mail_source(Settings(_env_file=None, mail_import_dir=tmp_path))

        assert isinstance(source, FileSource) and source.paths == [tmp_path]

    def test_file_source_without_import_dir_is_empty(self) -> None:
        source = create_mail_source(Settings(_env_file=None))

        assert list(source.fetch()) == []

    def test_gmail_is_not_available_yet(self) -> None:
        with pytest.raises(ValueError, match="MAIL_SOURCE=gmail"):
            create_mail_source(Settings(_env_file=None, mail_source="gmail"))
