"""Classify new customer mail and retry incomplete work independently.

Results are cached per thread. `classification.classified_message_id` is the latest kept
customer message the result covers; only a newer one triggers another call. Internal
replies and excluded mail never do: their effect is the thread status, which threading
replays. The request holds the thread's most recent kept customer messages, cleaned, so
the summary covers the whole conversation. Fields locked by an annotation are kept.
"""

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

import structlog
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, aliased, selectinload

from app.core.config import Settings
from app.learning.catalog import offered_categories
from app.learning.restrictions import Restrictions
from app.learning.retrieval import retrieve_examples, used_record
from app.llm import (
    ClassificationRequest,
    ClassificationResult,
    Classifier,
    ClassifierError,
    LLMClient,
    LLMError,
    MessageInput,
    PromptExample,
    TokenLimitExceeded,
    TokenUsage,
    classify,
)
from app.models import Category, Classification, EffectiveConfig, LicenseDecision, Message, Thread
from app.models.category import UNCLASSIFIED_CODE
from app.models.enums import ResultSource, ReviewReason, SenderKind, Signal
from app.pipeline.coordination import category_code, category_confidence, platform_review_flags
from app.pipeline.predictions import PredictionLog

# Below this, the yes-or-no "does any business category fit?" answer means unclassified.
FIT_THRESHOLD = 0.70

logger = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class ClassificationPolicy:
    default_threshold: float = 0.70
    thresholds: Mapping[str, float] = field(default_factory=dict)
    max_messages: int = 10

    @classmethod
    def from_settings(cls, settings: Settings) -> "ClassificationPolicy":
        return cls(
            default_threshold=settings.low_confidence_threshold,
            thresholds=dict(settings.low_confidence_overrides),
            max_messages=settings.classification_max_messages,
        )

    def threshold(self, category: str) -> float:
        return self.thresholds.get(category, self.default_threshold)


@dataclass(slots=True)
class ClassificationReport:
    checked: int = 0
    classified: int = 0
    # Threads whose latest kept customer message is already classified.
    cached: int = 0
    # Threads with only internal or excluded mail; there is nothing to classify.
    no_customer_mail: int = 0
    # Threads with customer mail that has not been cleaned yet; left for a later run.
    uncleaned: int = 0
    needs_review: int = 0
    by_review_reason: Counter[str] = field(default_factory=Counter)
    # Model service errors; the thread is tried again on the next run.
    failed: int = 0
    license_classified: int = 0
    license_failed: int = 0
    # The daily token limit was reached; the remaining threads were not tried.
    budget_exhausted: bool = False
    usage: TokenUsage = field(default_factory=TokenUsage)
    # Threads classified in this run, for the steps that follow.
    thread_ids: list[int] = field(default_factory=list)

    def merge(self, other: "ClassificationReport") -> None:
        self.checked += other.checked
        self.classified += other.classified
        self.cached += other.cached
        self.no_customer_mail += other.no_customer_mail
        self.uncleaned += other.uncleaned
        self.needs_review += other.needs_review
        self.by_review_reason.update(other.by_review_reason)
        self.failed += other.failed
        self.license_classified += other.license_classified
        self.license_failed += other.license_failed
        self.budget_exhausted = self.budget_exhausted or other.budget_exhausted
        self.usage += other.usage
        self.thread_ids.extend(other.thread_ids)


def threads_to_classify(session: Session, *, retry_license: bool = False) -> list[int]:
    """Threads with customer mail newer than their classification, oldest activity first.

    This includes threads a previous run left behind after a service error or when the
    token budget ran out. `classify_threads` makes the exact check.
    """
    covered = aliased(Message)
    pending = or_(
        covered.id.is_(None),
        covered.internal_date < Thread.last_customer_message_at,
        # A second message can have the same timestamp as the first.
        select(Message.id)
        .where(
            Message.thread_id == Thread.id,
            Message.internal_date == covered.internal_date,
            Message.id > covered.id,
            Message.sender_kind == SenderKind.CUSTOMER,
            ~Message.exclusion.has(),
        )
        .exists(),
    )
    if retry_license:
        # Do not backfill tasks for historical rows when switching from a legacy snapshot.
        # Digest issuance waits for platform summaries only.
        pending = or_(pending, Thread.license_decision.has(LicenseDecision.status == "failed"))
    return list(
        session.scalars(
            select(Thread.id)
            .outerjoin(Classification, Classification.thread_id == Thread.id)
            .outerjoin(covered, covered.id == Classification.classified_message_id)
            .where(
                Thread.last_customer_message_at.is_not(None),
                pending,
            )
            .order_by(Thread.last_customer_message_at, Thread.id)
        )
    )


