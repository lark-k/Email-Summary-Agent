"""Held-out evaluations of the active and candidate configurations, and their comparison.

Both runs of a comparison use the candidate's example set: the baseline is the active
configuration evaluated on that set, so the gate compares pipelines on one set of examples.
"""

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.admin.auth import AdminUser, AppSettings, DbSession
from app.admin.batch_jobs import (
    BatchJobInfo,
    Runner,
    SessionFactory,
    guarded,
    token_budget,
)
from app.admin.common import Page, PageQuery, conflict, count_rows
from app.admin.configs import ConfigRef
from app.learning.activation import case_counts, preview_gate
from app.learning.batch import BatchLimits, judge_plan
from app.learning.configs import begin_settings_change
from app.learning.eval_cases import estimate_evaluation, finish_evaluation, start_evaluation
from app.llm import create_classifier, create_llm_client
from app.models import BatchJob, ConfigState, EffectiveConfig, EvalRun

Target = Literal["active", "candidate"]


class EvalRunInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    effective_config_id: int | None
    example_set_version_id: int | None
    macro_f1: float | None
    ad_false_kill_rate: float | None
    parsing_pass_rate: float | None
    recall: dict[str, float]
    confusion: dict[str, dict[str, int]]
    case_count: int
    created_at: datetime


class EvaluationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: Target


class EvaluationEstimate(BaseModel):
    target: Target
    conversations: int
    tokens: int
    allowed: bool
    # `batch_size` or `budget` when the run would be refused.
    reason: str | None
    batch_size: int


class GateInfo(BaseModel):
    status: str
    reasons: list[str]
    comparable: bool
    sufficient: bool


class Comparison(BaseModel):
    active: ConfigRef
    candidate: ConfigRef | None
    # The example set both runs must use.
    example_set_version_id: int | None
    baseline: EvalRunInfo | None
    proposed: EvalRunInfo | None
    gate: GateInfo | None
    # Held-out cases per expected category in the proposed run.
    case_counts: dict[str, int]
    min_cases_per_category: int


router = APIRouter(prefix="/api/evaluations")


def _configs(session: Session) -> tuple[EffectiveConfig, EffectiveConfig | None]:
    state = session.get_one(ConfigState, 1)
    active = session.get_one(EffectiveConfig, state.active_id)
    candidate = session.get(EffectiveConfig, state.candidate_id) if state.candidate_id else None
    return active, candidate


def _target(session: Session, target: Target) -> tuple[EffectiveConfig, int | None]:
    """The configuration to evaluate and the example set its run is recorded against."""
    active, candidate = _configs(session)
    if target == "candidate":
        if candidate is None:
            raise conflict("candidate_missing")
        return candidate, candidate.example_set_version_id
    pinned = candidate.example_set_version_id if candidate else active.example_set_version_id
    return active, pinned


@router.get("", response_model=Page[EvalRunInfo])
def evaluations(user: AdminUser, session: DbSession, paging: PageQuery) -> Page[EvalRunInfo]:
    query = select(EvalRun)
    rows = session.scalars(paging.apply(query.order_by(EvalRun.id.desc())))
    return paging.wrap([EvalRunInfo.model_validate(r) for r in rows], count_rows(session, query))


@router.get("/estimate", response_model=EvaluationEstimate)
def estimate(
    target: Target,
    user: AdminUser,
    session: DbSession,
    settings: AppSettings,
    factory: SessionFactory,
) -> EvaluationEstimate:
    """Held-out conversations and the token upper bound. Does not call the model."""
    begin_settings_change(session, settings)
    session.commit()
    effective, _pinned = _target(session, target)
    limits = BatchLimits.from_settings(settings)
    plan = judge_plan(
        estimate_evaluation(session, effective=effective, limits=limits),
        limits=limits,
        budget=token_budget(settings, factory),
    )
    return EvaluationEstimate(
        target=target,
        conversations=plan.estimate.conversations,
        tokens=plan.estimate.tokens,
        allowed=plan.allowed,
        reason=plan.reason,
        batch_size=limits.batch_size,
    )


@router.post("", response_model=BatchJobInfo, status_code=202)
def start(
    body: EvaluationRequest,
    user: AdminUser,
    session: DbSession,
    settings: AppSettings,
    factory: SessionFactory,
    runner: Runner,
) -> BatchJobInfo:
    """Open the job; a refused plan is returned finished, otherwise it runs after the reply."""
    begin_settings_change(session, settings)
    effective, pinned = _target(session, body.target)
    limits = BatchLimits.from_settings(settings)
    budget = token_budget(settings, factory)
    job = start_evaluation(
        session,
        effective=effective,
        limits=limits,
        budget=budget,
        example_set_version_id=pinned,
        user_id=user.id,
    )
    result = BatchJobInfo.model_validate(job)
    session.commit()
    if job.status == "running":
        effective_id = effective.id

        def run(work: Session, row: BatchJob) -> None:
            config = work.get_one(EffectiveConfig, effective_id)
            client = create_llm_client(settings, factory, effective_config=config.snapshot)
            classifier = create_classifier(settings, config.snapshot)
            try:
                finish_evaluation(
                    work,
                    row,
                    client=client,
                    effective=config,
                    limits=limits,
                    budget=budget,
                    checkpoint=work.commit,
                    classifier=classifier,
                )
            finally:
                client.close()
                if classifier is not None:
                    classifier.close()

        runner.submit(f"eval-{job.id}", guarded(job.id, run))
    return result


@router.get("/comparison", response_model=Comparison)
def comparison(user: AdminUser, session: DbSession, settings: AppSettings) -> Comparison:
    """The latest baseline and candidate runs on the candidate's example set, and the gate."""
    begin_settings_change(session, settings)
    session.commit()
    active, candidate = _configs(session)
    pinned = candidate.example_set_version_id if candidate else active.example_set_version_id
    baseline = _latest(session, active.id, pinned)
    proposed = _latest(session, candidate.id, pinned) if candidate else None
    gate = None
    counts: dict[str, int] = {}
    if proposed is not None:
        counts = dict(case_counts(session, proposed.id))
    if candidate is not None and baseline is not None and proposed is not None:
        decision = preview_gate(session, active, candidate, baseline, proposed)
        gate = GateInfo(
            status=decision.status,
            reasons=list(decision.reasons),
            comparable=decision.comparable,
            sufficient=decision.sufficient,
        )
    evaluation: dict[str, Any] = active.snapshot.get("evaluation") or {}
    return Comparison(
        active=ConfigRef.model_validate(active),
        candidate=ConfigRef.model_validate(candidate) if candidate else None,
        example_set_version_id=pinned,
        baseline=EvalRunInfo.model_validate(baseline) if baseline else None,
        proposed=EvalRunInfo.model_validate(proposed) if proposed else None,
        gate=gate,
        case_counts=counts,
        min_cases_per_category=int(
            evaluation.get("min_cases_per_category", settings.eval_min_cases_per_category)
        ),
    )


def _latest(session: Session, config_id: int, example_set_version_id: int | None) -> EvalRun | None:
    query = select(EvalRun).where(EvalRun.effective_config_id == config_id)
    query = query.where(
        EvalRun.example_set_version_id.is_(None)
        if example_set_version_id is None
        else EvalRun.example_set_version_id == example_set_version_id
    )
    return session.scalar(query.order_by(EvalRun.id.desc()).limit(1))
