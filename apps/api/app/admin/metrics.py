"""Weekly operational measures. The release gate stays on the evaluation runs."""

from datetime import UTC, date, datetime
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel

from app.admin.auth import AppSettings, CurrentUser, DbSession
from app.admin.review import queued_thread_ids
from app.learning.operations import operation_metrics, week_containing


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


router = APIRouter(prefix="/api/metrics")


@router.get("/operations", response_model=OperationMetrics)
def operations(
    user: CurrentUser,
    session: DbSession,
    settings: AppSettings,
    week: Annotated[date | None, Query()] = None,
) -> OperationMetrics:
    """`week` is the Monday the week starts on. Omitted, the week containing today is used."""
    start = week if week is not None else week_containing(datetime.now(UTC), settings.tz)
    result = operation_metrics(
        session, start, tz=settings.tz, review_ids=queued_thread_ids(session)
    )
    return OperationMetrics.model_validate(result)
