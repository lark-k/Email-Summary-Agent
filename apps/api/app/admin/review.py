"""Review queue views, ordered by risk within the selected scope."""

from typing import Annotated, Any

from fastapi import APIRouter, Query
from sqlalchemy import ColumnElement, Float, and_, case, cast, func, literal, or_, select
from sqlalchemy.orm import Session, selectinload

from app.access import Access, load_access, visible_thread_ids
from app.admin.auth import AdminUser, DbSession
from app.admin.common import (
    Page,
    PageQuery,
    Paging,
    get_group,
    threads_in_group,
)
from app.admin.review_rules import QueueReason, QueueView, ReviewSet
from app.admin.threads import (
    LATEST_FIRST,
    ThreadSummary,
    _customer_names,
    _message_options,
    _score_codes,
    _summary_fields,
    _unclassified,
)
from app.core.errors import AppError, ErrorCode
from app.models import Classification, Message, Thread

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
    # Highest available reason score (0 to 1), or null when none can be scored.
    risk: float | None


class ReviewPage(Page[ReviewItem]):
    # View totals ignore reason and paging. Reason totals belong to the selected view.
    view_counts: dict[QueueView, int]
    # As with view_counts, count each thread once in the visible group, before filtering.
    license_with_other_review: int
    counts: dict[QueueReason, int]


def _risk(queue: ReviewSet, unclassified_id: int) -> ColumnElement[float | None]:
    # Preserve the existing category risk for a pure sample. When mandatory work
    # also exists, the audit is informational and cannot outrank that work.
    conditions = queue.reasons.copy()
    quality = queue.views[QueueView.QUALITY]
    conditions[QueueReason.LOW_CONFIDENCE] = or_(conditions[QueueReason.LOW_CONFIDENCE], quality)
    conditions[QueueReason.UNCLASSIFIED] = or_(
        conditions[QueueReason.UNCLASSIFIED],
        and_(quality, Classification.category_id == unclassified_id),
    )
    disagreements = queue.disagreements
    # PostgreSQL GREATEST ignores NULL inputs and returns NULL if all are absent.
    # A non-matching reason must not contribute a real zero to the maximum.
    scores: list[ColumnElement[Any]] = [
        case((conditions[QueueReason.LOW_CONFIDENCE], 1.0 - Classification.confidence))
    ]
    scores += [case((conditions[r], score)) for r, score in _RISK.items()]
    if disagreements:
        scores.append(case(disagreements, value=Thread.id))
    return cast(func.greatest(*scores), Float)


def review_queue(
    session: Session,
    *,
    paging: Paging,
    view: QueueView = QueueView.PENDING,
    group_id: int | None = None,
    reasons: list[QueueReason] | None = None,
    access: Access,
) -> ReviewPage:
    unclassified = _unclassified(session)
    scope: list[ColumnElement[bool]] = []
    if group_id is not None:
        if not access.unrestricted and group_id not in access.group_ids:
            raise AppError(ErrorCode.NOT_FOUND, 404)
        scope.append(Thread.id.in_(threads_in_group(get_group(session, group_id).id)))
    visible = visible_thread_ids(access)
    if visible is not None:
        scope.append(Thread.id.in_(visible))

    queue = ReviewSet(session, unclassified.id, *scope)
    conditions = queue.reasons
    selected = queue.views[view]
    filtered = and_(selected, or_(*(conditions[r] for r in reasons))) if reasons else selected
    totals = session.execute(
        select(
            *[func.count().filter(c).label(v) for v, c in queue.views.items()],
            func.count().filter(queue.license_with_other_review).label("license_with_other_review"),
            *[func.count().filter(selected, c).label(r) for r, c in conditions.items()],
            func.count().filter(filtered).label("total"),
        )
    ).one()

    risk = _risk(queue, unclassified.id)
    count = sum((case((condition, 1), else_=0) for condition in conditions.values()), literal(0))
    query = (
        select(Thread, risk.label("risk"), *conditions.values())
        .join_from(Thread, queue.flags, queue.flags.c.id == Thread.id)
        .outerjoin(Classification, Classification.thread_id == Thread.id)
        .where(filtered)
        .order_by(
            risk.desc().nulls_last(),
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
            **_summary_fields(
                row.Thread,
                unclassified,
                names,
                access,
                score_codes,
                needs_review=view != QueueView.QUALITY,
            ),
            reasons=_ordered(
                [r for r in QueueReason if row._mapping[r]],
                row.Thread,
                queue.disagreements.get(row.Thread.id, 0.0),
            ),
            risk=round(min(1.0, row.risk), 2) if row.risk is not None else None,
        )
        for row in rows
    ]
    page = paging.wrap(items, totals.total)
    return ReviewPage(
        **page.model_dump(exclude={"items"}),
        items=page.items,
        view_counts={v: totals._mapping[v] for v in QueueView},
        license_with_other_review=totals.license_with_other_review,
        counts={reason: totals._mapping[reason] for reason in QueueReason},
    )


def queued_thread_ids(session: Session, view: QueueView = QueueView.PENDING) -> set[int]:
    """Thread IDs in a view before paging or filtering."""
    return set(session.scalars(ReviewSet(session, _unclassified(session).id).ids(view)))


def _ordered(reasons: list[QueueReason], thread: Thread, disagreement: float) -> list[QueueReason]:
    """The riskiest reason of this thread first."""
    confidence = thread.classification.confidence if thread.classification else None

    def score(reason: QueueReason) -> float:
        if reason == QueueReason.LOW_MATCH_SAMPLE:
            return -2.0  # Even an unscored mandatory action comes before a sample.
        if reason == QueueReason.LOW_CONFIDENCE:
            return 1.0 - confidence if confidence is not None else -1.0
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
    view: QueueView = QueueView.PENDING,
    group_id: Annotated[int | None, Query(ge=1)] = None,
    reason: Annotated[list[QueueReason] | None, Query()] = None,
) -> ReviewPage:
    """Repeat `reason` to match any of them; `counts` ignores it so filters can show totals."""
    return review_queue(
        session,
        paging=paging,
        view=view,
        group_id=group_id,
        reasons=reason,
        access=load_access(session, user),
    )
