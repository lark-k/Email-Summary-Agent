"""Bounds for a reprocess or evaluation that calls the model.

The estimate is the conversation count and an upper bound on tokens, taken before the
first call. A job that would pass the batch size or the remaining daily budget does not
start. While it runs, only `concurrency` calls are in flight, the daily budget is checked
again before each wave, and a cancel flag stops it before the next wave. Nothing here
sends a digest; a new revision is still required for that.
"""

from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from typing import Any

import structlog
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.learning.annotations import conflict
from app.llm import (
    CategoryInput,
    ClassificationRequest,
    ClassificationResult,
    Classifier,
    ClassifierError,
    LLMClient,
    LLMError,
    PromptRules,
    TokenBudget,
    TokenLimitExceeded,
    build_messages,
    classify,
    load_prompt_rules,
)
from app.models import BatchJob, EffectiveConfig
from app.pipeline.predictions import PredictionLog

logger = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class BatchLimits:
    batch_size: int
    concurrency: int
    max_output_tokens: int

    @classmethod
    def from_settings(cls, settings: Settings) -> "BatchLimits":
        return cls(settings.batch_size, settings.batch_concurrency, settings.llm_max_output_tokens)


@dataclass(frozen=True, slots=True)
class BatchEstimate:
    """Conversations that would be classified, and the token upper bound."""

    conversations: int
    tokens: int


@dataclass(frozen=True, slots=True)
class BatchPlan:
    estimate: BatchEstimate
    allowed: bool
    reason: str | None


@dataclass(frozen=True, slots=True)
class BatchInput:
    request: ClassificationRequest
    history: PredictionLog


@dataclass(frozen=True, slots=True)
class CallResult:
    result: ClassificationResult | None = None
    # `failed` is a model error. `budget` means the call was refused before it was made.
    error: str | None = None


@dataclass(frozen=True, slots=True)
class BatchExecution:
    calls: tuple[CallResult, ...]
    stop: str


def estimate_text_tokens(text: str) -> int:
    """Rough token count, about four characters per token, matching the fake client."""
    return len(text) // 4 + 1


def estimate_request_tokens(request: ClassificationRequest, *, max_output_tokens: int) -> int:
    """Prompt size plus the reserved completion cap. The call may use less."""
    messages = build_messages(request, _rules(request))
    prompt = estimate_text_tokens("".join(message["content"] for message in messages))
    total = prompt + max_output_tokens
    workflows = (request.processing_config or {}).get("workflows")
    if workflows:
        # Include optional LLM adjudicators and fallbacks, even if a successful
        # primary would normally avoid a second call. F94 and GLiNER are local.
        for line in workflows.values():
            for model in line["models"]:
                if model["provider"] == "llm":
                    total += prompt + estimate_text_tokens(model["prompt"]) + max_output_tokens
    return total


def estimate_requests(
    requests: Sequence[ClassificationRequest], *, max_output_tokens: int
) -> BatchEstimate:
    return BatchEstimate(
        conversations=len(requests),
        tokens=sum(
            estimate_request_tokens(request, max_output_tokens=max_output_tokens)
            for request in requests
        ),
    )


def judge_plan(
    estimate: BatchEstimate, *, limits: BatchLimits, budget: TokenBudget | None
) -> BatchPlan:
    """Refuse a selection that is larger than one batch or the tokens still left today."""
    if estimate.conversations > limits.batch_size:
        return BatchPlan(estimate, False, "batch_size")
    if budget is not None and estimate.tokens > _remaining(budget):
        return BatchPlan(estimate, False, "budget")
    return BatchPlan(estimate, True, None)


def offered_categories(
    session: Session, effective: EffectiveConfig | None
) -> tuple[CategoryInput, ...]:
    from app.learning.catalog import offered_categories as catalog_categories

    return catalog_categories(session, effective)


def completion_reserve(request: ClassificationRequest, limits: BatchLimits) -> int:
    model = (request.processing_config or {}).get("model") or {}
    if "llm_max_output_tokens" in model:
        return int(model["llm_max_output_tokens"])
    return limits.max_output_tokens


def open_job(session: Session, *, kind: str, plan: BatchPlan) -> BatchJob:
    job = BatchJob(
        kind=kind,
        status="running" if plan.allowed else "rejected",
        estimated_count=plan.estimate.conversations,
        estimated_tokens=plan.estimate.tokens,
        reason=None if plan.allowed else plan.reason,
        finished_at=None if plan.allowed else func.now(),
    )
    session.add(job)
    session.flush()
    logger.info(
        "batch_planned",
        job_id=job.id,
        kind=kind,
        conversations=plan.estimate.conversations,
        tokens=plan.estimate.tokens,
        allowed=plan.allowed,
        reason=plan.reason,
    )
    return job


def cancel_job(session: Session, job_id: int) -> BatchJob:
    """Ask a running job to stop before its next wave. The calls already sent finish."""
    job = session.get(BatchJob, job_id)
    if job is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    if job.status != "running":
        raise conflict("batch_not_running")
    job.cancel_requested = True
    session.flush()
    return job


