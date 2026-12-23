"""Batch limits for reprocess and evaluation: estimate first, then cap, budget and cancel."""

from collections.abc import Sequence
from datetime import UTC, datetime
from threading import Barrier, Lock
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.learning.batch import (
    BatchEstimate,
    BatchLimits,
    cancel_job,
    estimate_request_tokens,
    estimate_requests,
    estimate_text_tokens,
    judge_plan,
)
from app.learning.eval_cases import estimate_evaluation, run_evaluation
from app.learning.reprocess import estimate_reprocess, reprocess_range, run_reprocess
from app.llm import (
    CategoryInput,
    ClassificationRequest,
    FakeLLM,
    LLMClient,
    LLMError,
    LLMResponse,
    MemoryTokenBudget,
    MessageInput,
    TokenLimitExceeded,
    TokenUsage,
)
from app.models import BatchJob, Delivery, Digest, EvalRun, ReprocessProposal
from app.models.enums import CategoryCode, UserRole
from tests.api_utils import sign_in
from tests.test_annotation_confirmations import confirm, new_annotation
from tests.test_classify import VALID, Recorder, classification, classify_local, prepare
from tests.test_reprocess import END, START
from tests.test_threads import at, msg

SHANGHAI = ZoneInfo("Asia/Shanghai")


def limits(**overrides: int) -> BatchLimits:
    values = {"batch_size": 50, "concurrency": 1, "max_output_tokens": 128}
    values.update(overrides)
    return BatchLimits(**values)


def request(text: str) -> ClassificationRequest:
    return ClassificationRequest(
        subject="Quote request",
        messages=(
            MessageInput(
                sender_address="buyer@customer.example",
                sent_at=datetime(2026, 11, 2, tzinfo=UTC),
                text=text,
            ),
        ),
        categories=(
            CategoryInput(code=CategoryCode.QUOTE_NEW, name="Quote( New)", description="A quote"),
        ),
    )


def two_quotes(session: Session) -> None:
    prepare(
        session,
        msg("<q1@x>", at(2, 10), body_text="Please send a quote for 25 seats."),
        msg("<q2@x>", at(3, 10), body_text="Please send a quote for 10 seats."),
    )


class Exploding(LLMClient):
    provider = "fake"

    def classify(
        self,
        request: ClassificationRequest,
        *,
        errors: Sequence[str] = (),
        decision: str | None = None,
    ) -> LLMResponse:
        raise AssertionError("the model was called")


class Failing(LLMClient):
    provider = "fake"

    def classify(
        self,
        request: ClassificationRequest,
        *,
        errors: Sequence[str] = (),
        decision: str | None = None,
    ) -> LLMResponse:
        raise LLMError("down")


class Spend(LLMClient):
    """Uses up the whole daily budget on the first call."""

    provider = "fake"

    def __init__(self, budget: MemoryTokenBudget) -> None:
        self.budget = budget
        self.calls = 0

    def classify(
        self,
        request: ClassificationRequest,
        *,
        errors: Sequence[str] = (),
        decision: str | None = None,
    ) -> LLMResponse:
        self.budget.check()
        self.calls += 1
        self.budget.record("fake", "m", TokenUsage(prompt_tokens=self.budget.daily_limit))
        return FakeLLM().classify(request)


class CancelAfterFirst(LLMClient):
    provider = "fake"

    def __init__(self, session: Session) -> None:
        self.session = session
        self.calls = 0

    def classify(
        self,
        request: ClassificationRequest,
        *,
        errors: Sequence[str] = (),
        decision: str | None = None,
    ) -> LLMResponse:
        self.calls += 1
        if self.calls == 1:
            job = self.session.scalar(select(BatchJob).where(BatchJob.status == "running"))
            assert job is not None
            job.cancel_requested = True
            self.session.flush()
        return FakeLLM().classify(request)


class Blocking(LLMClient):
    provider = "fake"

    def __init__(self, parties: int) -> None:
        self.barrier = Barrier(parties)
        self.lock = Lock()
        self.max_in_flight = 0
        self._in_flight = 0

    def classify(
        self,
        request: ClassificationRequest,
        *,
        errors: Sequence[str] = (),
        decision: str | None = None,
    ) -> LLMResponse:
        with self.lock:
            self._in_flight += 1
            self.max_in_flight = max(self.max_in_flight, self._in_flight)
        try:
            self.barrier.wait(timeout=2)
        finally:
            with self.lock:
                self._in_flight -= 1
        return FakeLLM().classify(request)


