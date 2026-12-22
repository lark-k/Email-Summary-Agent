"""Reclassify a date range without touching the current result until it is confirmed.

The normal classifier skips a thread whose latest customer mail is already covered.
This path calls the model anyway, stores a proposal and a field diff, and leaves
locked annotation fields unchanged when the proposal is applied.
"""

from collections.abc import Callable
from datetime import datetime
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.errors import AppError, ErrorCode
from app.learning.annotations import conflict
from app.learning.batch import (
    BatchEstimate,
    BatchInput,
    BatchJob,
    BatchLimits,
    classify_one,
    completion_reserve,
    estimate_requests,
    execute,
    finish_job,
    judge_plan,
    offered_categories,
    open_job,
)
from app.llm import (
    ClassificationRequest,
    Classifier,
    ClassifierError,
    LLMClient,
    LLMError,
    TokenBudget,
    TokenLimitExceeded,
)
from app.models import Category, Classification, EffectiveConfig, Message, ReprocessProposal, Thread
from app.models.enums import CategoryCode, Signal
from app.pipeline.classify import ClassificationPolicy, customer_messages
from app.pipeline.coordination import category_code, category_confidence, platform_review_flags
from app.pipeline.predictions import PredictionLog

logger = structlog.get_logger(__name__)

COMPARED = (
    "category",
    "confidence",
    "category_scores",
    "is_marketing",
    "summary_en",
    "summary_zh",
    "customer",
    "ask",
    "signals",
)


def reprocess_range(
    session: Session,
    *,
    start: datetime,
    end: datetime,
    client: LLMClient,
    effective: EffectiveConfig | None,
    policy: ClassificationPolicy,
    classifier: Classifier | None = None,
) -> list[ReprocessProposal]:
    """Classify every thread with customer mail in ``[start, end)``, cache included."""
    work, codes = _reprocess_work(session, start=start, end=end, effective=effective, policy=policy)
    proposals: list[ReprocessProposal] = []
    for thread, request in work:
        history = _history(thread, effective)
        try:
            result = classify_one(
                client, request, classifier=classifier, policy=policy, history=history
            )
        except TokenLimitExceeded:
            logger.warning("reprocess_budget_exhausted", thread_id=thread.id)
            break
        except (LLMError, ClassifierError):
            logger.warning("reprocess_failed", thread_id=thread.id)
            continue
        finally:
            session.add_all(history.rows)
        proposals.append(_save_proposal(session, thread, result, effective, codes))
    session.flush()
    logger.info("reprocess_proposed", count=len(proposals))
    return proposals


def estimate_reprocess(
    session: Session,
    *,
    start: datetime,
    end: datetime,
    effective: EffectiveConfig | None,
    policy: ClassificationPolicy,
    limits: BatchLimits,
) -> BatchEstimate:
    """Conversation count and token upper bound for the range. Does not call the model."""
    work, _codes = _reprocess_work(
        session, start=start, end=end, effective=effective, policy=policy
    )
    reserve = _reserve(work, limits)
    return estimate_requests([request for _thread, request in work], max_output_tokens=reserve)


def run_reprocess(
    session: Session,
    *,
    start: datetime,
    end: datetime,
    client: LLMClient,
    effective: EffectiveConfig | None,
    policy: ClassificationPolicy,
    limits: BatchLimits,
    budget: TokenBudget | None = None,
    classifier: Classifier | None = None,
) -> BatchJob:
    """Estimate the range, then classify it inside the batch, budget and cancel limits.

    Proposals stay pending. This does not send a digest.
    """
    job = start_reprocess(
        session,
        start=start,
        end=end,
        effective=effective,
        policy=policy,
        limits=limits,
        budget=budget,
    )
    if job.status != "running":
        return job
    return finish_reprocess(
        session,
        job,
        client=client,
        effective=effective,
        policy=policy,
        limits=limits,
        budget=budget,
        classifier=classifier,
    )


def start_reprocess(
    session: Session,
    *,
    start: datetime,
    end: datetime,
    effective: EffectiveConfig | None,
    policy: ClassificationPolicy,
    limits: BatchLimits,
    budget: TokenBudget | None,
    user_id: int | None = None,
) -> BatchJob:
    """Plan the range and open its job; a refused plan finishes the job at once."""
    work, _codes = _reprocess_work(
        session, start=start, end=end, effective=effective, policy=policy
    )
    reserve = _reserve(work, limits)
    plan = judge_plan(
        estimate_requests([request for _thread, request in work], max_output_tokens=reserve),
        limits=limits,
        budget=budget,
    )
    job = open_job(session, kind="reprocess", plan=plan)
    job.effective_config_id = effective.id if effective else None
    job.example_set_version_id = effective.example_set_version_id if effective else None
    job.created_by_id = user_id
    job.params = {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "thread_ids": [thread.id for thread, _request in work],
    }
    session.flush()
    return job


