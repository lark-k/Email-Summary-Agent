"""Freeze a held-out confirmation into the smallest input the evaluation can rerun."""

from collections.abc import Callable, Sequence
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.config import Settings
from app.core.errors import AppError
from app.learning.annotations import conflict
from app.learning.batch import (
    BatchEstimate,
    BatchInput,
    BatchJob,
    BatchLimits,
    completion_reserve,
    estimate_requests,
    execute,
    finish_job,
    judge_plan,
    offered_categories,
    open_job,
)
from app.learning.configs import config_hash
from app.learning.metrics import EvalReport, ScoredCase, score_cases
from app.llm import (
    ClassificationRequest,
    ClassificationResult,
    Classifier,
    LLMClient,
    MessageInput,
    TokenBudget,
)
from app.models import (
    Annotation,
    AnnotationConfirmation,
    Classification,
    EffectiveConfig,
    EvalCase,
    EvalResult,
    EvalRun,
    Message,
)
from app.models.enums import CategoryCode, SenderKind
from app.pipeline.classify import ClassificationPolicy
from app.pipeline.predictions import PredictionLog

logger = structlog.get_logger(__name__)


def freeze_eval_case(
    session: Session, confirmation_id: int, *, settings: Settings, strict: bool = True
) -> EvalCase | None:
    """Store the cleaned customer text and expected label. Training confirmations are ignored."""
    try:
        confirmation = session.get(AnnotationConfirmation, confirmation_id)
        if confirmation is None or not confirmation.active or confirmation.purpose != "eval":
            if strict and (confirmation is None or confirmation.purpose == "eval"):
                raise conflict("eval_case_required")
            return None
        existing = session.scalar(
            select(EvalCase).where(EvalCase.confirmation_id == confirmation.id)
        )
        if existing is not None:
            return existing
        annotation = session.get_one(Annotation, confirmation.annotation_id)
        messages = session.scalars(
            select(Message)
            .where(Message.thread_id == annotation.thread_id)
            .order_by(Message.internal_date, Message.dedup_key)
            .options(selectinload(Message.exclusion))
        ).all()
        parts = customer_parts(messages, settings)
        if not parts:
            raise conflict("eval_case_cleaned_input_required")
        from app.learning.restrictions import ensure_allowed

        ensure_allowed(session, annotation.thread_id)
        classification = session.scalar(
            select(Classification).where(Classification.thread_id == annotation.thread_id)
        )
    except AppError as exc:
        if strict or exc.status_code != 409:
            raise
        logger.info(
            "eval_case_freeze_skipped",
            confirmation_id=confirmation_id,
            code=exc.details[0]["code"],
        )
        return None
    from app.models import Thread

    subject = session.get_one(Thread, annotation.thread_id).subject
    case = build_eval_case(
        confirmation,
        annotation,
        subject=subject,
        parts=parts,
        settings=settings,
        is_marketing=bool(classification and classification.is_marketing),
        platform=not annotation.is_license,
    )
    session.add(case)
    session.flush()
    logger.info(
        "eval_case_frozen",
        confirmation_id=confirmation.id,
        eval_case_id=case.id,
        category=case.category,
    )
    return case


def customer_parts(
    messages: Sequence[Message],
    settings: Settings,
    *,
    keep_opening: bool = False,
) -> list[str]:
    customer = [
        message
        for message in messages
        if message.sender_kind == SenderKind.CUSTOMER and message.exclusion is None
    ]
    limit = settings.example_max_messages
    if keep_opening:
        # An empty follow-up must not displace the original customer request.
        customer = [m for m in customer if m.cleaned_body is None or m.cleaned_body.strip()]
        if len(customer) > limit:
            customer = customer[:1] + (customer[1 - limit :] if limit > 1 else [])
    else:
        customer = customer[-limit:]
    if any(message.cleaned_body is None for message in customer):
        return []
    return [part for message in customer if (part := (message.cleaned_body or "").strip())]