def classify_threads(
    session: Session,
    thread_ids: Iterable[int],
    *,
    client: LLMClient,
    policy: ClassificationPolicy,
    effective: EffectiveConfig | None = None,
    embedder: Any = None,
    classifier: Classifier | None = None,
) -> ClassificationReport:
    """Classify the given threads that have new customer mail. The caller owns the transaction."""
    report = ClassificationReport()
    ids = list(dict.fromkeys(thread_ids))
    if not ids:
        return report
    offered = offered_categories(session, effective)
    category_ids = {
        row.code: row.id for row in session.scalars(select(Category).order_by(Category.id))
    }
    restrictions = Restrictions.load(session)
    threads = session.scalars(
        select(Thread)
        .where(Thread.id.in_(ids))
        .options(
            selectinload(Thread.messages).selectinload(Message.exclusion),
            selectinload(Thread.messages).selectinload(Message.group_links),
            selectinload(Thread.classification),
            selectinload(Thread.license_decision),
        )
        .order_by(Thread.id)
        .with_for_update(of=Thread)
        .execution_options(populate_existing=True)
    ).all()

    for thread in threads:
        report.checked += 1
        if restrictions.blocks(thread):
            _mark_restricted(session, thread)
            report.needs_review += 1
            report.by_review_reason[ReviewReason.RESTRICTED.value] += 1
            continue
        customer = customer_messages(thread.messages)
        if not customer:
            report.no_customer_mail += 1
            continue
        if effective is not None and effective.snapshot.get("workflows"):
            from app.pipeline.live import run_workflows

            run_workflows(
                session,
                thread,
                customer,
                effective=effective,
                client=client,
                policy=policy,
                offered=offered,
                category_ids=category_ids,
                report=report,
                embedder=embedder,
            )
            continue
        if is_cached(thread.classification, thread.messages, customer):
            report.cached += 1
            continue
        recent = customer[-policy.max_messages :]
        if any(m.cleaned_body is None for m in recent):
            report.uncleaned += 1
            continue

        version_id = effective.example_set_version_id if effective is not None else None
        retrieved = (
            retrieve_examples(
                session,
                thread=thread,
                messages=recent,
                version_id=version_id,
                snapshot=effective.snapshot,
                embedder=embedder,
            )
            if effective is not None and version_id is not None
            else []
        )
        request = ClassificationRequest(
            subject=thread.subject,
            messages=tuple(_message_input(m) for m in recent),
            categories=offered,
            examples=tuple(_prompt_example(item) for item in retrieved),
            processing_config=effective.snapshot if effective else None,
        )
        history = PredictionLog(
            thread_id=thread.id,
            message_id=customer[-1].id,
            effective_config_id=effective.id if effective else None,
            source="live",
        )
        try:
            decided = None
            scores: list[dict[str, Any]] | None = None
            review_low = False
            category_locked = thread.classification is not None and "category" in (
                thread.classification.locked_fields or ()
            )
            if classifier is not None and not category_locked:
                try:
                    distribution = classifier.distribute(request)
                except ClassifierError:
                    report.failed += 1
                    logger.warning("classification_failed", thread_id=thread.id, stage="classifier")
                    continue
                decided, scores, review_low = category_decision(distribution, policy)
                history.single(
                    classifier.provider,
                    distribution.model,
                    decided,
                    review_low=review_low,
                    scores=distribution.probabilities,
                )
            elif category_locked and thread.classification is not None:
                locked_code = next(
                    (
                        code
                        for code, category_id in category_ids.items()
                        if category_id == thread.classification.category_id
                    ),
                    None,
                )
                if locked_code is not None:
                    decided = (
                        locked_code,
                        float(thread.classification.confidence or 0.0),
                        bool(thread.classification.is_marketing),
                    )
            if (
                effective is not None
                and client.provider != effective.snapshot["model"]["llm_provider"]
            ):
                raise LLMError("client provider does not match active configuration")
            result = classify(client, request, decided=decided)
            if decided is None and not category_locked:
                history.summary(client.provider, result, policy)
        except TokenLimitExceeded:
            report.budget_exhausted = True
            break
        except LLMError:
            report.failed += 1
            logger.warning("classification_failed", thread_id=thread.id)
            continue
        finally:
            session.add_all(history.rows)

        report.usage += result.usage
        row = thread.classification
        if row is None:
            row = Classification(thread_id=thread.id)
            session.add(row)
            thread.classification = row
        reasons = _store(
            row, result, customer[-1], category_ids, policy, scores=scores, review_low=review_low
        )
        row.examples_used = (
            [used_record(item, version_id) for item in retrieved] if version_id is not None else []
        )
        row.effective_config_id = effective.id if effective else None
        row.effective_config_hash = effective.content_hash if effective else None
        report.classified += 1
        report.thread_ids.append(thread.id)
        if reasons:
            report.needs_review += 1
            report.by_review_reason.update(reasons)
        logger.info(
            "thread_classified",
            thread_id=thread.id,
            category=result.output.category if result.output else None,
            confidence=result.output.confidence if result.output else None,
            attempts=result.attempts,
            messages=len(recent),
            review_reasons=reasons,
        )
    session.flush()
    return report


def customer_messages(messages: Iterable[Message]) -> list[Message]:
    """Kept customer mail in time order."""
    kept = [m for m in messages if m.sender_kind == SenderKind.CUSTOMER and m.exclusion is None]
    return sorted(kept, key=_order)