def finish_reprocess(
    session: Session,
    job: BatchJob,
    *,
    client: LLMClient,
    effective: EffectiveConfig | None,
    policy: ClassificationPolicy,
    limits: BatchLimits,
    budget: TokenBudget | None = None,
    checkpoint: Callable[[], None] | None = None,
    classifier: Classifier | None = None,
) -> BatchJob:
    """Classify the threads fixed when the job was planned and store pending proposals."""
    work, codes = _reprocess_work(
        session,
        start=datetime.fromisoformat(job.params["start"]),
        end=datetime.fromisoformat(job.params["end"]),
        effective=effective,
        policy=policy,
        thread_ids=job.params.get("thread_ids"),
    )
    execution = execute(
        session,
        job,
        client,
        [BatchInput(request, _history(thread, effective, job.id)) for thread, request in work],
        limits=limits,
        budget=budget,
        checkpoint=checkpoint,
        classifier=classifier,
        policy=policy,
    )
    for (thread, _request), outcome in zip(work, execution.calls, strict=False):
        if outcome.error == "budget":
            continue
        if outcome.error == "failed" or outcome.result is None:
            logger.warning("reprocess_failed", thread_id=thread.id)
            continue
        _save_proposal(session, thread, outcome.result, effective, codes)
    finish_job(session, job, execution.stop)
    session.flush()
    return job


def apply_proposal(session: Session, proposal_id: int) -> Classification:
    """Copy unlocked fields from a pending proposal onto the current classification."""
    proposal = session.get(ReprocessProposal, proposal_id)
    if proposal is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    if proposal.status != "pending":
        raise conflict("reprocess_not_pending")
    thread = session.scalar(
        select(Thread)
        .where(Thread.id == proposal.thread_id)
        .options(selectinload(Thread.classification))
    )
    assert thread is not None
    row = thread.classification
    if row is None:
        row = Classification(thread_id=thread.id)
        session.add(row)
        thread.classification = row
    categories = {item.code: item.id for item in session.scalars(select(Category))}
    for change in proposal.diff:
        key = (
            "category" if change["field"] in ("confidence", "category_scores") else change["field"]
        )
        if change["locked"] or key in (row.locked_fields or ()):
            continue
        _assign(row, change["field"], change["after"], categories)
    if "category" not in (row.locked_fields or ()):
        row.platform_result = (proposal.proposed.get("predictions") or {}).get("platform")
        if row.platform_result is not None:
            displayed = next((c for c, cid in categories.items() if cid == row.category_id), None)
            row.review_reasons = platform_review_flags(
                row.platform_result, displayed, row.review_reasons or []
            )
            row.needs_review = bool(row.review_reasons)
    if proposal.effective_config_id is not None:
        config = session.get(EffectiveConfig, proposal.effective_config_id)
        row.effective_config_id = proposal.effective_config_id
        row.effective_config_hash = config.content_hash if config else None
    row.classified_message_id = proposal.classified_message_id
    proposal.status = "applied"
    session.flush()
    return row


def discard_proposal(session: Session, proposal_id: int) -> ReprocessProposal:
    proposal = session.get(ReprocessProposal, proposal_id)
    if proposal is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    if proposal.status != "pending":
        raise conflict("reprocess_not_pending")
    proposal.status = "discarded"
    session.flush()
    return proposal


def _reprocess_work(
    session: Session,
    *,
    start: datetime,
    end: datetime,
    effective: EffectiveConfig | None,
    policy: ClassificationPolicy,
    thread_ids: list[int] | None = None,
) -> tuple[list[tuple[Thread, ClassificationRequest]], dict[int, str]]:
    if start >= end:
        raise conflict("reprocess_range_invalid")
    codes = {row.id: row.code for row in session.scalars(select(Category))}
    offered = offered_categories(session, effective)
    query = select(Thread).where(
        Thread.last_customer_message_at >= start,
        Thread.last_customer_message_at < end,
    )
    if thread_ids is not None:
        query = query.where(Thread.id.in_(thread_ids))
    threads = session.scalars(
        query.options(
            selectinload(Thread.messages).selectinload(Message.exclusion),
            selectinload(Thread.classification),
        ).order_by(Thread.id)
    ).all()
    work: list[tuple[Thread, ClassificationRequest]] = []
    from app.learning.restrictions import Restrictions

    restrictions = Restrictions.load(session)
    for thread in threads:
        if restrictions.blocks(thread):
            continue
        customer = customer_messages(thread.messages)
        if not customer:
            continue
        dual = effective is not None and effective.snapshot.get("workflows")
        recent = customer if dual else customer[-policy.max_messages :]
        if any(message.cleaned_body is None for message in recent):
            continue
        request = ClassificationRequest(
            thread_key=str(thread.id),
            subject=thread.subject,
            messages=tuple(_message_input(message) for message in recent),
            categories=offered,
            processing_config=effective.snapshot if effective else None,
        )
        work.append((thread, request))
    return work, codes


