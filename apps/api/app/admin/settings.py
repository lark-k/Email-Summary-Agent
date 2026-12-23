"""Editable console settings; processing changes create candidate snapshots.

Both roles can read mail groups, which the overview, threads and digests use as filters.
General settings and priorities are admin-only, and only admins edit anything. Processing
continues with the active snapshot until a gated activation. Send time and retention are
operational settings outside the processing snapshot and retain their existing behavior.
"""

from datetime import datetime, time
from typing import Annotated, Any

import structlog
from fastapi import APIRouter
from pydantic import AfterValidator, BaseModel, ConfigDict, Field
from pydantic_core import PydanticCustomError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.access import load_access
from app.admin.auth import AdminUser, AppSettings, CurrentUser, DbSession
from app.admin.common import NOT_NULL, Domain, Email, Name, conflict, unique
from app.core.config import MAX_RETENTION_DAYS, Settings
from app.core.console_settings import ConsoleSettings, load_console_settings
from app.core.errors import AppError, ErrorCode
from app.learning.configs import (
    begin_settings_change,
    finish_settings_change,
    processing_config,
    runtime_snapshot,
)
from app.models import AppSetting, Category, MailGroup, PriorityRule
from app.models.app_setting import SETTINGS_ROW_ID
from app.models.enums import Priority
from app.pipeline.ingest import parse_list_id
from app.pipeline.priority import PriorityReport
from app.pipeline.workflow_config import Workflows

logger = structlog.get_logger(__name__)

MAX_DOMAINS = 50


def _check_send_time(value: time) -> time:
    if value.tzinfo is not None:
        raise PydanticCustomError("time_has_offset", "TIMEZONE applies")
    return value.replace(second=0, microsecond=0)


Days = Annotated[int, Field(ge=1, le=MAX_RETENTION_DAYS)]
Domains = Annotated[list[Domain], Field(max_length=MAX_DOMAINS), AfterValidator(unique)]
SendTime = Annotated[time, AfterValidator(_check_send_time)]
ListId = Annotated[str, Field(max_length=255), AfterValidator(parse_list_id)]


class GeneralValues(BaseModel):
    company_domains: list[str]
    # Local time in `timezone`; daily digests go out every day, weekly ones on Mondays.
    digest_send_time: time
    body_retention_days: int
    eval_retention_days: int
    log_retention_days: int
    audit_retention_days: int


class GeneralSettings(GeneralValues):
    timezone: str
    # Fields saved in the console; the others come from the environment.
    saved: list[str]
    # The environment values, which a reset goes back to.
    defaults: GeneralValues


class GeneralUpdate(BaseModel):
    """Fields left out stay as they are; null goes back to the environment value."""

    model_config = ConfigDict(extra="forbid")

    company_domains: Domains | None = None
    digest_send_time: SendTime | None = None
    body_retention_days: Days | None = None
    eval_retention_days: Days | None = None
    log_retention_days: Days | None = None
    audit_retention_days: Days | None = None


class GroupItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    address: str
    # `List-Id` without angle brackets.
    list_id: str | None
    name: str
    enabled: bool
    created_at: datetime
    updated_at: datetime


class GroupCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    address: Email
    list_id: ListId | None = None
    name: Name
    enabled: bool = True


class GroupUpdate(BaseModel):
    """Fields left out stay as they are; `list_id: null` removes the List-Id."""

    model_config = ConfigDict(extra="forbid")

    address: Annotated[Email | None, NOT_NULL] = None
    list_id: ListId | None = None
    name: Annotated[Name | None, NOT_NULL] = None
    enabled: Annotated[bool | None, NOT_NULL] = None


class CategoryPriority(BaseModel):
    category: str
    category_name: str
    priority: Priority


class PriorityUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    priority: Priority


class PriorityResult(CategoryPriority):
    # Classified threads whose priority changed; manual overrides keep theirs.
    threads_changed: int


