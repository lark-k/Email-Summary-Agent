"""Weekly operational measures. The release gate stays on the evaluation runs."""

from datetime import UTC, date, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import select

from app.admin.auth import AdminUser, AppSettings, DbSession
from app.admin.review_rules import QueueReason, QueueView, ReviewSet
from app.admin.threads import _unclassified
from app.digest.periods import weekly_window
from app.learning.operations import operation_metrics, week_containing
from app.models import ConfigState, EvalRun


class OperationMetrics(BaseModel):
    week_start: date
    # Exclusive end, the next Monday.
    week_end: date
    visible: int
    corrected: int
    in_review: int
    low_confidence: int
    correction_rate: float | None
    review_rate: float | None
    low_confidence_share: float | None


class EvaluationPoint(BaseModel):
    id: int
    created_at: datetime
    effective_config_id: int | None
    macro_f1: float | None
    ad_false_kill_rate: float | None
    case_count: int
    # Whether the run evaluated the configuration that is active now.
    active: bool


class MetricsTrend(BaseModel):
    weeks: list[OperationMetrics]
    evaluations: list[EvaluationPoint]


MAX_TREND_WEEKS = 26

router = APIRouter(prefix="/api/metrics")


def _review_ids(session: DbSession) -> tuple[set[int], set[int]]:
    """Use the same effective reasons as the queue, once for the whole trend."""
    queue = ReviewSet(session, _unclassified(session).id)
    rows = session.execute(
        select(queue.flags.c.id, queue.reasons[QueueReason.LOW_CONFIDENCE]).where(
            queue.views[QueueView.PENDING]
        )
    ).all()
    return {tid for tid, _ in rows}, {tid for tid, low in rows if low}


@router.get("/operations", response_model=OperationMetrics)
def operations(
    user: AdminUser,
    session: DbSession,
    settings: AppSettings,
    week: Annotated[date | None, Query()] = None,
) -> OperationMetrics:
    """`week` is the Monday the week starts on. Omitted, the week containing today is used."""
    start = week if week is not None else week_containing(datetime.now(UTC), settings.tz)
    review_ids, low_ids = _review_ids(session)
    result = operation_metrics(
        session, start, tz=settings.tz, review_ids=review_ids, low_confidence_ids=low_ids
    )
    return OperationMetrics.model_validate(result)


@router.get("/trend", response_model=MetricsTrend)
def trend(
    user: AdminUser,
    session: DbSession,
    settings: AppSettings,
    weeks: Annotated[int, Query(ge=1, le=MAX_TREND_WEEKS)] = 8,
) -> MetricsTrend:
    """The last `weeks` weeks up to the current one, oldest first, and the evaluations run in
    that time. The review queue is the current one, as on the weekly page."""
    current = week_containing(datetime.now(UTC), settings.tz)
    starts = [current - timedelta(weeks=n) for n in reversed(range(weeks))]
    review_ids, low_ids = _review_ids(session)
    points = [
        OperationMetrics.model_validate(
            operation_metrics(
                session, start, tz=settings.tz, review_ids=review_ids, low_confidence_ids=low_ids
            )
        )
        for start in starts
    ]
    since = weekly_window(starts[0], settings.tz)[0]
    state = session.get(ConfigState, 1)
    active_id = state.active_id if state else None
    runs = session.scalars(
        select(EvalRun).where(EvalRun.created_at >= since).order_by(EvalRun.created_at, EvalRun.id)
    )
    return MetricsTrend(
        weeks=points,
        evaluations=[
            EvaluationPoint(
                id=run.id,
                created_at=run.created_at,
                effective_config_id=run.effective_config_id,
                macro_f1=run.macro_f1,
                ad_false_kill_rate=run.ad_false_kill_rate,
                case_count=run.case_count,
                active=run.effective_config_id is not None and run.effective_config_id == active_id,
            )
            for run in runs
        ],
    )