def _save_proposal(
    session: Session,
    thread: Thread,
    result: Any,
    effective: EffectiveConfig | None,
    codes: dict[int, str],
) -> ReprocessProposal:
    proposal = _pending(session, thread.id)
    if proposal is None:
        proposal = ReprocessProposal(thread_id=thread.id, status="pending")
        session.add(proposal)
    proposal.effective_config_id = effective.id if effective else None
    proposal.classified_message_id = _latest_customer_id(thread)
    proposal.proposed = _proposed(result)
    if result.predictions:
        from app.pipeline.workflows import platform_scores

        proposal.proposed["predictions"] = result.predictions
        prediction = result.predictions["platform"]
        proposal.proposed.update(
            category=category_code(prediction),
            confidence=category_confidence(prediction),
            category_scores=platform_scores(prediction),
        )
    proposal.diff = _diff(thread.classification, proposal.proposed, codes)
    return proposal


def _history(
    thread: Thread, effective: EffectiveConfig | None, job_id: int | None = None
) -> PredictionLog:
    return PredictionLog(
        thread_id=thread.id,
        message_id=_latest_customer_id(thread),
        effective_config_id=effective.id if effective else None,
        batch_job_id=job_id,
        source="reprocess",
    )


def _latest_customer_id(thread: Thread) -> int:
    customer = customer_messages(thread.messages)
    return customer[-1].id


def _reserve(work: list[tuple[Thread, ClassificationRequest]], limits: BatchLimits) -> int:
    if not work:
        return limits.max_output_tokens
    return completion_reserve(work[0][1], limits)


def _message_input(message: Message) -> Any:
    from app.llm import MessageInput

    return MessageInput(
        sender_name=message.from_name,
        sender_address=message.from_address or "unknown@unknown",
        sent_at=message.internal_date,
        text=message.cleaned_body or "",
        signature=message.signature,
        attachments=tuple(message.attachment_names),
    )


def _proposed(result: Any) -> dict[str, Any]:
    output = result.output
    if output is None:
        return {
            "category": CategoryCode.UNCLASSIFIED.value,
            "confidence": None,
            "is_marketing": None,
            "summary_en": None,
            "summary_zh": None,
            "customer": None,
            "ask": None,
            "signals": [],
            "category_scores": [],
        }
    return {
        "category": output.category,
        "confidence": output.confidence,
        "is_marketing": output.is_marketing,
        "summary_en": output.summary_en,
        "summary_zh": output.summary_zh,
        "customer": output.customer,
        "ask": output.ask,
        "signals": [item.value for item in output.signals],
        "category_scores": [dict(item) for item in result.category_scores],
    }


def _diff(
    row: Classification | None, proposed: dict[str, Any], codes: dict[int, str]
) -> list[dict[str, Any]]:
    locked = set(row.locked_fields or ()) if row is not None else set()
    current = _current(row, codes)
    changes = []
    for field in COMPARED:
        before, after = current[field], proposed[field]
        if before == after:
            continue
        name = "category" if field in ("confidence", "category_scores") else field
        changes.append({"field": field, "before": before, "after": after, "locked": name in locked})
    return changes


def _current(row: Classification | None, codes: dict[int, str]) -> dict[str, Any]:
    if row is None:
        return {
            field: [] if field in ("signals", "category_scores") else None for field in COMPARED
        }
    return {
        "category": codes.get(row.category_id) if row.category_id else None,
        "confidence": row.confidence,
        "is_marketing": row.is_marketing,
        "summary_en": row.summary_en,
        "summary_zh": row.summary_zh,
        "customer": row.customer,
        "ask": row.ask,
        "signals": list(row.signals or []),
        "category_scores": [dict(item) for item in (row.category_scores or [])],
    }


def _assign(row: Classification, field: str, value: Any, categories: dict[str, int]) -> None:
    if field == "category":
        row.category_id = categories[str(value)]
        return
    if field == "signals":
        if "needs_reply" in (row.locked_fields or ()):
            kept = [item for item in value if item != Signal.AWAITING_REPLY.value]
            if Signal.AWAITING_REPLY.value in (row.signals or []):
                kept.append(Signal.AWAITING_REPLY.value)
            value = kept
        row.signals = value
        return
    setattr(row, field, value)


def _pending(session: Session, thread_id: int) -> ReprocessProposal | None:
    return session.scalar(
        select(ReprocessProposal).where(
            ReprocessProposal.thread_id == thread_id, ReprocessProposal.status == "pending"
        )
    )