def build_eval_case(
    confirmation: AnnotationConfirmation,
    annotation: Annotation,
    *,
    subject: str | None,
    parts: list[str],
    settings: Settings,
    is_marketing: bool,
    platform: bool,
) -> EvalCase:
    """Freeze only the eligible customer input. Empty historical cases keep their identity."""
    text = _clip("\n\n".join(parts), settings.example_max_chars)
    values = {
        "confirmation_id": confirmation.id,
        "thread_id": annotation.thread_id,
        "category": confirmation.category if platform else None,
        "business_line": "platform" if platform else "license",
        "license_label": annotation.license_label,
        "subtype": annotation.subtype,
        "is_marketing": is_marketing,
        "subject": (subject or "")[:200] or None,
        "text": text,
    }
    starts = []
    offset = 0
    for part in parts:
        if offset >= len(text):
            break
        starts.append(offset)
        offset += len(part) + 2
    return EvalCase(**values, content_hash=config_hash(values), post_starts=starts)


def save_eval_run(
    session: Session,
    cases: list[tuple[EvalCase, ScoredCase]],
    report: EvalReport,
    *,
    effective_config_id: int | None = None,
    example_set_version_id: int | None = None,
    predictions: dict[int, dict[str, Any] | None] | None = None,
) -> EvalRun:
    run = EvalRun(
        effective_config_id=effective_config_id,
        example_set_version_id=example_set_version_id,
        macro_f1=report.macro_f1,
        ad_false_kill_rate=report.ad_false_kill_rate,
        parsing_pass_rate=report.parsing_pass_rate,
        recall=report.recall,
        confusion=report.confusion,
        case_count=report.case_count,
    )
    session.add(run)
    session.flush()
    session.add_all(
        EvalResult(
            eval_run_id=run.id,
            eval_case_id=case.id,
            expected_category=scored.expected,
            predicted_category=scored.predicted,
            expected_marketing=scored.expected_marketing,
            predicted_marketing=scored.predicted_marketing,
            correct=scored.expected == scored.predicted,
            predictions=predictions.get(case.id) if predictions else None,
        )
        for case, scored in cases
    )
    session.flush()
    return run


def _clip(value: str, limit: int) -> str:
    return value.strip()[:limit]


def estimate_evaluation(
    session: Session, *, effective: EffectiveConfig | None, limits: BatchLimits
) -> BatchEstimate:
    """Held-out conversations and their token upper bound. Does not call the model."""
    items = _eval_items(session, effective)
    return estimate_requests(
        [request for _case, request in items], max_output_tokens=_eval_reserve(items, limits)
    )


def run_evaluation(
    session: Session,
    *,
    client: LLMClient,
    effective: EffectiveConfig | None,
    limits: BatchLimits,
    budget: TokenBudget | None = None,
    classifier: Classifier | None = None,
) -> BatchJob:
    """Classify every frozen case inside the batch limits, then store one complete run.

    A case that does not fit the batch size or the remaining budget is not called. A run
    that stops early is not saved, so a partial set cannot be compared as the held-out set.
    This does not send a digest.
    """
    job = start_evaluation(
        session,
        effective=effective,
        limits=limits,
        budget=budget,
        example_set_version_id=effective.example_set_version_id if effective else None,
    )
    if job.status != "running":
        return job
    return finish_evaluation(
        session,
        job,
        client=client,
        effective=effective,
        limits=limits,
        budget=budget,
        classifier=classifier,
    )


def start_evaluation(
    session: Session,
    *,
    effective: EffectiveConfig | None,
    limits: BatchLimits,
    budget: TokenBudget | None,
    example_set_version_id: int | None,
    user_id: int | None = None,
) -> BatchJob:
    """Plan the run and open its job; a refused plan finishes the job at once.

    The run is recorded against `example_set_version_id`. A baseline of the active
    configuration pins the candidate's set, so the gate compares the two on one set.
    """
    items = _eval_items(session, effective)
    plan = judge_plan(
        estimate_requests(
            [request for _case, request in items], max_output_tokens=_eval_reserve(items, limits)
        ),
        limits=limits,
        budget=budget,
    )
    job = open_job(session, kind="eval", plan=plan)
    job.effective_config_id = effective.id if effective else None
    job.example_set_version_id = example_set_version_id
    job.created_by_id = user_id
    job.params = {"case_ids": [case.id for case, _request in items]}
    session.flush()
    return job


