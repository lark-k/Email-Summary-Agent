"""Held-out evaluations of the active and candidate configurations, and their comparison."""

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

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
from app.learning.history import BATCH
from app.learning.history_baselines import license_metrics
from app.learning.model_deployments import workflow_versions
from app.llm import create_llm_client
from app.models import (
    BatchJob,
    ConfigState,
    EffectiveConfig,
    EvalLicenseReport,
    EvalRun,
    HistoricalImport,
)

Target = Literal["active", "candidate"]


class LicenseReportInfo(BaseModel):
    dataset_version: str
    shared_count: int
    supplemented: bool
    created_at: datetime
    count: int
    license: int
    correct_dispatch: int
    missed: int
    wrong_class: int
    false_dispatch: int
    macro_f1: float | None
    confusion: dict[str, dict[str, int]]


class EvalRunInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    effective_config_id: int | None
    macro_f1: float | None
    ad_false_kill_rate: float | None
    parsing_pass_rate: float | None
    recall: dict[str, float]
    confusion: dict[str, dict[str, int]]
    case_count: int
    created_at: datetime
    license_report: LicenseReportInfo | None

    @field_validator("license_report", mode="before")
    @classmethod
    def license_scores(cls, report: Any) -> Any:
        if not isinstance(report, EvalLicenseReport):
            return report
        scores = license_metrics(report.confusion)
        if not scores["license"]:
            # Negative cases can measure false positives, never four-class recall.
            scores["macro_f1"] = None
        return LicenseReportInfo(
            dataset_version=report.dataset_version,
            shared_count=report.shared_count,
            supplemented=report.supplemented,
            created_at=report.created_at,
            **scores,
        )


class EvaluationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: Target
    multiple_batches: bool = False
    effective_config_id: int | None = Field(default=None, gt=0, lt=2**63)


class EvaluationEstimate(BaseModel):
    target: Target
    conversations: int
    platform_cases: int
    license_cases: int
    tokens: int
    uses_token_budget: bool
    allowed: bool
    # `batch_size` or `budget` when the run would be refused.
    reason: str | None
    batch_size: int


class GateInfo(BaseModel):
    status: str
    reasons: list[str]
    comparable: bool
    sufficient: bool


class LicenseReference(BaseModel):
    """Context for a replay. No historical score participates in a gate or trend."""

    config_ids: list[int]
    count: int
    folds: int
    macro_f1: float


class Comparison(BaseModel):
    active: ConfigRef
    candidate: ConfigRef | None
    baseline: EvalRunInfo | None
    proposed: EvalRunInfo | None
    license_reference: LicenseReference | None
    gate: GateInfo | None
    # Held-out cases per expected category in the proposed run.
    case_counts: dict[str, int]
    min_cases_per_category: int


router = APIRouter(prefix="/api/evaluations")


def _license_reference(
    session: Session, *configs: EffectiveConfig | None
) -> LicenseReference | None:
    history = session.get(HistoricalImport, BATCH)
    old = (history.baselines if history else {}).get("license") or {}
    if old.get("kind") != "historical_cross_validation" or old.get("method") != "stratified":
        return None
    matches = []
    for config in configs:
        if config is None:
            continue
        policy = workflow_versions(config)["license"]
        model = policy["models"][0]
        if (
            policy["strategy"] == "single"
            and model["provider"] == "f94"
            and model["version"] == old["model_sha256"]
        ):
            matches.append(config.id)
    if not matches:
        return None
    return LicenseReference(
        config_ids=matches,
        count=old["metrics"]["count"],
        folds=old["folds"],
        macro_f1=old["metrics"]["macro_f1"],
    )


def _configs(session: Session) -> tuple[EffectiveConfig, EffectiveConfig | None]:
    state = session.get_one(ConfigState, 1)
    active = session.get_one(EffectiveConfig, state.active_id)
    candidate = session.get(EffectiveConfig, state.candidate_id) if state.candidate_id else None
    return active, candidate


