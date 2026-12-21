"""Current review work, shared by queue views, thread badges and operational metrics."""

from enum import StrEnum

from sqlalchemy import ColumnElement, Select, and_, false, func, or_, select
from sqlalchemy.orm import Session

from app.admin.common import kept_customer_mail
from app.learning.operations import thread_disagreements
from app.models import Classification, LicenseDecision, Message, Thread, in_unknown_group
from app.models.enums import ReviewReason


class QueueView(StrEnum):
    PENDING = "pending"
    LICENSE = "license"
    QUALITY = "quality"


class QueueReason(StrEnum):
    INVALID_OUTPUT = "invalid_output"
    LOW_CONFIDENCE = "low_confidence"
    UNCLASSIFIED = "unclassified"
    EXAMPLE_DISAGREEMENT = "example_disagreement"
    POSSIBLE_MARKETING = "possible_marketing"
    UNKNOWN_GROUP = "unknown_group"
    RESTRICTED = "restricted"
    LICENSE_REVIEW = "license_review"
    LOW_MATCH_SAMPLE = "low_match_sample"


def _flagged(reason: ReviewReason) -> ColumnElement[bool]:
    return func.coalesce(Classification.review_reasons.contains([reason.value]), false())


def _unlocked(field: str) -> ColumnElement[bool]:
    return ~func.coalesce(Classification.locked_fields.contains([field]), false())


def _conditions(
    unclassified_id: int, disagreements: dict[int, float]
) -> dict[QueueReason, ColumnElement[bool]]:
    in_unknown = select(Message.thread_id).where(
        *kept_customer_mail(None, None),
        in_unknown_group(),
        ~Message.locked_fields.contains(["group_ids"]),
    )
    # The platform evidence survives confirmation. Only a current, unlocked
    # category flag makes that evidence actionable. Never sample again on read.
    reasons = Classification.platform_result["reasons"]
    category_open = _unlocked("category")
    flagged = and_(category_open, _flagged(ReviewReason.LOW_CONFIDENCE))
    sample = and_(flagged, func.coalesce(reasons.contains(["low_match_sample"]), false()))
    # A separate platform reason (e.g. incomplete history) still requires review.
    low = and_(flagged, reasons.is_distinct_from(["low_match_sample"]))
    return {
        QueueReason.INVALID_OUTPUT: and_(category_open, _flagged(ReviewReason.INVALID_OUTPUT)),
        QueueReason.LOW_CONFIDENCE: low,
        QueueReason.UNCLASSIFIED: func.coalesce(
            and_(
                Classification.category_id == unclassified_id,
                category_open,
                # Keep legacy unclassified results, but not unsampled low matches.
                or_(reasons.astext.is_(None), low),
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
        QueueReason.LOW_MATCH_SAMPLE: sample,
    }


class ReviewSet:
    """One row per visible thread. Filters and pagination apply after these flags."""

    def __init__(self, session: Session, unclassified_id: int, *scope: ColumnElement[bool]):
        scope = (Thread.last_customer_message_at.is_not(None), *scope)
        self.disagreements = thread_disagreements(session, *scope)
        conditions = _conditions(unclassified_id, self.disagreements)
        flags = (
            select(Thread.id, *[condition.label(r) for r, condition in conditions.items()])
            .outerjoin(Classification, Classification.thread_id == Thread.id)
            .where(*scope)
            .subquery()
        )
        self.flags = flags
        self.reasons = {r: flags.c[r] for r in QueueReason}
        license_review = self.reasons[QueueReason.LICENSE_REVIEW]
        other_review = or_(
            *(
                c
                for r, c in self.reasons.items()
                if r not in (QueueReason.LICENSE_REVIEW, QueueReason.LOW_MATCH_SAMPLE)
            )
        )
        pending = or_(license_review, other_review)
        self.license_with_other_review = and_(license_review, other_review)
        self.views = {
            QueueView.PENDING: pending,
            QueueView.LICENSE: license_review,
            QueueView.QUALITY: and_(self.reasons[QueueReason.LOW_MATCH_SAMPLE], ~pending),
        }

    def ids(self, view: QueueView = QueueView.PENDING) -> Select[tuple[int]]:
        return select(self.flags.c.id).where(self.views[view])