def _values(console: ConsoleSettings) -> dict[str, Any]:
    return {
        "company_domains": list(console.company_domains),
        "digest_send_time": console.digest_send_time,
        "body_retention_days": console.body_retention_days,
        "eval_retention_days": console.eval_retention_days,
        "log_retention_days": console.log_retention_days,
        "audit_retention_days": console.audit_retention_days,
    }


def _general(session: Session, settings: Settings) -> GeneralSettings:
    console = load_console_settings(session, settings)
    return GeneralSettings(
        **_values(console),
        timezone=settings.timezone,
        saved=sorted(console.saved),
        defaults=GeneralValues(**_values(ConsoleSettings.from_settings(settings))),
    )


def _settings_row(session: Session) -> AppSetting:
    session.execute(insert(AppSetting).values(id=SETTINGS_ROW_ID).on_conflict_do_nothing())
    row = session.get(AppSetting, SETTINGS_ROW_ID, with_for_update=True, populate_existing=True)
    assert row is not None
    return row


def _get_group(session: Session, group_id: int) -> MailGroup:
    group = session.get(MailGroup, group_id, with_for_update=True)
    if group is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    return group


def _check_group_unique(
    session: Session, address: str | None, list_id: str | None, group_id: int | None = None
) -> None:
    def taken(*condition: Any) -> bool:
        query = select(MailGroup.id).where(*condition)
        if group_id is not None:
            query = query.where(MailGroup.id != group_id)
        return session.scalar(query.limit(1)) is not None

    if address is not None and taken(MailGroup.address == address):
        raise conflict("address_taken")
    if list_id is not None and taken(MailGroup.list_id == list_id):
        raise conflict("list_id_taken")


def _get_category(session: Session, code: str) -> Category:
    category = session.scalar(select(Category).where(Category.code == code))
    if category is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    return category


router = APIRouter(prefix="/api/settings")


class WorkflowSettings(BaseModel):
    active: Workflows
    working: Workflows
    defaults: Workflows


class WorkflowUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workflows: Workflows


@router.get("/classification")
def classification_settings(
    user: AdminUser, session: DbSession, settings: AppSettings
) -> WorkflowSettings:
    active = processing_config(session, settings)
    row = session.get(AppSetting, SETTINGS_ROW_ID)
    current = runtime_snapshot(active.snapshot)["workflows"]
    result = WorkflowSettings(
        active=current,
        working=row.workflows if row and row.workflows else current,
        defaults=Workflows(),
    )
    session.commit()
    return result


@router.put("/classification")
def update_classification(
    body: WorkflowUpdate, user: AdminUser, session: DbSession, settings: AppSettings
) -> WorkflowSettings:
    from app.learning.audit import record
    from app.learning.model_deployments import check_registry

    begin_settings_change(session, settings)
    row = _settings_row(session)
    row.workflows = body.workflows.model_dump(mode="json")
    check_registry(session, settings, row.workflows)
    row.updated_by_id = user.id
    candidate = finish_settings_change(session, settings, user.id, workflows_only=True)
    record(
        session,
        actor_id=user.id,
        action="settings_changed",
        subject_type="settings",
        subject_id=SETTINGS_ROW_ID,
        after={"classification_config_id": candidate.id},
    )
    session.commit()
    return classification_settings(user, session, settings)


@router.get("/general", response_model=GeneralSettings)
def general(user: AdminUser, session: DbSession, settings: AppSettings) -> GeneralSettings:
    return _general(session, settings)