def _target(session: Session, target: Target, effective_config_id: int | None) -> EffectiveConfig:
    active, candidate = _configs(session)
    effective = candidate if target == "candidate" else active
    if effective is None:
        raise conflict("candidate_missing")
    if effective_config_id is not None and effective.id != effective_config_id:
        raise conflict("deployment_changed")
    return effective


@router.get("", response_model=Page[EvalRunInfo])
def evaluations(user: AdminUser, session: DbSession, paging: PageQuery) -> Page[EvalRunInfo]:
    query = select(EvalRun)
    rows = session.scalars(
        paging.apply(
            query.options(selectinload(EvalRun.license_report)).order_by(EvalRun.id.desc())
        )
    )
    return paging.wrap([EvalRunInfo.model_validate(r) for r in rows], count_rows(session, query))


@router.get("/estimate", response_model=EvaluationEstimate)
def estimate(
    target: Target,
    user: AdminUser,
    session: DbSession,
    settings: AppSettings,
    factory: SessionFactory,
    multiple_batches: bool = False,
    effective_config_id: int | None = Query(default=None, gt=0, lt=2**63),
) -> EvaluationEstimate:
    """Held-out conversations and the token upper bound. Does not call the model."""
    begin_settings_change(session, settings)
    session.commit()
    effective = _target(session, target, effective_config_id)
    limits = BatchLimits.from_settings(settings)
    budget = token_budget(settings, factory, effective)
    selection = estimate_evaluation(session, effective=effective, limits=limits)
    plan = judge_plan(
        selection,
        limits=limits,
        budget=budget,
        multiple_batches=multiple_batches,
    )
    return EvaluationEstimate(
        target=target,
        conversations=plan.estimate.conversations,
        platform_cases=selection.platform_cases,
        license_cases=selection.license_cases,
        tokens=plan.estimate.tokens,
        uses_token_budget=budget is not None and selection.tokens > 0,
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
    effective = _target(session, body.target, body.effective_config_id)
    if body.multiple_batches and session.scalar(
        select(BatchJob.id)
        .where(
            BatchJob.kind == "eval",
            BatchJob.effective_config_id == effective.id,
            BatchJob.status == "running",
        )
        .limit(1)
    ):
        raise conflict("deployment_check_running")
    limits = BatchLimits.from_settings(settings)
    budget = token_budget(settings, factory, effective)
    job = start_evaluation(
        session,
        effective=effective,
        limits=limits,
        budget=budget,
        user_id=user.id,
        multiple_batches=body.multiple_batches,
    )
    result = BatchJobInfo.model_validate(job)
    session.commit()
    if job.status == "running":
        effective_id = effective.id

        def run(work: Session, row: BatchJob) -> None:
            config = work.get_one(EffectiveConfig, effective_id)
            client = create_llm_client(settings, factory, effective_config=config.snapshot)
            try:
                finish_evaluation(
                    work,
                    row,
                    client=client,
                    effective=config,
                    limits=limits,
                    budget=budget,
                    checkpoint=work.commit,
                )
            finally:
                client.close()

        runner.submit(f"eval-{job.id}", guarded(job.id, run))
    return result


@router.get("/comparison", response_model=Comparison)
def comparison(user: AdminUser, session: DbSession, settings: AppSettings) -> Comparison:
    """Compare the latest runs for the active and candidate configurations."""
    begin_settings_change(session, settings)
    session.commit()
    active, candidate = _configs(session)
    baseline = _latest(session, active.id)
    proposed = _latest(session, candidate.id) if candidate else None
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
        baseline=EvalRunInfo.model_validate(baseline) if baseline else None,
        proposed=EvalRunInfo.model_validate(proposed) if proposed else None,
        license_reference=_license_reference(session, active, candidate)
        if baseline or proposed
        else None,
        gate=gate,
        case_counts=counts,
        min_cases_per_category=int(
            evaluation.get("min_cases_per_category", settings.eval_min_cases_per_category)
        ),
    )


def _latest(session: Session, config_id: int) -> EvalRun | None:
    query = select(EvalRun).where(EvalRun.effective_config_id == config_id)
    return session.scalar(query.order_by(EvalRun.id.desc()).limit(1))