def test_text_token_estimate_matches_the_fake_client() -> None:
    assert estimate_text_tokens("abcd") == 2
    assert estimate_text_tokens("") == 1


def test_the_completion_cap_is_reserved_on_top_of_the_prompt() -> None:
    item = request("Please send a quote.")
    assert (
        estimate_request_tokens(item, max_output_tokens=50)
        - estimate_request_tokens(item, max_output_tokens=10)
        == 40
    )


def test_a_second_conversation_adds_its_own_tokens() -> None:
    one = estimate_requests([request("one")], max_output_tokens=10)
    two = estimate_requests([request("one"), request("two two")], max_output_tokens=10)

    assert one == BatchEstimate(1, one.tokens)
    assert two.conversations == 2
    assert two.tokens > one.tokens


def test_license_only_reserves_only_its_own_external_workflow_calls() -> None:
    from app.llm import load_prompt_rules
    from app.pipeline.workflow_config import License, Model, Platform, Workflows

    local = request("Release device")
    assert estimate_request_tokens(local, max_output_tokens=20, license_only=True) == 0
    remote = Model(provider="llm", version="configured", prompt="Decide")
    workflows = Workflows(platform=Platform(models=(remote,)), license=License(models=(remote,)))
    config = {
        "workflows": workflows.model_dump(mode="json"),
        "pipeline": {"prompt_rules": load_prompt_rules().model_dump(mode="json")},
    }
    metered = local.model_copy(update={"processing_config": config})
    license_cost = estimate_request_tokens(metered, max_output_tokens=20, license_only=True)
    summary = estimate_request_tokens(local, max_output_tokens=20)
    assert license_cost == summary + estimate_text_tokens(remote.prompt)
    assert estimate_request_tokens(metered, max_output_tokens=20) == summary + 2 * license_cost


def test_oversized_batch_and_budget_are_refused_before_a_plan_runs() -> None:
    capped = judge_plan(BatchEstimate(3, 10), limits=limits(batch_size=2), budget=None)
    budget = MemoryTokenBudget(100, SHANGHAI)
    budget.record("fake", "m", TokenUsage(prompt_tokens=90))
    over = judge_plan(BatchEstimate(1, 20), limits=limits(), budget=budget)

    assert (capped.allowed, capped.reason) == (False, "batch_size")
    assert (over.allowed, over.reason) == (False, "budget")


def test_reprocess_estimate_counts_both_threads_without_calling_the_model(
    db_session: Session,
) -> None:
    two_quotes(db_session)

    estimate = estimate_reprocess(db_session, start=START, end=END, effective=None, limits=limits())

    assert estimate.conversations == 2
    assert estimate.tokens > 0
    again = estimate_reprocess(db_session, start=START, end=END, effective=None, limits=limits())
    assert again == estimate


def test_an_oversized_reprocess_is_rejected_before_any_call(db_session: Session) -> None:
    two_quotes(db_session)

    job = run_reprocess(
        db_session,
        start=START,
        end=END,
        client=Exploding(),
        effective=None,
        limits=limits(batch_size=1),
    )

    assert (job.status, job.reason, job.processed_count) == ("rejected", "batch_size", 0)
    assert job.estimated_count == 2
    assert db_session.scalar(select(func.count()).select_from(ReprocessProposal)) == 0


def test_reprocess_stops_when_the_daily_budget_runs_out(db_session: Session) -> None:
    two_quotes(db_session)
    budget = MemoryTokenBudget(1_000_000, SHANGHAI)
    client = Spend(budget)

    job = run_reprocess(
        db_session,
        start=START,
        end=END,
        client=client,
        effective=None,
        limits=limits(),
        budget=budget,
    )

    assert job.status == "budget_exhausted"
    assert job.processed_count == 1
    assert client.calls == 1
    assert db_session.scalar(select(func.count()).select_from(ReprocessProposal)) == 1


def test_reprocess_range_stops_on_the_token_limit_too(db_session: Session) -> None:
    two_quotes(db_session)

    class LimitOnSecond(LLMClient):
        provider = "fake"

        def __init__(self) -> None:
            self.calls = 0

        def classify(
            self,
            request: ClassificationRequest,
            *,
            errors: Sequence[str] = (),
            decision: str | None = None,
        ) -> LLMResponse:
            self.calls += 1
            if self.calls == 2:
                raise TokenLimitExceeded("stop")
            return FakeLLM().classify(request)

    client = LimitOnSecond()
    proposals = reprocess_range(db_session, start=START, end=END, client=client, effective=None)

    assert client.calls == 2
    assert len(proposals) == 1


