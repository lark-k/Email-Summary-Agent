"""The review queue: threads whose results are most likely wrong, for a human check.

A thread is queued for low confidence, an invalid model output, the `unclassified` category,
mail the model calls marketing although the rules kept it, kept customer mail that reached
no registered group, or a category that disagrees with a similar example the prompt did not
use. An annotation of the field in question settles it, so the thread leaves the queue.
Riskier threads come first.
"""

from enum import StrEnum
from typing import Annotated, Any

from fastapi import APIRouter, Query
from sqlalchemy import ColumnElement, Float, and_, case, cast, false, func, literal, or_, select
from sqlalchemy.orm import Session, selectinload

from app.access import Access, load_access
from app.admin.auth import AdminUser, DbSession
from app.admin.common import (
    Page,
    PageQuery,
    Paging,
    count_rows,
    get_group,
    kept_customer_mail,
    threads_in_group,
)
from app.admin.threads import (
    LATEST_FIRST,
    ThreadSummary,
    _customer_names,
    _message_options,
    _score_codes,
    _summary_fields,
    _unclassified,
)
from app.models import Classification, LicenseDecision, Message, Thread, in_unknown_group
from app.models.enums import ReviewReason


class QueueReason(StrEnum):
    INVALID_OUTPUT = "invalid_output"
    LOW_CONFIDENCE = "low_confidence"
    UNCLASSIFIED = "unclassified"
    EXAMPLE_DISAGREEMENT = "example_disagreement"
    POSSIBLE_MARKETING = "possible_marketing"
    UNKNOWN_GROUP = "unknown_group"
    RESTRICTED = "restricted"
    LICENSE_REVIEW = "license_review"


# How likely each reason means a wrong result; low confidence scores `1 - confidence`.
_RISK = {
    QueueReason.INVALID_OUTPUT: 1.0,
    QueueReason.UNCLASSIFIED: 0.9,
    QueueReason.POSSIBLE_MARKETING: 0.5,
    QueueReason.UNKNOWN_GROUP: 0.4,
    QueueReason.RESTRICTED: 0.85,
    QueueReason.LICENSE_REVIEW: 0.95,
}


class ReviewItem(ThreadSummary):
    # Most likely wrong first.
    reasons: list[QueueReason]
    # 0 to 1; how likely the result is wrong.
    risk: float


class ReviewPage(Page[ReviewItem]):
    # Threads per reason in the whole queue, before the reason filter.
    counts: dict[QueueReason, int]


def _flagged(reason: ReviewReason) -> ColumnElement[bool]:
    return func.coalesce(Classification.review_reasons.contains([reason.value]), false())


def _unlocked(field: str) -> ColumnElement[bool]:
    return ~func.coalesce(Classification.locked_fields.contains([field]), false())


def _conditions(
    unclassified_id: int, disagreements: dict[int, float]
) -> dict[QueueReason, ColumnElement[bool]]:
    in_unknown = (
        select(Message.thread_id)
        .where(
            *kept_customer_mail(None, None),
            in_unknown_group(),
            ~Message.locked_fields.contains(["group_ids"]),
        )
        .scalar_subquery()
    )
    return {
        QueueReason.INVALID_OUTPUT: _flagged(ReviewReason.INVALID_OUTPUT),
        QueueReason.LOW_CONFIDENCE: _flagged(ReviewReason.LOW_CONFIDENCE),
        QueueReason.UNCLASSIFIED: func.coalesce(
            and_(
                Classification.category_id == unclassified_id,
                _unlocked("category"),
                # Frozen low-match cases outside the audit sample stay out of review.
                or_(
                    Classification.platform_result["reasons"].astext.is_(None),
                    _flagged(ReviewReason.LOW_CONFIDENCE),
                ),
            ),
            false(),
        ),
        QueueReason.LICENSE_REVIEW: Thread.license_decision.has(LicenseDecision.status == "review"),
        QueueReason.POSSIBLE_MARKETING: and_(
            _flagged(ReviewReason.POSSIBLE_MARKETING), _unlocked("is_marketing")
        ),
        QueueReason.UNKNOWN_GROUP: Thread.id.in_(in_unknown),
        QueueReason.RESTRICTED: _flagged(ReviewReason.RESTRICTED),
        QueueReason.EXAMPLE_DISAGREEMENT: (
            Thread.id.in_(disagreements) if disagreements else false()
        ),
    }


def _risk(
    conditions: dict[QueueReason, ColumnElement[bool]], disagreements: dict[int, float]
) -> ColumnElement[float]:
    low = 1.0 - func.coalesce(Classification.confidence, 0.0)
    scores: list[ColumnElement[Any]] = [
        case((conditions[QueueReason.LOW_CONFIDENCE], low), else_=0.0)
    ]
    scores += [case((conditions[r], score), else_=0.0) for r, score in _RISK.items()]
    if disagreements:
        scores.append(
            case(
                *[(Thread.id == thread_id, score) for thread_id, score in disagreements.items()],
                else_=0.0,
            )
        )
    return cast(func.greatest(*scores), Float)


