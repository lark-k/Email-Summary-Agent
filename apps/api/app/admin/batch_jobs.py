"""Evaluation and reprocess jobs started from the console, run after the response.

A job is planned and committed in the request, so the console sees it at once, then runs
in a thread of the API process with its own session. Each wave commits its progress, so
the job can be followed and cancelled from other requests. A job still running when the
process stops is marked failed at the next start.
"""

import threading
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Any, Literal, Protocol

import structlog
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.admin.auth import AdminUser, DbSession
from app.admin.common import Page, PageQuery, checked_summary_provider, count_rows
from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.learning.batch import cancel_job, finish_job
from app.llm import DbTokenBudget, TokenBudget
from app.models import BatchJob, EffectiveConfig

logger = structlog.get_logger(__name__)

Kind = Literal["reprocess", "eval"]


class BatchJobInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: Kind
    status: str
    estimated_count: int
    estimated_tokens: int
    processed_count: int
    reason: str | None
    cancel_requested: bool
    started_at: datetime
    finished_at: datetime | None
    effective_config_id: int | None
    eval_run_id: int | None
    created_by_id: int | None
    params: dict[str, Any]


class JobRunner(Protocol):
    def submit(self, name: str, work: Callable[[Session], None]) -> None: ...


class ThreadRunner:
    """Runs each job in a daemon thread with a session of its own."""

    def __init__(self, factory: sessionmaker[Session]) -> None:
        self.factory = factory

    def submit(self, name: str, work: Callable[[Session], None]) -> None:
        threading.Thread(target=self._run, args=(name, work), name=name, daemon=True).start()

    def _run(self, name: str, work: Callable[[Session], None]) -> None:
        try:
            with self.factory() as session:
                work(session)
        except Exception:
            logger.exception("batch_job_crashed", job=name)


def job_runner(request: Request) -> JobRunner:
    return request.app.state.job_runner


def session_factory(request: Request) -> sessionmaker[Session]:
    return request.app.state.session_factory


Runner = Annotated[JobRunner, Depends(job_runner)]
SessionFactory = Annotated[sessionmaker[Session], Depends(session_factory)]


def token_budget(
    settings: Settings, factory: sessionmaker[Session], effective: EffectiveConfig
) -> TokenBudget | None:
    """Match the summary provider create_llm_client will use for this exact snapshot."""
    provider = checked_summary_provider(settings, effective)
    if provider == "fake":
        return None
    return DbTokenBudget(factory, settings.llm_daily_token_limit, settings.tz)


def guarded(job_id: int, body: Callable[[Session, BatchJob], None]) -> Callable[[Session], None]:
    """Run `body` on the job and commit; a crash marks the job failed instead of running."""

    def work(session: Session) -> None:
        try:
            body(session, session.get_one(BatchJob, job_id))
            session.commit()
        except Exception:
            session.rollback()
            job = session.get(BatchJob, job_id, populate_existing=True)
            if job is not None and job.status == "running":
                finish_job(session, job, "failed")
                session.commit()
            raise

    return work


router = APIRouter(prefix="/api/batch-jobs")


@router.get("", response_model=Page[BatchJobInfo])
def batch_jobs(
    user: AdminUser, session: DbSession, paging: PageQuery, kind: Kind | None = None
) -> Page[BatchJobInfo]:
    query = select(BatchJob)
    if kind is not None:
        query = query.where(BatchJob.kind == kind)
    rows = session.scalars(paging.apply(query.order_by(BatchJob.id.desc())))
    return paging.wrap(
        [BatchJobInfo.model_validate(row) for row in rows], count_rows(session, query)
    )


@router.get("/{job_id}", response_model=BatchJobInfo)
def batch_job(job_id: int, user: AdminUser, session: DbSession) -> BatchJobInfo:
    job = session.get(BatchJob, job_id)
    if job is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    return BatchJobInfo.model_validate(job)


@router.post("/{job_id}/cancel", response_model=BatchJobInfo)
def cancel(job_id: int, user: AdminUser, session: DbSession) -> BatchJobInfo:
    """The calls already sent finish; the job stops before its next wave."""
    job = cancel_job(session, job_id)
    result = BatchJobInfo.model_validate(job)
    session.commit()
    logger.info("batch_job_cancel_requested", job_id=job_id, user_id=user.id)
    return result