@router.patch("/general", response_model=GeneralSettings)
def update_general(
    body: GeneralUpdate, user: AdminUser, session: DbSession, settings: AppSettings
) -> GeneralSettings:
    begin_settings_change(session, settings)
    row = _settings_row(session)
    changes = {name: getattr(body, name) for name in body.model_fields_set}
    for name, value in changes.items():
        setattr(row, name, value)
    row.updated_by_id = user.id
    finish_settings_change(session, settings, user.id)
    from app.learning.audit import record

    record(
        session,
        actor_id=user.id,
        action="settings_changed",
        subject_type="settings",
        subject_id=1,
        after={
            name: value.isoformat() if isinstance(value, time) else value
            for name, value in changes.items()
        },
    )
    session.commit()
    logger.info(
        "settings_changed",
        user_id=user.id,
        **{
            name: value.isoformat() if isinstance(value, time) else value
            for name, value in changes.items()
        },
    )
    return _general(session, settings)


@router.get("/groups", response_model=list[GroupItem])
def groups(user: CurrentUser, session: DbSession) -> list[GroupItem]:
    """Every registered group, disabled ones too, by address."""
    rows = list(session.scalars(select(MailGroup).order_by(MailGroup.address)))
    access = load_access(session, user)
    if not access.unrestricted:
        rows = [row for row in rows if row.id in access.group_ids]
    return [GroupItem.model_validate(g) for g in rows]


@router.post("/groups", response_model=GroupItem, status_code=201)
def create_group(
    body: GroupCreate, user: AdminUser, session: DbSession, settings: AppSettings
) -> GroupItem:
    begin_settings_change(session, settings)
    _check_group_unique(session, body.address, body.list_id)
    group = MailGroup(**body.model_dump())
    session.add(group)
    finish_settings_change(session, settings, user.id)
    session.commit()
    logger.info("group_added", user_id=user.id, group_id=group.id, **body.model_dump())
    return GroupItem.model_validate(group)


@router.patch("/groups/{group_id}", response_model=GroupItem)
def update_group(
    group_id: int, body: GroupUpdate, user: AdminUser, session: DbSession, settings: AppSettings
) -> GroupItem:
    begin_settings_change(session, settings)
    group = _get_group(session, group_id)
    changes = body.model_dump(include=body.model_fields_set)
    _check_group_unique(session, changes.get("address"), changes.get("list_id"), group.id)
    for name, value in changes.items():
        setattr(group, name, value)
    finish_settings_change(session, settings, user.id)
    session.commit()
    logger.info("group_changed", user_id=user.id, group_id=group.id, **changes)
    return GroupItem.model_validate(group)


@router.get("/priorities", response_model=list[CategoryPriority])
def priorities(user: AdminUser, session: DbSession) -> list[CategoryPriority]:
    """The default priority of every category, in display order."""
    rows = session.execute(
        select(Category, PriorityRule.priority)
        .outerjoin(PriorityRule, PriorityRule.category_id == Category.id)
        .where(Category.archived_at.is_(None))
        .order_by(Category.sort_order, Category.id)
    )
    return [
        CategoryPriority(category=c.code, category_name=c.name, priority=p or Priority.MEDIUM)
        for c, p in rows
    ]


@router.put("/priorities/{category}", response_model=PriorityResult)
def update_priority(
    category: str,
    body: PriorityUpdate,
    user: AdminUser,
    session: DbSession,
    settings: AppSettings,
) -> PriorityResult:
    begin_settings_change(session, settings)
    found = _get_category(session, category)
    if found.archived_at is not None:
        raise conflict("category_inactive")
    rule = session.scalar(
        select(PriorityRule).where(PriorityRule.category_id == found.id).with_for_update()
    )
    if rule is None:
        rule = PriorityRule(category_id=found.id)
        session.add(rule)
    previous = rule.priority
    rule.priority = body.priority
    session.flush()
    finish_settings_change(session, settings, user.id)
    report = PriorityReport()
    session.commit()
    logger.info(
        "default_priority_changed",
        user_id=user.id,
        category=found.code,
        previous=previous.value if previous else None,
        priority=body.priority.value,
        threads_changed=report.changed,
    )
    return PriorityResult(
        category=found.code,
        category_name=found.name,
        priority=body.priority,
        threads_changed=report.changed,
    )
