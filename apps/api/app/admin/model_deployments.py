"""Model workspace. Activation is still exclusively handled by the configuration gate."""

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.admin.auth import AdminUser, AppSettings, DbSession
from app.admin.common import conflict, invalid
from app.admin.configs import ConfigRef
from app.admin.model_bundles import BundleInfo
from app.admin.settings import _settings_row
from app.learning.audit import record
from app.learning.configs import begin_settings_change, finish_settings_change
from app.learning.datasets import Line
from app.learning.history import BATCH
from app.learning.model_deployments import (
    LINES,
    check_registry,
    previous_switch,
    switched_line,
    workflow_versions,
)
from app.models import ConfigState, EffectiveConfig, HistoricalImport, ModelBundle, ModelEvaluation
from app.pipeline.workflow_config import Model, Workflows

router = APIRouter(prefix="/api/model-deployments")


class Version(ConfigRef):
    workflows: Workflows


class Deployment(BaseModel):
    active: Version
    candidate: Version | None
    candidate_line: Line | None
    previous: Version | None
    previous_line: Line | None
    bundles: list[BundleInfo]
    baselines: dict[Line, dict[str, Any]]


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    business_line: Line
    active_id: int = Field(gt=0, lt=2**63)
    evaluation_id: int = Field(gt=0, lt=2**63)


def _version(config: EffectiveConfig) -> Version:
    return Version(
        **ConfigRef.model_validate(config).model_dump(), workflows=workflow_versions(config)
    )


@router.get("")
def deployment(session: DbSession, user: AdminUser, settings: AppSettings) -> Deployment:
    active = begin_settings_change(session, settings)
    state = session.get_one(ConfigState, 1)
    candidate = session.get(EffectiveConfig, state.candidate_id) if state.candidate_id else None
    previous = previous_switch(session, active)
    workflows = workflow_versions(active)
    versions = {
        (line, model["version"])
        for line in LINES
        for model in workflows[line]["models"]
        if model["provider"] == "f94"
    }
    history = session.get(HistoricalImport, BATCH)
    baselines = {
        line: baseline
        for line, baseline in (history.baselines if history else {}).items()
        if (line, baseline.get("model_sha256")) in versions
        and baseline.get("kind") == "historical_cross_validation"
    }
    bundles = session.scalars(
        select(ModelBundle).where(ModelBundle.sha256.in_([v for _, v in versions]))
    )
    result = Deployment(
        active=_version(active),
        candidate=_version(candidate) if candidate else None,
        candidate_line=switched_line(active, candidate),
        previous=_version(previous) if previous else None,
        previous_line=switched_line(active, previous),
        bundles=[
            BundleInfo.model_validate(b) for b in bundles if (b.business_line, b.sha256) in versions
        ],
        baselines=baselines,
    )
    session.commit()
    return result


@router.post("/candidate", status_code=201)
def propose(body: Selection, session: DbSession, user: AdminUser, settings: AppSettings) -> Version:
    active = begin_settings_change(session, settings)
    if active.id != body.active_id:
        raise conflict("deployment_changed")
    if session.get_one(ConfigState, 1).candidate_id is not None:
        raise conflict("deployment_pending")
    job = session.get(ModelEvaluation, body.evaluation_id)
    if not job or job.bundle.business_line != body.business_line:
        raise invalid("evaluation_id", "evaluation_bundle_mismatch")
    if job.status != "completed" or not job.report:
        raise conflict("evaluation_incomplete")
    line = body.business_line
    workflows = workflow_versions(active)
    flow = workflows[line]
    if flow["strategy"] == "single" and any(
        m["provider"] == "f94" and m["version"] == job.bundle.sha256 for m in flow["models"]
    ):
        raise conflict("already_active")
    model = Model(provider="f94", version=job.bundle.sha256, registered=True)
    proposed = {
        **workflows,
        line: {**flow, "strategy": "single", "models": [model.model_dump(mode="json")]},
    }
    Workflows.model_validate(proposed)
    check_registry(session, settings, proposed)
    row = _settings_row(session)
    row.workflows = proposed
    row.updated_by_id = user.id
    candidate = finish_settings_change(session, settings, user.id, workflows_only=True)
    record(
        session,
        actor_id=user.id,
        action="model_candidate_created",
        subject_type="effective_config",
        subject_id=candidate.id,
        before={"active_id": active.id},
        after={"business_line": line, "bundle_id": job.bundle_id, "evaluation_id": job.id},
    )
    result = _version(candidate)
    session.commit()
    return result