def classify_one(
    client: LLMClient,
    request: ClassificationRequest,
    *,
    classifier: Classifier | None = None,
    policy: Any = None,
    history: PredictionLog | None = None,
) -> ClassificationResult:
    """One summary call. A classifier, when given, chooses the category first."""
    workflows = (request.processing_config or {}).get("workflows")
    if workflows:
        from app.pipeline.workflow_config import Workflows
        from app.pipeline.workflows import preview

        return preview(request, client, Workflows.model_validate(workflows), history)
    from app.pipeline.classify import ClassificationPolicy, category_decision

    policy = policy or ClassificationPolicy()
    decided = None
    scores: tuple[dict[str, Any], ...] = ()
    if classifier is not None:
        distribution = classifier.distribute(request)
        decided, score_list, review_low = category_decision(distribution, policy)
        if history is not None:
            history.single(
                classifier.provider,
                distribution.model,
                decided,
                review_low=review_low,
                scores=distribution.probabilities,
            )
        scores = tuple(score_list)
    result = classify(client, request, decided=decided)
    if scores:
        result = replace(result, category_scores=scores)
    elif history is not None:
        history.summary(client.provider, result, policy)
    return result


def execute(
    session: Session,
    job: BatchJob,
    client: LLMClient,
    requests: Sequence[BatchInput],
    *,
    limits: BatchLimits,
    budget: TokenBudget | None,
    checkpoint: Callable[[], None] | None = None,
    classifier: Classifier | None = None,
    policy: Any = None,
) -> BatchExecution:
    """Call the model under the concurrency cap. The caller applies the results.

    `checkpoint` runs after each wave; a background job commits there so its progress is
    visible and a cancel request from another session is not blocked by the row lock.
    """
    calls: list[CallResult] = []
    index = 0
    while index < len(requests):
        if _cancel_requested(session, job.id):
            return BatchExecution(tuple(calls), "cancelled")
        if budget is not None:
            try:
                budget.check()
            except TokenLimitExceeded:
                return BatchExecution(tuple(calls), "budget")
        wave = list(requests[index : index + max(limits.concurrency, 1)])
        results = _call_wave(client, wave, limits.concurrency, classifier, policy)
        for entry in wave:
            # Save successful predictions even if a later model failed or the
            # evaluation cannot be scored. Never touch the session in a worker.
            session.add_all(entry.history.rows)
        # Keep the original positions for proposals but exclude refused calls from progress.
        calls.extend(results)
        refused = sum(item.error == "budget" for item in results)
        job.processed_count = len(calls) - refused
        session.flush()
        if refused:
            return BatchExecution(tuple(calls), "budget")
        index += len(wave)
        if checkpoint is not None:
            checkpoint()
    return BatchExecution(tuple(calls), "completed")


def finish_job(session: Session, job: BatchJob, stop: str) -> BatchJob:
    status, reason = _TERMINAL[stop]
    job.status = status
    job.reason = reason
    job.finished_at = func.greatest(func.now(), BatchJob.started_at)
    session.flush()
    logger.info(
        "batch_finished",
        job_id=job.id,
        kind=job.kind,
        status=status,
        processed=job.processed_count,
        estimated=job.estimated_count,
    )
    return job


def fail_abandoned_jobs(session: Session) -> int:
    """Jobs still running when the process that ran them stopped can never finish."""
    jobs = session.scalars(
        select(BatchJob).where(BatchJob.status == "running").with_for_update(skip_locked=True)
    ).all()
    for job in jobs:
        finish_job(session, job, "failed")
    if jobs:
        logger.warning("batch_jobs_abandoned", job_ids=[job.id for job in jobs])
    return len(jobs)


_TERMINAL = {
    "completed": ("succeeded", "completed"),
    "cancelled": ("cancelled", "cancelled"),
    "budget": ("budget_exhausted", "budget"),
    "failed": ("failed", "failed"),
}


def _rules(request: ClassificationRequest) -> PromptRules:
    config = request.processing_config
    if config is not None:
        return PromptRules.model_validate(config["pipeline"]["prompt_rules"])
    return load_prompt_rules()


def _remaining(budget: TokenBudget) -> int:
    return max(budget.daily_limit - budget.used(budget.today()), 0)


def _cancel_requested(session: Session, job_id: int) -> bool:
    return bool(session.scalar(select(BatchJob.cancel_requested).where(BatchJob.id == job_id)))


def _call_one(
    client: LLMClient,
    entry: BatchInput,
    classifier: Classifier | None,
    policy: Any,
) -> CallResult:
    try:
        return CallResult(
            classify_one(
                client, entry.request, classifier=classifier, policy=policy, history=entry.history
            )
        )
    except TokenLimitExceeded:
        return CallResult(error="budget")
    except (LLMError, ClassifierError):
        return CallResult(error="failed")


def _call_wave(
    client: LLMClient,
    requests: Sequence[BatchInput],
    concurrency: int,
    classifier: Classifier | None,
    policy: Any,
) -> list[CallResult]:
    if concurrency <= 1 or len(requests) <= 1:
        return [_call_one(client, request, classifier, policy) for request in requests]
    workers = min(concurrency, len(requests))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [
            pool.submit(_call_one, client, request, classifier, policy) for request in requests
        ]
        return [future.result() for future in futures]
