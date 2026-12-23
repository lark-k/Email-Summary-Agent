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

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, aliased, selectinload

from app.core.config import Settings
from app.learning.catalog import offered_categories
from app.learning.restrictions import Restrictions
from app.llm import ClassificationResult, LLMClient, MessageInput, TokenUsage
from app.models import Category, Classification, EffectiveConfig, LicenseDecision, Message, Thread
from app.models.category import UNCLASSIFIED_CODE
from app.models.enums import ResultSource, ReviewReason, SenderKind, Signal
from app.pipeline.coordination import category_code, category_confidence, platform_review_flags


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
    # The token budget ran out. Independent classifiers may still finish.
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
    effective: EffectiveConfig,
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


def _message_input(message: Message) -> MessageInput:
    return MessageInput(
        sender_name=message.from_name,
        sender_address=message.from_address or "unknown@unknown",
        sent_at=message.internal_date,
        text=message.cleaned_body or "",
        signature=message.signature,
        attachments=tuple(message.attachment_names),
    )


def _store(
    row: Classification,
    result: ClassificationResult | None,
    latest: Message,
    category_ids: Mapping[str, int],
    *,
    scores: list[dict[str, Any]] | None = None,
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
    if output is not None and "is_marketing" not in locked and output.is_marketing:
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
