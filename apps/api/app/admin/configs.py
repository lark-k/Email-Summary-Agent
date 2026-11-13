"""Inspect active/candidate snapshots without exposing an activation bypass."""

from datetime import datetime
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from app.admin.auth import AdminUser, AppSettings, CurrentUser, DbSession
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
