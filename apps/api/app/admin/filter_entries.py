"""Editable allow/block lists; changes belong to the candidate configuration.

Environment entries are read-only. Keywords match subjects ignoring case. Processing
continues to use the active snapshot until a gated activation.
"""

from datetime import datetime
from typing import Annotated, Literal

import structlog
from fastapi import APIRouter, Response
from pydantic import BaseModel, ConfigDict, StringConstraints
from pydantic_core import PydanticCustomError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.admin.auth import AdminUser, AppSettings, CurrentUser, DbSession
from app.admin.common import clean_domain, clean_email, conflict, invalid
from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.learning.configs import begin_settings_change, finish_settings_change
from app.models import FilterEntry
from app.models.enums import FilterAction, FilterTarget

logger = structlog.get_logger(__name__)

ALLOW, BLOCK = FilterAction.ALLOW, FilterAction.BLOCK
SENDER, DOMAIN, KEYWORD = FilterTarget.SENDER, FilterTarget.DOMAIN, FilterTarget.KEYWORD
# The `Settings` list of each kind of entry, in display order.
ENVIRONMENT_LISTS = {
    (ALLOW, SENDER): "allowed_senders",
    (ALLOW, DOMAIN): "allowed_domains",
    (BLOCK, SENDER): "blocked_senders",
    (BLOCK, DOMAIN): "blocked_domains",
    (BLOCK, KEYWORD): "blocked_keywords",
}
Value = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=320)]


class FilterItem(BaseModel):
    # Null for an entry from the environment.
    id: int | None
    action: FilterAction
    target: FilterTarget
    value: str
    source: Literal["console", "environment"]
    created_at: datetime | None
    created_by_id: int | None


class FilterCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: FilterAction
    target: FilterTarget
    # A sender address, a domain (it covers its subdomains) or a subject keyword.
    value: Value


class FilterUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: Value


def _stored(entry: FilterEntry) -> FilterItem:
    return FilterItem(
        id=entry.id,
        action=entry.action,
        target=entry.target,
        value=entry.value,
        source="console",
        created_at=entry.created_at,
        created_by_id=entry.created_by_id,
    )


def _environment(settings: Settings) -> list[FilterItem]:
    return [
        FilterItem(
            id=None,
            action=action,
            target=target,
            value=value,
            source="environment",
            created_at=None,
            created_by_id=None,
        )
        for (action, target), name in ENVIRONMENT_LISTS.items()
        for value in getattr(settings, name)
    ]


def _value(target: FilterTarget, raw: str) -> str:
    try:
        if target == SENDER:
            return clean_email(raw)
        if target == DOMAIN:
            return clean_domain(raw)
    except PydanticCustomError as exc:
        raise invalid("body.value", exc.type) from None
    return raw


def _check_new(
    session: Session,
    settings: Settings,
    action: FilterAction,
    target: FilterTarget,
    value: str,
    entry_id: int | None = None,
) -> None:
    """Refuse a value the environment or another stored entry already lists."""
    if target == KEYWORD:
        listed = {v.lower() for v in getattr(settings, ENVIRONMENT_LISTS[(action, target)])}
        same = func.lower(FilterEntry.value) == value.lower()
        value_key = value.lower()
    else:
        listed = set(getattr(settings, ENVIRONMENT_LISTS[(action, target)]))
        same = FilterEntry.value == value
        value_key = value
    query = select(FilterEntry.id).where(
        FilterEntry.action == action, FilterEntry.target == target, same
    )
    if entry_id is not None:
        query = query.where(FilterEntry.id != entry_id)
    if value_key in listed or session.scalar(query.limit(1)) is not None:
        raise conflict("entry_exists")


def _get(session: Session, entry_id: int) -> FilterEntry:
    entry = session.get(FilterEntry, entry_id, with_for_update=True)
    if entry is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    return entry


router = APIRouter(prefix="/api/settings")


@router.get("/filters", response_model=list[FilterItem])
def filters(
    user: CurrentUser,
    session: DbSession,
    settings: AppSettings,
    action: FilterAction | None = None,
    target: FilterTarget | None = None,
) -> list[FilterItem]:
    """Grouped by action and target; within each, the environment entries come first."""
    order = list(ENVIRONMENT_LISTS)
    items = [
        *_environment(settings),
        *(_stored(e) for e in session.scalars(select(FilterEntry).order_by(FilterEntry.id))),
    ]
    items.sort(key=lambda i: (order.index((i.action, i.target)), i.source != "environment"))
    return [
        i
        for i in items
        if (action is None or i.action == action) and (target is None or i.target == target)
    ]


@router.post("/filters", response_model=FilterItem, status_code=201)
def create_filter(
    body: FilterCreate, user: AdminUser, session: DbSession, settings: AppSettings
) -> FilterItem:
    begin_settings_change(session, settings)
    if (body.action, body.target) not in ENVIRONMENT_LISTS:
        raise invalid("body.target", "keyword_cannot_be_allowed")
    value = _value(body.target, body.value)
    _check_new(session, settings, body.action, body.target, value)
    entry = FilterEntry(action=body.action, target=body.target, value=value, created_by_id=user.id)
    session.add(entry)
    finish_settings_change(session, settings, user.id)
    session.commit()
    session.refresh(entry)
    logger.info(
        "filter_entry_added",
        user_id=user.id,
        entry_id=entry.id,
        action=entry.action.value,
        target=entry.target.value,
        value=value,
    )
    return _stored(entry)


@router.patch("/filters/{entry_id}", response_model=FilterItem)
def update_filter(
    entry_id: int, body: FilterUpdate, user: AdminUser, session: DbSession, settings: AppSettings
) -> FilterItem:
    begin_settings_change(session, settings)
    entry = _get(session, entry_id)
    value = _value(entry.target, body.value)
    _check_new(session, settings, entry.action, entry.target, value, entry.id)
    previous, entry.value = entry.value, value
    finish_settings_change(session, settings, user.id)
    session.commit()
    session.refresh(entry)
    logger.info(
        "filter_entry_changed", user_id=user.id, entry_id=entry.id, previous=previous, value=value
    )
    return _stored(entry)


@router.delete("/filters/{entry_id}", status_code=204)
def delete_filter(
    entry_id: int, user: AdminUser, session: DbSession, settings: AppSettings
) -> Response:
    begin_settings_change(session, settings)
    entry = _get(session, entry_id)
    deleted = {"action": entry.action.value, "target": entry.target.value, "value": entry.value}
    session.delete(entry)
    finish_settings_change(session, settings, user.id)
    session.commit()
    logger.info("filter_entry_deleted", user_id=user.id, entry_id=entry_id, **deleted)
    return Response(status_code=204)