def is_cached(
    row: Classification | None, messages: Iterable[Message], customer: list[Message]
) -> bool:
    """True when the classification already covers the latest kept customer message.

    A covered message that was excluded later still counts, so excluding mail never
    triggers a call by itself.
    """
    if row is None or row.classified_message_id is None:
        return False
    covered = next((m for m in messages if m.id == row.classified_message_id), None)
    return covered is not None and _order(customer[-1]) <= _order(covered)


def _mark_restricted(session: Session, thread: Thread) -> None:
    row = thread.classification
    if row is None:
        row = Classification(thread_id=thread.id)
        session.add(row)
        thread.classification = row
    reasons = list(row.review_reasons or [])
    if ReviewReason.RESTRICTED.value not in reasons:
        reasons.append(ReviewReason.RESTRICTED.value)
    row.review_reasons = reasons
    row.needs_review = True
    session.flush()


def _order(message: Message) -> tuple[Any, int]:
    return (message.internal_date, message.id)


def _prompt_example(item: Any) -> PromptExample:
    return PromptExample(
        example_id=item.example_id,
        category=item.category,
        subject=item.subject,
        text=item.text,
        note=item.note,
    )


def _message_input(message: Message) -> MessageInput:
    return MessageInput(
        sender_name=message.from_name,
        sender_address=message.from_address or "unknown@unknown",
        sent_at=message.internal_date,
        text=message.cleaned_body or "",
        signature=message.signature,
        attachments=tuple(message.attachment_names),
    )


def category_decision(
    distribution: Any, policy: ClassificationPolicy
) -> tuple[tuple[str, float, bool], list[dict[str, Any]], bool]:
    """The stored category, every probability, and whether the row needs a low-confidence review.

    The stored confidence is the highest category probability. Jev's own confidence number
    is not used. A thread that fits none of the business categories is unclassified.
    """
    ordered = sorted(distribution.probabilities.items(), key=lambda item: (-item[1], item[0]))
    if not ordered:
        raise ClassifierError("invalid_response")
    top_code, top_probability = ordered[0]
    top_probability = float(top_probability)
    category = UNCLASSIFIED_CODE if distribution.fits < FIT_THRESHOLD else str(top_code)
    review_low = distribution.fits < FIT_THRESHOLD or top_probability < policy.threshold(category)
    scores = [
        {"code": str(code), "probability": float(probability)} for code, probability in ordered
    ]
    return (category, top_probability, bool(distribution.is_marketing)), scores, review_low


def _store(
    row: Classification,
    result: ClassificationResult | None,
    latest: Message,
    category_ids: Mapping[str, int],
    policy: ClassificationPolicy,
    *,
    scores: list[dict[str, Any]] | None = None,
    review_low: bool = False,
    platform: dict[str, Any] | None = None,
) -> list[str]:
    """Keep locked fields. A missing result means the summary still needs a retry."""
    locked = frozenset(row.locked_fields or ())
    output = result.output if result else None
    values: dict[str, Any]
    if output is None:
        values = {
            "category_id": category_ids[UNCLASSIFIED_CODE],
            "confidence": None,
            "is_marketing": None,
            "summary_en": None,
            "summary_zh": None,
            "customer": None,
            "ask": None,
            "signals": [],
            "category_scores": [],
        }
    else:
        values = {
            "category_id": category_ids[output.category],
            "confidence": output.confidence,
            "category_scores": scores or [],
            "is_marketing": output.is_marketing,
            "summary_en": output.summary_en,
            "summary_zh": output.summary_zh,
            "customer": output.customer,
            "ask": output.ask,
            "signals": [s.value for s in output.signals],
        }
    if "category" not in locked:
        row.platform_result = platform
        if platform is not None:
            # A malformed summary cannot erase a valid independent classification.
            values.update(
                category_id=category_ids[category_code(platform)],
                confidence=category_confidence(platform),
                category_scores=scores,
            )
    for name, value in values.items():
        if name == "signals" and "needs_reply" in locked:
            value = [s for s in (value or []) if s != Signal.AWAITING_REPLY]
            if Signal.AWAITING_REPLY in row.signals:
                value.append(Signal.AWAITING_REPLY.value)
        if _field_name(name) not in locked:
            setattr(row, name, value)

    reasons = [r.value for r in result.review_reasons] if result else []
    if platform is not None and "category" not in locked:
        reasons = platform_review_flags(platform, category_code(platform), reasons)
    if output is not None:
        if (
            platform is None
            and "category" not in locked
            and (review_low or output.confidence < policy.threshold(output.category))
        ):
            reasons.append(ReviewReason.LOW_CONFIDENCE.value)
        if "is_marketing" not in locked and output.is_marketing:
            reasons.append(ReviewReason.POSSIBLE_MARKETING.value)
    row.classified_message_id = latest.id if result else None
    row.needs_review = bool(reasons)
    row.review_reasons = reasons
    if not locked:
        row.source = ResultSource.LIVE
    else:
        row.source = ResultSource.ANNOTATION_OVERRIDE
    return reasons


def _field_name(column: str) -> str:
    """The annotation field a column belongs to; the category and its confidence go together."""
    return "category" if column in ("category_id", "confidence", "category_scores") else column
