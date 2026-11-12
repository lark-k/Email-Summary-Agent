"""Job log: every worker run with its timing, counts and error code, newest first."""

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from app.admin.auth import CurrentUser, DbSession
from app.admin.common import Page, PageQuery, count_rows
from app.models import JobRun
from app.models.enums import JobStatus


class JobRunInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    job_name: str
    status: JobStatus
    attempt: int
    started_at: datetime
    finished_at: datetime | None
    processed_count: int
    # Per-step counts, `duration_ms`, and `retryable` on failure.
    details: dict[str, Any]
    error_code: str | None
    error_detail: str | None


router = APIRouter(prefix="/api")


@router.get("/jobs", response_model=Page[JobRunInfo])
def jobs(
    user: CurrentUser,
    session: DbSession,
    paging: PageQuery,
    job_name: Annotated[list[str] | None, Query(max_length=64)] = None,
    status: Annotated[list[JobStatus] | None, Query()] = None,
) -> Page[JobRunInfo]:
    """Repeat `job_name` or `status` to match any of the values."""
    query = select(JobRun)
    if job_name:
        query = query.where(JobRun.job_name.in_(job_name))
    if status:
        query = query.where(JobRun.status.in_(status))
    rows = session.scalars(
        paging.apply(query.order_by(JobRun.started_at.desc(), JobRun.id.desc()))
    ).all()
    return paging.wrap([JobRunInfo.model_validate(r) for r in rows], count_rows(session, query))
