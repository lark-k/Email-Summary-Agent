"""Inspect snapshots, and activate or roll back a whole one through the release gate."""

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.admin.auth import AdminUser, AppSettings, CurrentUser, DbSession
from app.admin.common import unique
from app.admin.examples import ExampleInfo
from app.core.errors import AppError, ErrorCode
from app.learning.activation import activate_config, discard_candidate, rollback_config
from app.learning.configs import begin_settings_change, finish_settings_change
from app.learning.diff import Change, ChangeKind, set_members, snapshot_changes
from app.learning.examples import eligible_query
from app.models import ConfigAudit, ConfigState, EffectiveConfig, Example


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


class ConfigRef(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    content_hash: str
    example_set_version_id: int | None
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


class ExampleChange(BaseModel):
    example_id: int
    # None once the example's source is withdrawn; its text is never returned then.
    example: ExampleInfo | None


class ConfigDiff(BaseModel):
    base: ConfigRef
    target: ConfigRef
    changes: list[SnapshotChange]
    examples_added: list[ExampleChange]
    examples_removed: list[ExampleChange]
    examples_kept: int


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


@router.get("/diff", response_model=ConfigDiff)
def diff(
    user: CurrentUser,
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
    old = set_members(session, base.example_set_version_id)
    new = set_members(session, target.example_set_version_id)
    added = [i for i in new if i not in set(old)]
    removed = [i for i in old if i not in set(new)]
    kept = len(set(old) & set(new))
    usable = {
        e.id: ExampleInfo.model_validate(e)
        for e in session.scalars(eligible_query().where(Example.id.in_(added + removed)))
    }
    return ConfigDiff(
        base=ConfigRef.model_validate(base),
        target=ConfigRef.model_validate(target),
        changes=[
            SnapshotChange(path=list(c.path), kind=c.kind, before=c.before, after=c.after)
            for c in snapshot_changes(base.snapshot, target.snapshot)
        ],
        examples_added=[ExampleChange(example_id=i, example=usable.get(i)) for i in added],
        examples_removed=[ExampleChange(example_id=i, example=usable.get(i)) for i in removed],
        examples_kept=kept,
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
def activate(body: ActivateRequest, user: AdminUser, session: DbSession) -> ActivationResult:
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
    """Activate an earlier snapshot; settings, rules and examples return to it as well."""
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
    """Drop the candidate; settings, rules and examples return to the active snapshot."""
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
def history(user: CurrentUser, session: DbSession, settings: AppSettings) -> ConfigHistory:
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
