"""Inspect snapshots, and activate or roll back a whole one through the release gate."""

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select

from app.admin.auth import AdminUser, AppSettings, DbSession
from app.admin.common import checked_summary_provider, conflict, unique
from app.core.errors import AppError, ErrorCode
from app.learning.activation import activate_config, discard_candidate, rollback_config
from app.learning.configs import begin_settings_change, finish_settings_change, runtime_snapshot
from app.learning.diff import Change, ChangeKind, snapshot_changes
from app.learning.model_deployments import check_registry, previous_switch, workflow_versions
from app.models import ConfigAudit, ConfigState, EffectiveConfig


class ConfigItem(BaseModel):
    """The recorded id/hash identify the immutable original. Show its usable settings."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    pipeline_version_id: int
    content_hash: str
    snapshot: dict[str, Any]
    created_by_id: int | None
    created_at: datetime

    @field_validator("snapshot")
    @classmethod
    def current_settings(cls, value: dict[str, Any]) -> dict[str, Any]:
        return runtime_snapshot(value)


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
    # The model workspace can only undo the most recent, single-line change.
    active_id: int | None = Field(default=None, gt=0, lt=2**63)


class ActivationResult(BaseModel):
    status: str
    reasons: list[str]
    active: ConfigItem


class ConfigRef(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    content_hash: str
    created_by_id: int | None
    created_at: datetime


class SnapshotChange(BaseModel):
    # Keys from the snapshot root; a record with an id is named by its code, address or name.
    path: list[str]
    kind: ChangeKind
    before: Any
    after: Any


class RestoreResult(BaseModel):
    """The configuration left active after a rollback or discard, with no candidate."""

    active: ConfigItem
    # What the working copy could not take back: environment values, rule files, groups in use.
    unresolved: list[SnapshotChange]


class ConfigDiff(BaseModel):
    base: ConfigRef
    target: ConfigRef
    changes: list[SnapshotChange]


class AuditEntry(BaseModel):
    id: int
    # `activate`, `gate` (a refused activation), `rollback` or `discard`.
    action: str
    actor_id: int | None
    source: ConfigRef | None
    target: ConfigRef | None
    gate_status: str | None
    reasons: list[Any]
    signature: str | None
    created_at: datetime


class ConfigHistory(BaseModel):
    entries: list[AuditEntry]
    # Configurations that were active before, newest first; a rollback can return to them.
    previous: list[ConfigRef]


HISTORY_LIMIT = 50

router = APIRouter(prefix="/api/configs")


@router.get("", response_model=ConfigStatus)
def configs(user: AdminUser, session: DbSession, settings: AppSettings) -> ConfigStatus:
    current = begin_settings_change(session, settings)
    state = session.get_one(ConfigState, 1)
    candidate = session.get(EffectiveConfig, state.candidate_id) if state.candidate_id else None
    result = ConfigStatus(
        active=ConfigItem.model_validate(current),
        candidate=ConfigItem.model_validate(candidate) if candidate else None,
    )
    session.commit()
    return result


@router.get("/diff", response_model=ConfigDiff)
def diff(
    user: AdminUser,
    session: DbSession,
    settings: AppSettings,
    base_id: Annotated[int | None, Query(ge=1)] = None,
    target_id: Annotated[int | None, Query(ge=1)] = None,
) -> ConfigDiff:
    """What `target` changes from `base`; by default the candidate against the active one."""
    current = begin_settings_change(session, settings)
    state = session.get_one(ConfigState, 1)
    session.commit()
    base = session.get(EffectiveConfig, base_id) if base_id else current
    target = (
        session.get(EffectiveConfig, target_id)
        if target_id
        else session.get(EffectiveConfig, state.candidate_id or state.active_id)
    )
    if base is None or target is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    return ConfigDiff(
        base=ConfigRef.model_validate(base),
        target=ConfigRef.model_validate(target),
        changes=[
            SnapshotChange(path=list(c.path), kind=c.kind, before=c.before, after=c.after)
            for c in snapshot_changes(
                runtime_snapshot(base.snapshot), runtime_snapshot(target.snapshot)
            )
        ],
    )


@router.post("/candidates/from-settings", response_model=ConfigItem, status_code=201)
def capture_settings(user: AdminUser, session: DbSession, settings: AppSettings) -> ConfigItem:
    """Capture edited files/environment too. Credentials never enter the snapshot."""
    begin_settings_change(session, settings)
    candidate = finish_settings_change(session, settings, user.id)
    result = ConfigItem.model_validate(candidate)
    session.commit()
    return result


@router.post("/activate", response_model=ActivationResult)
def activate(
    body: ActivateRequest, user: AdminUser, session: DbSession, settings: AppSettings
) -> ActivationResult:
    begin_settings_change(session, settings)
    candidate_id = session.get_one(ConfigState, 1).candidate_id
    if candidate_id:
        candidate = session.get_one(EffectiveConfig, candidate_id)
        checked_summary_provider(settings, candidate)
        check_registry(session, settings, workflow_versions(candidate))
    decision, _active = activate_config(
        session,
        user_id=user.id,
        baseline_run_id=body.baseline_run_id,
        candidate_run_id=body.candidate_run_id,
        signature=body.signature,
    )
    from app.learning.audit import record

    record(
        session,
        actor_id=user.id,
        action="config_activation_reviewed",
        subject_type="effective_config",
        after={"status": decision.status},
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


@router.post("/rollback", response_model=RestoreResult)
def rollback(
    body: RollbackRequest, user: AdminUser, session: DbSession, settings: AppSettings
) -> RestoreResult:
    """Activate an earlier snapshot; settings and rules return to it as well."""
    active = begin_settings_change(session, settings)
    if body.active_id is not None:
        previous = previous_switch(session, active)
        if active.id != body.active_id or not previous or previous.id != body.effective_config_id:
            raise conflict("deployment_changed")
        if session.get_one(ConfigState, 1).candidate_id is not None:
            raise conflict("deployment_pending")
    config = session.get(EffectiveConfig, body.effective_config_id)
    if config:
        checked_summary_provider(settings, config)
        flows = workflow_versions(config)
        if any(m.get("registered") for flow in flows.values() for m in flow["models"]):
            # A candidate cannot be activated by posting its id as a rollback.
            approved = session.scalar(
                select(ConfigAudit.id)
                .where(ConfigAudit.action == "activate", ConfigAudit.to_config_id == config.id)
                .limit(1)
            )
            if approved is None:
                raise conflict("deployment_changed")
            check_registry(session, settings, flows)
    target, unresolved = rollback_config(
        session, settings, user_id=user.id, target_id=body.effective_config_id
    )
    result = _restored(target, unresolved)
    from app.learning.audit import record

    record(
        session,
        actor_id=user.id,
        action="config_rolled_back",
        subject_type="effective_config",
        subject_id=target.id,
    )
    session.commit()
    return result


@router.post("/discard", response_model=RestoreResult)
def discard(user: AdminUser, session: DbSession, settings: AppSettings) -> RestoreResult:
    """Drop the candidate; settings and rules return to the active snapshot."""
    current, unresolved = discard_candidate(session, settings, user_id=user.id)
    result = _restored(current, unresolved)
    session.commit()
    return result


def _restored(active: EffectiveConfig, unresolved: list[Change]) -> RestoreResult:
    return RestoreResult(
        active=ConfigItem.model_validate(active),
        unresolved=[
            SnapshotChange(path=list(c.path), kind=c.kind, before=c.before, after=c.after)
            for c in unresolved
        ],
    )


@router.get("/history", response_model=ConfigHistory)
def history(user: AdminUser, session: DbSession, settings: AppSettings) -> ConfigHistory:
    current = begin_settings_change(session, settings)
    session.commit()
    rows = list(
        session.scalars(select(ConfigAudit).order_by(ConfigAudit.id.desc()).limit(HISTORY_LIMIT))
    )
    switches = session.execute(
        select(ConfigAudit.from_config_id, ConfigAudit.to_config_id)
        .where(ConfigAudit.action.in_(("activate", "rollback")))
        .order_by(ConfigAudit.id.desc())
    ).all()
    previous_ids = unique(
        config_id
        for source_id, target_id in switches
        for config_id in (target_id, source_id)
        if config_id is not None and config_id != current.id
    )
    ids = {i for row in rows for i in (row.from_config_id, row.to_config_id) if i} | set(
        previous_ids
    )
    refs = {
        c.id: ConfigRef.model_validate(c)
        for c in session.scalars(select(EffectiveConfig).where(EffectiveConfig.id.in_(ids)))
    }
    return ConfigHistory(
        entries=[
            AuditEntry(
                id=row.id,
                action=row.action,
                actor_id=row.actor_id,
                source=refs.get(row.from_config_id) if row.from_config_id else None,
                target=refs.get(row.to_config_id) if row.to_config_id else None,
                gate_status=row.gate_status,
                reasons=list(row.reasons),
                signature=row.signature,
                created_at=row.created_at,
            )
            for row in rows
        ],
        previous=[refs[i] for i in previous_ids if i in refs],
    )
