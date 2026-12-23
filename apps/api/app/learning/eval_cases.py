"""Freeze a held-out confirmation into the smallest input the evaluation can rerun."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import structlog
from sqlalchemy import not_, select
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
    estimate_request_tokens,
    execute,
    finish_job,
    judge_plan,
    offered_categories,
    open_job,
)
from app.learning.configs import config_hash, runtime_snapshot
from app.learning.datasets import restriction_filter
from app.learning.history_baselines import LICENSE
from app.learning.metrics import EvalReport, ScoredCase, score_cases
from app.learning.restrictions import Restrictions
from app.llm import (
    ClassificationRequest,
    ClassificationResult,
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
    EvalLicenseReport,
    EvalResult,
    EvalRun,
    Message,
)
from app.models.enums import CategoryCode, SenderKind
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
    limit = settings.eval_max_messages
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
    text = _clip("\n\n".join(parts), settings.eval_max_chars)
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
    predictions: dict[int, dict[str, Any] | None] | None = None,
) -> EvalRun:
    run = EvalRun(
        effective_config_id=effective_config_id,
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


@dataclass(frozen=True, slots=True)
class HeldOutEstimate(BatchEstimate):
    platform_cases: int
    license_cases: int


def _estimate(
    items: list[tuple[EvalCase, ClassificationRequest]], limits: BatchLimits
) -> HeldOutEstimate:
    return HeldOutEstimate(
        conversations=len(items),
        platform_cases=sum(case.business_line == "platform" for case, _ in items),
        license_cases=sum(case.license_label is not None for case, _ in items),
        tokens=sum(
            estimate_request_tokens(
                request,
                max_output_tokens=completion_reserve(request, limits),
                license_only=case.business_line == "license",
            )
            for case, request in items
        ),
    )


def estimate_evaluation(
    session: Session, *, effective: EffectiveConfig | None, limits: BatchLimits
) -> HeldOutEstimate:
    """Held-out conversations and their token upper bound. Does not call the model."""
    return _estimate(_eval_items(session, effective), limits)


def run_evaluation(
    session: Session,
    *,
    client: LLMClient,
    effective: EffectiveConfig | None,
    limits: BatchLimits,
    budget: TokenBudget | None = None,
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
    )


def start_evaluation(
    session: Session,
    *,
    effective: EffectiveConfig | None,
    limits: BatchLimits,
    budget: TokenBudget | None,
    user_id: int | None = None,
    multiple_batches: bool = False,
) -> BatchJob:
    """Plan the run and open its job; a refused plan finishes the job at once."""
    items = _eval_items(session, effective)
    if multiple_batches and not items:
        raise conflict("no_evaluation_examples")
    plan = judge_plan(
        _estimate(items, limits),
        limits=limits,
        budget=budget,
        multiple_batches=multiple_batches,
    )
    job = open_job(session, kind="eval", plan=plan)
    job.effective_config_id = effective.id if effective else None
    job.created_by_id = user_id
    job.params = {
        "case_ids": [case.id for case, _request in items],
        "dataset_version": _dataset_version([case for case, _ in items]),
    }
    if multiple_batches:
        job.params["batch_size"] = limits.batch_size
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
) -> BatchJob:
    """Classify the cases fixed when the job was planned and save the run if all finished."""
    items = _eval_items(session, effective, case_ids=job.params.get("case_ids"))
    if job.params.get("case_ids") != [case.id for case, _ in items] or job.params.get(
        "dataset_version"
    ) != _dataset_version([case for case, _ in items]):
        finish_job(session, job, "failed")
        return job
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
                license_only=case.business_line == "license",
            )
            for case, request in items
        ],
        limits=limits,
        budget=budget,
        checkpoint=checkpoint,
    )
    if execution.stop != "completed" or any(call.error for call in execution.calls):
        finish_job(session, job, "failed" if execution.stop == "completed" else execution.stop)
        return job
    # Each shared input ran both workflows once. Only the platform cases feed
    # the release gate. License-only cases have no platform label or summary.
    scored = []
    predictions = {}
    license_rows = []
    for item, call in zip(items, execution.calls, strict=True):
        case, _ = item
        code = call.license_code
        if case.business_line == "platform":
            scored.append((case, _scored(item, call.result)))
            predictions[case.id] = call.result.predictions if call.result else None
            code = ((predictions[case.id] or {}).get("license") or {}).get("code")
        if case.license_label is not None:
            if code not in LICENSE:
                return finish_job(session, job, "failed")
            license_rows.append((case, code))
    run = save_eval_run(
        session,
        scored,
        score_cases([result for _, result in scored]),
        predictions=predictions,
        effective_config_id=effective.id if effective else None,
    )
    if license_rows:
        save_license_report(session, run.id, license_rows)
    job.eval_run_id = run.id
    finish_job(session, job, "completed")
    return job


def eval_posts(case: EvalCase) -> list[str]:
    """Restore the same frozen message boundaries for gate and independent model runs."""
    starts = case.post_starts or [0]
    ends = [*(i - 2 for i in starts[1:]), len(case.text)]
    return [case.text[start:end] for start, end in zip(starts, ends, strict=True)]


def _eval_items(
    session: Session, effective: EffectiveConfig | None, *, case_ids: list[int] | None = None
) -> list[tuple[EvalCase, ClassificationRequest]]:
    offered = offered_categories(session, effective)
    config = runtime_snapshot(effective.snapshot) if effective else None
    items: list[tuple[EvalCase, ClassificationRequest]] = []
    # The frozen set is a union. Each case can contribute to one or both reports.
    query = (
        select(EvalCase)
        .join(AnnotationConfirmation)
        .where(
            EvalCase.disabled_at.is_(None),
            EvalCase.text != "",
            AnnotationConfirmation.active,
            AnnotationConfirmation.purpose == "eval",
            not_(restriction_filter(Restrictions.load(session), EvalCase.thread_id)),
        )
        .order_by(EvalCase.id)
    )
    if case_ids is not None:
        query = query.where(EvalCase.id.in_(case_ids))
    cases = session.scalars(query).all()
    if not offered and any(case.business_line == "platform" for case in cases):
        raise conflict("eval_categories_required")
    for case in cases:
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
                            text=part,
                        )
                        for part in eval_posts(case)
                    ),
                    categories=offered,
                    processing_config=config,
                ),
            )
        )
    return items


def _dataset_version(cases: list[EvalCase]) -> str:
    return config_hash(
        [
            (
                c.id,
                c.thread_id,
                c.business_line,
                c.category,
                c.license_label,
                c.is_marketing,
                c.subject,
                c.text,
                c.post_starts,
            )
            for c in sorted(cases, key=lambda case: case.id)
        ]
    )


def save_license_report(
    session: Session,
    run_id: int,
    rows: list[tuple[EvalCase, str]],
    *,
    supplemented: bool = False,
) -> EvalLicenseReport:
    """Attach an immutable, label-only aggregate. A second report cannot overwrite it."""
    if not rows or len({case.id for case, _ in rows}) != len(rows):
        raise ValueError("Expected distinct License cases")
    matrix = {code: dict.fromkeys(LICENSE, 0) for code in LICENSE}
    for case, predicted in rows:
        if case.license_label not in LICENSE or predicted not in LICENSE:
            raise ValueError("Invalid License label")
        matrix[case.license_label][predicted] += 1
    report = EvalLicenseReport(
        eval_run_id=run_id,
        dataset_version=_dataset_version([case for case, _ in rows]),
        shared_count=sum(case.business_line == "platform" for case, _ in rows),
        confusion=matrix,
        supplemented=supplemented,
    )
    session.add(report)
    session.flush()
    return report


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
