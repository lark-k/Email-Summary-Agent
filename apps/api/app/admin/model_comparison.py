"""Drill into frozen test outcomes, separately from the mutable dataset browser."""

from typing import Annotated, Any

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.admin.auth import AdminUser, DbSession
from app.admin.common import Page, PageQuery, conflict, count_rows, invalid
from app.core.errors import AppError, ErrorCode
from app.learning.history_baselines import SHA256
from app.learning.model_comparison import (
    Assessment,
    Coordination,
    Mode,
    Stage,
    coordinate_runs,
    scored_query,
)
from app.models import EffectiveConfig, ModelEvaluation

router = APIRouter(prefix="/api/model-evaluations")
Identifier = Annotated[int, Query(gt=0, lt=2**63)]
Code = Annotated[str | None, Query(min_length=1, max_length=64)]


class ScoredThread(BaseModel):
    thread_id: int
    position: int
    subject: str | None
    readable: bool
    expected: str
    predicted: str
    raw: str
    scores: dict[str, float] | None
    correct: bool
    automatic: bool | None = None
    before: str | None = None
    license_code: str | None = None
    license_scores: dict[str, float] | None = None


class JointReport(BaseModel):
    platform_id: int
    license_id: int
    config_id: int
    manifest: str
    exclusions: dict[str, int]
    report: dict[str, Any] | None


def _completed(session: Session, identifier: int) -> ModelEvaluation:
    job = session.get(ModelEvaluation, identifier) if 0 < identifier < 2**63 else None
    if not job:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    if job.status != "completed":
        raise conflict("evaluation_incomplete")
    return job


def _pair(
    session: Session, platform: ModelEvaluation, license_id: int, config_id: int
) -> Coordination:
    other = _completed(session, license_id)
    if platform.bundle.business_line != "platform" or other.bundle.business_line != "license":
        raise invalid("license_id", "evaluation_bundle_mismatch")
    config = session.get(EffectiveConfig, config_id)
    if not config:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    return coordinate_runs(session, platform, other, config)


@router.get("/{job_id}/coordination")
def coordination(
    job_id: int,
    license_id: Identifier,
    config_id: Identifier,
    user: AdminUser,
    session: DbSession,
) -> JointReport:
    match = _pair(session, _completed(session, job_id), license_id, config_id)
    return JointReport(
        platform_id=job_id,
        license_id=license_id,
        config_id=config_id,
        exclusions=match.exclusions,
        manifest=match.manifest,
        report=match.report(),
    )


@router.get("/{job_id}/cases")
def cases(
    job_id: int,
    session: DbSession,
    user: AdminUser,
    paging: PageQuery,
    stage: Stage = "latest",
    mode: Mode = "raw",
    result: Assessment | None = None,
    expected: Code = None,
    predicted: Code = None,
    license_id: Annotated[int | None, Query(gt=0, lt=2**63)] = None,
    config_id: Annotated[int | None, Query(gt=0, lt=2**63)] = None,
    manifest: SHA256 | None = None,
) -> Page[ScoredThread]:
    job = _completed(session, job_id)
    dispatch = result not in (None, "correct", "incorrect")
    if (job.bundle.business_line == "platform" and dispatch) or (
        job.bundle.business_line == "license" and (stage != "latest" or mode != "raw")
    ):
        raise invalid("result", "invalid_evaluation_result")
    if license_id or config_id or manifest:
        if not (license_id and config_id and manifest) or stage != "latest" or mode != "raw":
            raise invalid("result", "invalid_evaluation_result")
        match = _pair(session, job, license_id, config_id)
        if match.manifest != manifest:
            raise conflict("evaluation_dataset_changed")
        rows = [
            row
            for row in match.rows
            if (not expected or row["expected"] == expected)
            and (not predicted or row["predicted"] == predicted)
            and (not result or row["correct"] == (result == "correct"))
        ]
        start = (paging.page - 1) * paging.page_size
        return paging.wrap(
            [ScoredThread.model_validate(r) for r in rows[start : start + paging.page_size]],
            len(rows),
        )
    source = scored_query(session, job, stage, mode, result)
    query = select(source)
    if expected:
        query = query.where(source.c.expected == expected)
    if predicted:
        query = query.where(source.c.predicted == predicted)
    page = session.execute(paging.apply(query.order_by(source.c.position))).mappings()
    return paging.wrap([ScoredThread.model_validate(r) for r in page], count_rows(session, query))
