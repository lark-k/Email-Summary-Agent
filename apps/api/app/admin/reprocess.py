"""Forced reprocessing of a date range with the active configuration, and its change list.

Proposals never replace a result on their own: an administrator applies or discards each
one, and fields locked by an annotation keep their value when a proposal is applied.
"""

from datetime import date, datetime
from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.admin.auth import AdminUser, AppSettings, DbSession
from app.admin.batch_jobs import BatchJobInfo, Runner, SessionFactory, guarded, token_budget
from app.admin.common import Page, PageQuery, count_rows, days_window, invalid
from app.learning.batch import BatchLimits, judge_plan
from app.learning.configs import begin_settings_change
from app.learning.reprocess import (
    apply_proposal,
    discard_proposal,
    estimate_reprocess,
    finish_reprocess,
    start_reprocess,
)
from app.llm import create_classifier, create_llm_client
from app.models import BatchJob, EffectiveConfig, ReprocessProposal, Thread
from app.pipeline.classify import ClassificationPolicy

ProposalStatus = Literal["pending", "applied", "discarded"]


class RangeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date_from: date
    date_to: date


class ReprocessEstimate(BaseModel):
    conversations: int
    tokens: int
    allowed: bool
    reason: str | None
    batch_size: int


class FieldChange(BaseModel):
    field: str
    before: Any
    after: Any
    # An annotated field keeps its value when the proposal is applied.
    locked: bool


class ProposalInfo(BaseModel):
    id: int
    thread_id: int
    thread_subject: str | None
    status: ProposalStatus
    effective_config_id: int | None
    diff: list[FieldChange]
    created_at: datetime


router = APIRouter(prefix="/api/reprocess")


def _active(session: Session, settings: Any) -> tuple[EffectiveConfig, ClassificationPolicy]:
    active = begin_settings_change(session, settings)
    return active, ClassificationPolicy(**active.snapshot["classification"])


def _range(body: RangeRequest | tuple[date, date], settings: Any) -> tuple[datetime, datetime]:
    first, last = (body.date_from, body.date_to) if isinstance(body, RangeRequest) else body
    if first > last:
        raise invalid("body.date_to", "before_date_from")
    return days_window(first, last, settings.tz)


def _info(session: Session, rows: list[ReprocessProposal]) -> list[ProposalInfo]:
    ids = {row.thread_id for row in rows}
    subjects = {
        thread_id: subject
        for thread_id, subject in session.execute(
            select(Thread.id, Thread.subject).where(Thread.id.in_(ids))
        )
    }
    return [
        ProposalInfo(
            id=row.id,
            thread_id=row.thread_id,
            thread_subject=subjects.get(row.thread_id),
            status=row.status,
            effective_config_id=row.effective_config_id,
            diff=[FieldChange(**change) for change in row.diff],
            created_at=row.created_at,
        )
        for row in rows
    ]


@router.get("/estimate", response_model=ReprocessEstimate)
def estimate(
    date_from: date,
    date_to: date,
    user: AdminUser,
    session: DbSession,
    settings: AppSettings,
    factory: SessionFactory,
) -> ReprocessEstimate:
    """Conversations in the range and the token upper bound. Does not call the model."""
    start, end = _range((date_from, date_to), settings)
    active, policy = _active(session, settings)
    session.commit()
    limits = BatchLimits.from_settings(settings)
    plan = judge_plan(
        estimate_reprocess(
            session, start=start, end=end, effective=active, policy=policy, limits=limits
        ),
        limits=limits,
        budget=token_budget(settings, factory),
    )
    return ReprocessEstimate(
        conversations=plan.estimate.conversations,
        tokens=plan.estimate.tokens,
        allowed=plan.allowed,
        reason=plan.reason,
        batch_size=limits.batch_size,
    )


@router.post("", response_model=BatchJobInfo, status_code=202)
def start(
    body: RangeRequest,
    user: AdminUser,
    session: DbSession,
    settings: AppSettings,
    factory: SessionFactory,
    runner: Runner,
) -> BatchJobInfo:
    """Open the job with the active configuration; it runs after the reply."""
    start_at, end_at = _range(body, settings)
    active, policy = _active(session, settings)
    limits = BatchLimits.from_settings(settings)
    budget = token_budget(settings, factory)
    job = start_reprocess(
        session,
        start=start_at,
        end=end_at,
        effective=active,
        policy=policy,
        limits=limits,
        budget=budget,
        user_id=user.id,
    )
    result = BatchJobInfo.model_validate(job)
    session.commit()
    if job.status == "running":
        active_id = active.id

        def run(work: Session, row: BatchJob) -> None:
            config = work.get_one(EffectiveConfig, active_id)
            client = create_llm_client(settings, factory, effective_config=config.snapshot)
            classifier = create_classifier(settings, config.snapshot)
            try:
                finish_reprocess(
                    work,
                    row,
                    client=client,
                    effective=config,
                    policy=ClassificationPolicy(**config.snapshot["classification"]),
                    limits=limits,
                    budget=budget,
                    checkpoint=work.commit,
                    classifier=classifier,
                )
            finally:
                client.close()
                if classifier is not None:
                    classifier.close()

        runner.submit(f"reprocess-{job.id}", guarded(job.id, run))
    return result


@router.get("/proposals", response_model=Page[ProposalInfo])
def proposals(
    user: AdminUser,
    session: DbSession,
    paging: PageQuery,
    status: ProposalStatus | None = "pending",
) -> Page[ProposalInfo]:
    query = select(ReprocessProposal)
    if status is not None:
        query = query.where(ReprocessProposal.status == status)
    rows = list(session.scalars(paging.apply(query.order_by(ReprocessProposal.id.desc()))))
    return paging.wrap(_info(session, rows), count_rows(session, query))


@router.post("/proposals/{proposal_id}/apply", response_model=ProposalInfo)
def apply(proposal_id: int, user: AdminUser, session: DbSession) -> ProposalInfo:
    """Replace the current result's unlocked fields. A new digest revision is still manual."""
    apply_proposal(session, proposal_id)
    row = session.get_one(ReprocessProposal, proposal_id)
    from app.learning.audit import record

    record(
        session,
        actor_id=user.id,
        action="reprocess_applied",
        subject_type="thread",
        subject_id=row.thread_id,
        after={"proposal_id": proposal_id},
    )
    [result] = _info(session, [row])
    session.commit()
    return result


@router.post("/proposals/{proposal_id}/discard", response_model=ProposalInfo)
def discard(proposal_id: int, user: AdminUser, session: DbSession) -> ProposalInfo:
    row = discard_proposal(session, proposal_id)
    [result] = _info(session, [row])
    session.commit()
    return result