def test_a_running_reprocess_can_be_cancelled_between_calls(db_session: Session) -> None:
    two_quotes(db_session)
    client = CancelAfterFirst(db_session)

    job = run_reprocess(
        db_session,
        start=START,
        end=END,
        client=client,
        effective=None,
        limits=limits(concurrency=1),
    )

    assert job.status == "cancelled"
    assert client.calls == 1
    assert job.processed_count == 1


def test_model_calls_stay_within_the_concurrency_cap(db_session: Session) -> None:
    two_quotes(db_session)
    client = Blocking(2)

    job = run_reprocess(
        db_session,
        start=START,
        end=END,
        client=client,
        effective=None,
        limits=limits(concurrency=2),
    )

    assert job.status == "succeeded"
    assert client.max_in_flight == 2
    assert job.processed_count == 2


def test_reprocess_keeps_the_current_result_and_does_not_send(db_session: Session) -> None:
    (thread_id,) = prepare(db_session, msg("<q1@x>", at(2, 10), body_text="Please send a quote."))
    classify_local(db_session, [thread_id], client=Recorder(VALID))
    kept = classification(db_session, thread_id).summary_en

    job = run_reprocess(
        db_session,
        start=START,
        end=END,
        client=FakeLLM(),
        effective=None,
        limits=limits(),
    )

    assert job.status == "succeeded"
    assert classification(db_session, thread_id).summary_en == kept
    proposal = db_session.scalar(select(ReprocessProposal))
    assert proposal is not None
    assert proposal.proposed["summary_en"] != kept
    assert db_session.scalar(select(func.count()).select_from(Digest)) == 0
    assert db_session.scalar(select(func.count()).select_from(Delivery)) == 0


def test_cancel_is_refused_once_the_job_is_not_running(db_session: Session) -> None:
    two_quotes(db_session)
    job = run_reprocess(
        db_session,
        start=START,
        end=END,
        client=Exploding(),
        effective=None,
        limits=limits(batch_size=1),
    )

    with pytest.raises(AppError) as caught:
        cancel_job(db_session, job.id)

    assert caught.value.details is not None
    assert caught.value.details[0]["code"] == "batch_not_running"
    with pytest.raises(AppError) as missing:
        cancel_job(db_session, job.id + 1)
    assert missing.value.status_code == 404


@pytest.fixture
def held_out(api: TestClient, db_session: Session) -> TestClient:
    sign_in(api, db_session, UserRole.ADMIN)
    confirm(api, new_annotation(api, db_session, key="held-1"), "eval")
    confirm(
        api,
        new_annotation(
            api,
            db_session,
            key="held-2",
            body="Please send a quote for a new site license, with pricing for twenty seats.",
        ),
        "eval",
    )
    return api


def test_evaluation_estimate_counts_frozen_cases(held_out: TestClient, db_session: Session) -> None:
    estimate = estimate_evaluation(db_session, effective=None, limits=limits())

    assert estimate.conversations == 2
    assert estimate.tokens > 0


def test_an_oversized_evaluation_does_not_call_or_save(
    held_out: TestClient, db_session: Session
) -> None:
    job = run_evaluation(
        db_session, client=Exploding(), effective=None, limits=limits(batch_size=1)
    )

    assert job.status == "rejected"
    assert job.reason == "batch_size"
    assert db_session.scalar(select(func.count()).select_from(EvalRun)) == 0


def test_evaluation_saves_a_run_only_when_every_case_finishes(
    held_out: TestClient, db_session: Session
) -> None:
    job = run_evaluation(db_session, client=FakeLLM(), effective=None, limits=limits())

    assert job.status == "succeeded"
    assert job.processed_count == 2
    run = db_session.scalar(select(EvalRun))
    assert run is not None
    assert run.case_count == 2
    assert db_session.scalar(select(func.count()).select_from(Digest)) == 0


def test_a_stopped_evaluation_is_not_stored(held_out: TestClient, db_session: Session) -> None:
    cancelled = run_evaluation(
        db_session,
        client=CancelAfterFirst(db_session),
        effective=None,
        limits=limits(),
    )
    assert cancelled.status == "cancelled"
    assert db_session.scalar(select(func.count()).select_from(EvalRun)) == 0

    failed = run_evaluation(db_session, client=Failing(), effective=None, limits=limits())
    assert failed.status == "failed"
    assert db_session.scalar(select(func.count()).select_from(EvalRun)) == 0