def finish_evaluation(
    session: Session,
    job: BatchJob,
    *,
    client: LLMClient,
    effective: EffectiveConfig | None,
    limits: BatchLimits,
    budget: TokenBudget | None = None,
    checkpoint: Callable[[], None] | None = None,
    classifier: Classifier | None = None,
) -> BatchJob:
    """Classify the cases fixed when the job was planned and save the run if all finished."""
    items = _eval_items(session, effective, case_ids=job.params.get("case_ids"))
    recorded = effective.snapshot.get("classification") if effective is not None else None
    policy = (
        ClassificationPolicy(**recorded) if isinstance(recorded, dict) else ClassificationPolicy()
    )
    execution = execute(
        session,
        job,
        client,
        [
            BatchInput(
                request,
                PredictionLog(
                    thread_id=case.thread_id,
                    confirmation_id=case.confirmation_id,
                    effective_config_id=job.effective_config_id,
                    batch_job_id=job.id,
                    source="eval",
                ),
            )
            for case, request in items
        ],
        limits=limits,
        budget=budget,
        checkpoint=checkpoint,
        classifier=classifier,
        policy=policy,
    )
    if execution.stop != "completed" or any(call.error for call in execution.calls):
        finish_job(session, job, "failed" if execution.stop == "completed" else execution.stop)
        return job
    scored = [_scored(case, call.result) for case, call in zip(items, execution.calls, strict=True)]
    run = save_eval_run(
        session,
        [(case, item) for (case, _request), item in zip(items, scored, strict=True)],
        score_cases(scored),
        predictions={
            case.id: call.result.predictions if call.result else None
            for (case, _), call in zip(items, execution.calls, strict=True)
        },
        effective_config_id=effective.id if effective else None,
        example_set_version_id=job.example_set_version_id,
    )
    job.eval_run_id = run.id
    finish_job(session, job, "completed")
    return job


def _eval_items(
    session: Session, effective: EffectiveConfig | None, *, case_ids: list[int] | None = None
) -> list[tuple[EvalCase, ClassificationRequest]]:
    offered = offered_categories(session, effective)
    config = effective.snapshot if effective else None
    items: list[tuple[EvalCase, ClassificationRequest]] = []
    # The legacy evaluator scores platform categories only. Keep License targets separate.
    query = (
        select(EvalCase)
        .join(AnnotationConfirmation)
        .where(
            EvalCase.disabled_at.is_(None),
            EvalCase.text != "",
            EvalCase.business_line == "platform",
            AnnotationConfirmation.active,
        )
        .order_by(EvalCase.id)
    )
    if case_ids is not None:
        query = query.where(EvalCase.id.in_(case_ids))
    cases = session.scalars(query).all()
    if cases and not offered:
        raise conflict("eval_categories_required")
    for case in cases:
        starts = (case.post_starts or [0]) if config and config.get("workflows") else [0]
        ends = [*(i - 2 for i in starts[1:]), len(case.text)]
        items.append(
            (
                case,
                ClassificationRequest(
                    thread_key=str(case.thread_id),
                    subject=case.subject,
                    messages=tuple(
                        MessageInput(
                            sender_address="held-out@evaluation.invalid",
                            sent_at=case.created_at,
                            text=case.text[start:end],
                        )
                        for start, end in zip(starts, ends, strict=True)
                    ),
                    categories=offered,
                    processing_config=config,
                ),
            )
        )
    return items


def _eval_reserve(items: list[tuple[EvalCase, ClassificationRequest]], limits: BatchLimits) -> int:
    if not items:
        return limits.max_output_tokens
    return completion_reserve(items[0][1], limits)


def _scored(
    item: tuple[EvalCase, ClassificationRequest], result: ClassificationResult | None
) -> ScoredCase:
    from app.pipeline.coordination import category_code

    case = item[0]
    output = getattr(result, "output", None)
    platform = (result.predictions or {}).get("platform") if result else None
    predicted = output.category if output is not None else CategoryCode.UNCLASSIFIED.value
    return ScoredCase(
        expected=case.category,
        predicted=category_code(platform) if platform else predicted,
        expected_marketing=case.is_marketing,
        predicted_marketing=bool(output.is_marketing) if output is not None else False,
    )