def review_queue(
    session: Session,
    *,
    paging: Paging,
    group_id: int | None = None,
    reasons: list[QueueReason] | None = None,
    access: Access,
) -> ReviewPage:
    unclassified = _unclassified(session)
    disagreements = _disagreements(session)
    conditions = _conditions(unclassified.id, disagreements)
    scope: list[ColumnElement[bool]] = [
        Thread.last_customer_message_at.is_not(None),
        or_(*conditions.values()),
    ]
    if group_id is not None:
        scope.append(Thread.id.in_(threads_in_group(get_group(session, group_id).id)))
    if not access.unrestricted:
        from app.access import visible_thread_ids

        scope.append(Thread.id.in_(visible_thread_ids(access)))
    joined = select(Thread.id).outerjoin(Classification, Classification.thread_id == Thread.id)

    totals = session.execute(
        select(*[func.count().filter(c).label(reason) for reason, c in conditions.items()])
        .select_from(Thread)
        .outerjoin(Classification, Classification.thread_id == Thread.id)
        .where(*scope)
    ).one()

    if reasons:
        scope.append(or_(*[conditions[r] for r in reasons]))
    base = joined.where(*scope)
    risk = _risk(conditions, disagreements)
    count = sum((case((condition, 1), else_=0) for condition in conditions.values()), literal(0))
    query = (
        select(Thread, risk.label("risk"), *[c.label(r) for r, c in conditions.items()])
        .outerjoin(Classification, Classification.thread_id == Thread.id)
        .where(Thread.id.in_(base))
        .order_by(
            risk.desc(),
            count.desc(),
            Classification.confidence.asc().nulls_first(),
            *LATEST_FIRST,
        )
        .options(
            selectinload(Thread.classification).selectinload(Classification.category),
            selectinload(Thread.license_decision),
            _message_options(
                Message.id,
                Message.thread_id,
                Message.sender_kind,
                Message.internal_date,
                Message.from_name,
                Message.from_address,
            ),
        )
    )
    rows = session.execute(paging.apply(query)).all()
    names = _customer_names(session, [row.Thread for row in rows])
    score_codes = _score_codes(session, access)
    items = [
        ReviewItem(
            **_summary_fields(row.Thread, unclassified, names, access, score_codes),
            reasons=_ordered(
                [r for r in QueueReason if row._mapping[r]],
                row.Thread,
                disagreements.get(row.Thread.id, 0.0),
            ),
            risk=round(min(1.0, row.risk), 2),
        )
        for row in rows
    ]
    page = paging.wrap(items, count_rows(session, base))
    return ReviewPage(
        **page.model_dump(exclude={"items"}),
        items=page.items,
        counts={reason: totals._mapping[reason] for reason in QueueReason},
    )


def queued_thread_ids(session: Session) -> set[int]:
    """Every thread currently in the queue, before paging and filters."""
    unclassified = _unclassified(session)
    disagreements = _disagreements(session)
    conditions = _conditions(unclassified.id, disagreements)
    return set(
        session.scalars(
            select(Thread.id)
            .outerjoin(Classification, Classification.thread_id == Thread.id)
            .where(Thread.last_customer_message_at.is_not(None), or_(*conditions.values()))
        )
    )


def _disagreements(session: Session) -> dict[int, float]:
    from app.learning.operations import thread_disagreements

    return thread_disagreements(session)


def _ordered(reasons: list[QueueReason], thread: Thread, disagreement: float) -> list[QueueReason]:
    """The riskiest reason of this thread first."""
    confidence = thread.classification.confidence if thread.classification else None
    low = 1.0 - (confidence or 0.0)

    def score(reason: QueueReason) -> float:
        if reason == QueueReason.LOW_CONFIDENCE:
            return low
        if reason == QueueReason.EXAMPLE_DISAGREEMENT:
            return disagreement
        return _RISK[reason]

    return sorted(reasons, key=score, reverse=True)


router = APIRouter(prefix="/api")


@router.get("/review", response_model=ReviewPage)
def review(
    user: AdminUser,
    session: DbSession,
    paging: PageQuery,
    group_id: Annotated[int | None, Query(ge=1)] = None,
    reason: Annotated[list[QueueReason] | None, Query()] = None,
) -> ReviewPage:
    """Repeat `reason` to match any of them; `counts` ignores it so filters can show totals."""
    return review_queue(
        session,
        paging=paging,
        group_id=group_id,
        reasons=reason,
        access=load_access(session, user),
    )
