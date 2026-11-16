"""Reclassify a date range without touching the current result until it is confirmed.

The normal classifier skips a thread whose latest customer mail is already covered.
This path calls the model anyway, stores a proposal and a field diff, and leaves
locked annotation fields unchanged when the proposal is applied.
"""

from datetime import datetime
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.errors import AppError, ErrorCode
from app.learning.annotations import conflict
from app.llm import ClassificationRequest, LLMClient, LLMError, classify
from app.models import Category, Classification, EffectiveConfig, Message, ReprocessProposal, Thread
from app.models.enums import CategoryCode, Signal
from app.pipeline.classify import ClassificationPolicy, customer_messages

logger = structlog.get_logger(__name__)

COMPARED = (
    "category",
    "confidence",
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
) -> list[ReprocessProposal]:
    """Classify every thread with customer mail in ``[start, end)``, cache included."""
    if start >= end:
        raise conflict("reprocess_range_invalid")
    categories = session.scalars(select(Category)).all()
    codes = {row.id: row.code for row in categories}
    threads = session.scalars(
        select(Thread)
        .where(
            Thread.last_customer_message_at >= start,
            Thread.last_customer_message_at < end,
        )
        .options(
            selectinload(Thread.messages).selectinload(Message.exclusion),
            selectinload(Thread.classification),
        )
        .order_by(Thread.id)
    ).all()
    proposals: list[ReprocessProposal] = []
    offered = _offered(effective, categories)
    for thread in threads:
        customer = customer_messages(thread.messages)
        if not customer:
            continue
        recent = customer[-policy.max_messages :]
        if any(message.cleaned_body is None for message in recent):
            continue
        request = ClassificationRequest(
            subject=thread.subject,
            messages=tuple(_message_input(message) for message in recent),
            categories=offered,
            processing_config=effective.snapshot if effective else None,
        )
        try:
            result = classify(client, request)
        except LLMError:
            logger.warning("reprocess_failed", thread_id=thread.id)
            continue
        proposed = _proposed(result)
        proposal = _pending(session, thread.id)
        if proposal is None:
            proposal = ReprocessProposal(thread_id=thread.id, status="pending")
            session.add(proposal)
        proposal.effective_config_id = effective.id if effective else None
        proposal.classified_message_id = customer[-1].id
        proposal.proposed = proposed
        proposal.diff = _diff(thread.classification, proposed, codes)
        proposals.append(proposal)
    session.flush()
    logger.info("reprocess_proposed", count=len(proposals))
    return proposals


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
    categories = {CategoryCode(item.code): item.id for item in session.scalars(select(Category))}
    for change in proposal.diff:
        if change["locked"]:
            continue
        _assign(row, change["field"], change["after"], categories)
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


def _offered(effective: EffectiveConfig | None, categories: Any) -> tuple[Any, ...]:
    from app.llm import CategoryInput

    if effective is not None:
        return tuple(
            CategoryInput(**{key: value for key, value in row.items() if key != "id"})
            for row in effective.snapshot["pipeline"]["categories"]
        )
    return tuple(
        CategoryInput(code=CategoryCode(row.code), name=row.name, description=row.description_en)
        for row in categories
    )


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
        }
    return {
        "category": output.category.value,
        "confidence": output.confidence,
        "is_marketing": output.is_marketing,
        "summary_en": output.summary_en,
        "summary_zh": output.summary_zh,
        "customer": output.customer,
        "ask": output.ask,
        "signals": [item.value for item in output.signals],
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
        name = "category" if field == "confidence" else field
        changes.append({"field": field, "before": before, "after": after, "locked": name in locked})
    return changes


def _current(row: Classification | None, codes: dict[int, str]) -> dict[str, Any]:
    if row is None:
        return {field: None if field != "signals" else [] for field in COMPARED}
    return {
        "category": codes.get(row.category_id) if row.category_id else None,
        "confidence": row.confidence,
        "is_marketing": row.is_marketing,
        "summary_en": row.summary_en,
        "summary_zh": row.summary_zh,
        "customer": row.customer,
        "ask": row.ask,
        "signals": list(row.signals or []),
    }


def _assign(
    row: Classification, field: str, value: Any, categories: dict[CategoryCode, int]
) -> None:
    if field == "category":
        row.category_id = categories[CategoryCode(value)]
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
