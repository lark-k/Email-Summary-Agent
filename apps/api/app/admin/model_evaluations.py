"""Independent model evaluations. Candidate configuration gates have separate routes and tables."""

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.admin.auth import AdminUser, AppSettings, DbSession
from app.admin.batch_jobs import Runner
from app.admin.common import Page, PageQuery, conflict, count_rows, invalid
from app.admin.model_bundles import BundleInfo
from app.core.errors import AppError, ErrorCode
from app.learning import model_evaluations as evaluations
from app.learning.audit import record
from app.learning.configs import config_hash
from app.learning.datasets import Line
from app.learning.evaluation_cohort import plan, scoring_config, select_cohort
from app.learning.history_baselines import SHA256
from app.models import ModelBundle, ModelEvaluation, ModelEvaluationItem, ModelPrediction

router = APIRouter(prefix="/api/model-evaluations")


class Population(BaseModel):
    dataset_version: str
    total: int
    eligible: int
    exclusions: dict[str, int]
    batch_size: int
    concurrency: int


class Estimate(Population):
    classifier_configured: bool


class Start(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    business_line: Line
    bundle_id: int = Field(gt=0, lt=2**63)
    dataset_version: SHA256 | None = None
    source_id: int | None = Field(default=None, gt=0, lt=2**63)
    batch_size: int | None = Field(default=None, ge=1, le=1000)
    concurrency: int | None = Field(default=None, ge=1, le=32)


class Progress(Population):
    id: int
    bundle: BundleInfo
    created_at: datetime
    created_by_id: int
    finished_at: datetime | None
    status: Literal["running", "failed", "cancelled", "interrupted", "completed"]
    reason: str | None
    completed: int
    current_batch: int
    total_batches: int
    percentage: float
    attempt: int


class BatchProgress(BaseModel):
    number: int
    total: int
    completed: int
    failed: int


class Detail(Progress):
    scoring_config: dict[str, Any]
    scoring_version: str
    batches: list[BatchProgress]
    report: dict[str, Any] | None


class Version(BaseModel):
    id: int
    bundle: BundleInfo
    dataset_version: str
    scoring_version: str
    eligible: int
    created_at: datetime
    scores: dict[str, Any]


class Result(BaseModel):
    thread_id: int
    eval_case_id: int | None
    position: int | None
    batch_number: int | None
    expected: str
    exclusion: str | None
    failure: str | None
    prediction_id: int | None
    first_category: str | None
    first_automatic: bool | None
    predicted_category: str | None
    automatic: bool | None
    scores: dict[str, float] | None
    model_version: str | None


def _progress(job: ModelEvaluation) -> Progress:
    percentage = round(100 * job.completed / job.eligible, 2)
    if job.completed < job.eligible:
        percentage = min(percentage, 99.99)
    return Progress(
        id=job.id,
        bundle=BundleInfo.model_validate(job.bundle),
        created_at=job.created_at,
        created_by_id=job.created_by_id,
        finished_at=job.finished_at,
        dataset_version=job.dataset_version,
        total=job.total,
        eligible=job.eligible,
        exclusions=job.exclusions,
        batch_size=job.batch_size,
        concurrency=job.concurrency,
        status=job.status,
        reason=job.reason,
        completed=job.completed,
        current_batch=job.current_batch,
        total_batches=(job.eligible + job.batch_size - 1) // job.batch_size,
        percentage=percentage,
        attempt=job.attempt,
    )


def _job(session: Session, job_id: int, *, lock: bool = False) -> ModelEvaluation:
    if 0 < job_id < 2**63:
        job = evaluations.lock_job(session, job_id, read=not lock)
        if job is not None:
            return job
    raise AppError(ErrorCode.NOT_FOUND, 404)


def _audit(session: Session, job: ModelEvaluation, user_id: int, action: str) -> Progress:
    record(
        session,
        actor_id=user_id,
        action=f"model_evaluation_{action}",
        subject_type="model_evaluation",
        subject_id=job.id,
        after={
            "bundle_id": job.bundle_id,
            "dataset_version": job.dataset_version,
            "attempt": job.attempt,
            "completed": job.completed,
            "eligible": job.eligible,
        },
    )
    result = _progress(job)
    session.commit()
    return result


def _duplicate(exc: IntegrityError) -> None:
    if (
        getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        == "uq_model_evaluation_running"
    ):
        raise conflict("evaluation_running") from None
    raise exc


def _submit(session, runner, result, endpoint):
    try:
        runner.submit(
            f"model-evaluation-{result.id}", evaluations.run(result.id, result.attempt, endpoint)
        )
    except Exception:
        job = _job(session, result.id, lock=True)
        if job.status == "running" and job.attempt == result.attempt:
            evaluations.stop(job, "failed", "evaluation_failed")
            session.commit()
        return _progress(job)
    return result


@router.get("/estimate")
def estimate(
    business_line: Line,
    session: DbSession,
    user: AdminUser,
    settings: AppSettings,
    source_id: Annotated[int | None, Query(gt=0, lt=2**63)] = None,
) -> Estimate:
    data = select_cohort(session, user, business_line, settings.eval_max_messages, source_id)
    return Estimate(
        dataset_version=data.dataset_version,
        total=data.total,
        eligible=data.eligible,
        exclusions=data.exclusions,
        batch_size=settings.batch_size,
        concurrency=settings.batch_concurrency,
        classifier_configured=bool(settings.classification_url),
    )


@router.post("", status_code=202)
def start(
    body: Start,
    session: DbSession,
    user: AdminUser,
    settings: AppSettings,
    runner: Runner,
) -> Progress:
    bundle = session.get(ModelBundle, body.bundle_id)
    if not bundle or bundle.business_line != body.business_line:
        raise invalid("bundle_id", "evaluation_bundle_mismatch")
    if not settings.classification_url:
        raise conflict("classifier_unavailable")
    try:
        job = plan(
            session,
            user,
            bundle,
            limit=settings.eval_max_messages,
            batch_size=body.batch_size or settings.batch_size,
            concurrency=body.concurrency or settings.batch_concurrency,
            dataset_version=body.dataset_version,
            source_id=body.source_id,
        )
        result = _audit(session, job, user.id, "started")
    except IntegrityError as exc:
        _duplicate(exc)
    return _submit(session, runner, result, settings.classification_url)


@router.get("")
def history(
    session: DbSession,
    user: AdminUser,
    business_line: Line,
    paging: PageQuery,
    bundle_id: int | None = None,
    dataset_version: SHA256 | None = None,
) -> Page[Progress]:
    query = (
        select(ModelEvaluation).join(ModelBundle).where(ModelBundle.business_line == business_line)
    )
    if bundle_id is not None:
        query = query.where(ModelEvaluation.bundle_id == bundle_id)
    if dataset_version:
        query = query.where(ModelEvaluation.dataset_version == dataset_version)
    page = paging.apply(query.order_by(ModelEvaluation.id.desc()))
    return paging.wrap(
        [_progress(row) for row in session.scalars(page)], count_rows(session, query)
    )


def _scores(report: dict) -> dict:
    def f1(rows):
        return {
            key: row["f1"] if row["support"] or row["predicted"] else None
            for key, row in rows.items()
        }

    if "macro_f1" in report:
        return {"macro_f1": report["macro_f1"], "classes": f1(report["per_class"])}
    return {
        stage: {
            "business_coverage": report[stage]["business_coverage"],
            "full": f1(report[stage]["full_per_class"]),
            "automatic": f1(report[stage]["automatic_per_class"]),
        }
        for stage in ("first", "latest")
    }


def scoring_version(config: dict) -> str:
    return config_hash({k: v for k, v in config.items() if k != "model_version"})


@router.get("/versions")
def versions(business_line: Line, session: DbSession, user: AdminUser) -> list[Version]:
    """One completed run per bundle, population and scoring contract, across all pages."""
    job = ModelEvaluation
    latest = (
        select(func.max(job.id))
        .join(ModelBundle)
        .where(ModelBundle.business_line == business_line, job.status == "completed")
        .group_by(job.bundle_id, job.dataset_version, job.scoring_config)
    )
    rows = session.execute(
        select(job, job.report)
        .join(ModelBundle)
        .where(job.id.in_(latest))
        .order_by(ModelBundle.trained_at, job.bundle_id, job.id)
    )
    return [
        Version(
            id=row.id,
            bundle=BundleInfo.model_validate(row.bundle),
            dataset_version=row.dataset_version,
            scoring_version=scoring_version(row.scoring_config),
            eligible=row.eligible,
            created_at=row.created_at,
            scores=_scores(report),
        )
        for row, report in rows
    ]


@router.get("/{job_id}")
def detail(job_id: int, session: DbSession, user: AdminUser) -> Detail:
    job = _job(session, job_id)
    item = ModelEvaluationItem
    batches = session.execute(
        select(
            item.batch_number.label("number"),
            func.count().label("total"),
            func.count(item.prediction_id).label("completed"),
            func.count(item.failure).label("failed"),
        )
        .where(item.evaluation_id == job_id, item.batch_number.is_not(None))
        .group_by(item.batch_number)
        .order_by(item.batch_number)
    ).mappings()
    return Detail(
        **_progress(job).model_dump(),
        scoring_config=job.scoring_config,
        scoring_version=scoring_version(job.scoring_config),
        batches=[BatchProgress.model_validate(row) for row in batches],
        report=job.report if job.status == "completed" else None,
    )


@router.get("/{job_id}/items")
def items(
    job_id: int,
    session: DbSession,
    user: AdminUser,
    paging: PageQuery,
    outcome: Literal["excluded", "pending", "succeeded", "failed"] | None = None,
    batch_number: Annotated[int, Query(ge=1)] | None = None,
) -> Page[Result]:
    _job(session, job_id)
    item, prediction = ModelEvaluationItem, ModelPrediction
    query = (
        select(
            item.thread_id,
            item.eval_case_id,
            item.position,
            item.batch_number,
            item.expected,
            item.exclusion,
            item.failure,
            item.prediction_id,
            item.first_category,
            item.first_automatic,
            prediction.predicted_category,
            prediction.automatic,
            prediction.scores,
            prediction.model_version,
        )
        .outerjoin(prediction, prediction.id == item.prediction_id)
        .where(item.evaluation_id == job_id)
    )
    if batch_number:
        query = query.where(item.batch_number == batch_number)
    if outcome == "excluded":
        query = query.where(item.exclusion.is_not(None))
    elif outcome == "pending":
        query = query.where(
            item.position.is_not(None), item.prediction_id.is_(None), item.failure.is_(None)
        )
    elif outcome == "failed":
        query = query.where(item.failure.is_not(None))
    elif outcome == "succeeded":
        query = query.where(item.prediction_id.is_not(None))
    rows = session.execute(paging.apply(query.order_by(item.position, item.thread_id))).mappings()
    return paging.wrap([Result.model_validate(row) for row in rows], count_rows(session, query))


@router.post("/{job_id}/cancel")
def cancel(job_id: int, session: DbSession, user: AdminUser) -> Progress:
    job = _job(session, job_id, lock=True)
    if job.status != "running":
        raise conflict("evaluation_not_running")
    evaluations.stop(job, "cancelled")
    return _audit(session, job, user.id, "cancelled")


@router.post("/{job_id}/resume", status_code=202)
def resume(
    job_id: int,
    session: DbSession,
    user: AdminUser,
    settings: AppSettings,
    runner: Runner,
) -> Progress:
    job = _job(session, job_id, lock=True)
    if job.status not in {"failed", "interrupted", "cancelled"}:
        raise conflict("evaluation_not_resumable")
    if job.scoring_config != scoring_config(job.bundle):
        raise conflict("classifier_incompatible")
    if not settings.classification_url:
        raise conflict("classifier_unavailable")
    job.attempt += 1
    job.status, job.reason, job.finished_at = "running", None, None
    try:
        result = _audit(session, job, user.id, "resumed")
    except IntegrityError as exc:
        _duplicate(exc)
    return _submit(session, runner, result, settings.classification_url)
