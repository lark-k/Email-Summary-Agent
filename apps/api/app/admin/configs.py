"""Inspect snapshots, and activate or roll back a whole one through the release gate."""

from datetime import datetime
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from app.admin.auth import AdminUser, AppSettings, CurrentUser, DbSession
from app.core.errors import AppError, ErrorCode
from app.learning.activation import activate_config, rollback_config
from app.learning.configs import begin_settings_change, finish_settings_change
from app.models import ConfigState, EffectiveConfig


class ConfigItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    pipeline_version_id: int
    example_set_version_id: int | None
    content_hash: str
    snapshot: dict[str, Any]
    created_by_id: int | None
    created_at: datetime


class ConfigStatus(BaseModel):
    active: ConfigItem
    candidate: ConfigItem | None


class ActivateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    baseline_run_id: int = Field(gt=0)
    candidate_run_id: int = Field(gt=0)
    signature: str | None = Field(default=None, max_length=500)


class RollbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    effective_config_id: int = Field(gt=0)


class ActivationResult(BaseModel):
    status: str
    reasons: list[str]
    active: ConfigItem


router = APIRouter(prefix="/api/configs")


@router.get("", response_model=ConfigStatus)
def configs(user: CurrentUser, session: DbSession, settings: AppSettings) -> ConfigStatus:
    current = begin_settings_change(session, settings)
    state = session.get_one(ConfigState, 1)
    candidate = session.get(EffectiveConfig, state.candidate_id) if state.candidate_id else None
    result = ConfigStatus(
        active=ConfigItem.model_validate(current),
        candidate=ConfigItem.model_validate(candidate) if candidate else None,
    )
    session.commit()
    return result


@router.post("/candidates/from-settings", response_model=ConfigItem, status_code=201)
def capture_settings(user: AdminUser, session: DbSession, settings: AppSettings) -> ConfigItem:
    """Capture edited files/environment too. Credentials never enter the snapshot."""
    begin_settings_change(session, settings)
    candidate = finish_settings_change(session, settings, user.id)
    result = ConfigItem.model_validate(candidate)
    session.commit()
    return result


@router.post("/activate", response_model=ActivationResult)
def activate(body: ActivateRequest, user: AdminUser, session: DbSession) -> ActivationResult:
    decision, _active = activate_config(
        session,
        user_id=user.id,
        baseline_run_id=body.baseline_run_id,
        candidate_run_id=body.candidate_run_id,
        signature=body.signature,
    )
    session.commit()
    if decision.status not in {"pass", "needs_signature"} or (
        decision.status == "needs_signature" and not (body.signature or "").strip()
    ):
        raise AppError(
            ErrorCode.CONFLICT,
            409,
            [{"code": decision.status, "reasons": list(decision.reasons)}],
        )
    state = session.get_one(ConfigState, 1)
    current = session.get_one(EffectiveConfig, state.active_id)
    return ActivationResult(
        status=decision.status,
        reasons=list(decision.reasons),
        active=ConfigItem.model_validate(current),
    )


@router.post("/rollback", response_model=ConfigItem)
def rollback(body: RollbackRequest, user: AdminUser, session: DbSession) -> ConfigItem:
    target = rollback_config(session, user_id=user.id, target_id=body.effective_config_id)
    result = ConfigItem.model_validate(target)
    session.commit()
    return result
