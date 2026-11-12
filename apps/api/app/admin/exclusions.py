"""Excluded mail: list ads and system notifications, restore them or allow-list the sender.

The list counts like the overview: by each message's local business date, and in a group
when its thread reached the group. Restoring deletes the exclusion and cleans the mail; the
thread is classified on the next run when the mail is newer than its classification.
Allow-listing adds a stored allow entry for
the sender or their domain, which also keeps their future mail, and restores the ads from
them that the rules excluded; it does not apply to system notifications.
"""

from datetime import date, datetime
from typing import Annotated, Literal

import structlog
from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.admin.auth import AdminUser, AppSettings, CurrentUser, DbSession
from app.admin.common import (
    GroupInfo,
    Page,
    PageQuery,
    count_rows,
    get_group,
    local_days,
    message_groups,
    threads_in_group,
)
from app.core.config import Settings
from app.core.console_settings import load_company_domains
from app.core.errors import AppError, ErrorCode
from app.learning.isolation import lock_confirmation_changes
from app.models import Exclusion, FilterEntry, Message, MessageGroup
from app.models.enums import ExclusionKind, FilterAction, FilterTarget, ResultSource
from app.pipeline.cleaning import load_cleaning_rules
from app.pipeline.filters import restore_messages
from app.pipeline.threads import domain_of

logger = structlog.get_logger(__name__)


class ExcludedMessageInfo(BaseModel):
    id: int
    thread_id: int | None
    subject: str | None
    from_address: str | None
    from_name: str | None
    internal_date: datetime
    groups: list[GroupInfo]


class ExclusionItem(BaseModel):
    id: int
    kind: ExclusionKind
    # A `FilterRule` code and what it matched, e.g. `blocked_domain` / `domain: ads.example`.
    rule: str
    detail: str | None
    source: ResultSource
    created_at: datetime
    message: ExcludedMessageInfo


class FilterEntryInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    action: FilterAction
    target: FilterTarget
    value: str
    created_at: datetime


class AllowRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: Literal[FilterTarget.SENDER, FilterTarget.DOMAIN]


class RestoreResult(BaseModel):
    # Messages kept after all, and their threads.
    message_ids: list[int]
    thread_ids: list[int]


class AllowResult(RestoreResult):
    entry: FilterEntryInfo
    # False when the entry was already stored.
    created: bool


def _item(exclusion: Exclusion) -> ExclusionItem:
    m = exclusion.message
    return ExclusionItem(
        id=exclusion.id,
        kind=exclusion.kind,
        rule=exclusion.rule,
        detail=exclusion.detail,
        source=exclusion.source,
        created_at=exclusion.created_at,
        message=ExcludedMessageInfo(
            id=m.id,
            thread_id=m.thread_id,
            subject=m.subject,
            from_address=m.from_address,
            from_name=m.from_name,
            internal_date=m.internal_date,
            groups=message_groups([m]),
        ),
    )


def _get(session: Session, exclusion_id: int) -> Exclusion:
    lock_confirmation_changes(session)
    found = session.get(
        Exclusion, exclusion_id, with_for_update=True, options=[selectinload(Exclusion.message)]
    )
    if found is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    return found


def _conflict(code: str) -> AppError:
    return AppError(ErrorCode.CONFLICT, 409, [{"code": code}])


def _restore(session: Session, exclusions: list[Exclusion], settings: Settings) -> RestoreResult:
    thread_ids = sorted(
        {e.message.thread_id for e in exclusions if e.message.thread_id is not None}
    )
    message_ids = restore_messages(
        session,
        exclusions,
        company_domains=load_company_domains(session, settings.company_domains),
        cleaning=load_cleaning_rules(settings.cleaning_rules_file),
    )
    return RestoreResult(message_ids=sorted(message_ids), thread_ids=thread_ids)


def _from_entry(target: FilterTarget, value: str) -> ColumnElement[bool]:
    """Messages an allow entry covers; a domain covers its subdomains, as the filters do."""
    if target == FilterTarget.SENDER:
        return Message.from_address == value
    domain = func.split_part(Message.from_address, "@", 2)
    return or_(domain == value, domain.endswith("." + value, autoescape=True))


router = APIRouter(prefix="/api")


@router.get("/exclusions", response_model=Page[ExclusionItem])
def exclusions(
    user: CurrentUser,
    session: DbSession,
    settings: AppSettings,
    paging: PageQuery,
    kind: ExclusionKind | None = None,
    group_id: Annotated[int | None, Query(ge=1)] = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> Page[ExclusionItem]:
    """Excluded mail, latest first; dates are local business dates, both included."""
    query = select(Exclusion).join(Message, Message.id == Exclusion.message_id)
    if kind is not None:
        query = query.where(Exclusion.kind == kind)
    if group_id is not None:
        group = get_group(session, group_id)
        query = query.where(Message.thread_id.in_(threads_in_group(group.id)))
    start, end = local_days(date_from, date_to, settings.tz)
    if start is not None:
        query = query.where(Message.internal_date >= start)
    if end is not None:
        query = query.where(Message.internal_date < end)
    rows = session.scalars(
        paging.apply(query.order_by(Message.internal_date.desc(), Exclusion.id.desc())).options(
            selectinload(Exclusion.message)
            .selectinload(Message.group_links)
            .selectinload(MessageGroup.mail_group)
        )
    ).all()
    return paging.wrap([_item(e) for e in rows], count_rows(session, query))


@router.post("/exclusions/{exclusion_id}/restore", response_model=RestoreResult)
def restore(
    exclusion_id: int, user: AdminUser, session: DbSession, settings: AppSettings
) -> RestoreResult:
    exclusion = _get(session, exclusion_id)
    kind, rule = exclusion.kind, exclusion.rule
    result = _restore(session, [exclusion], settings)
    session.commit()
    logger.info(
        "exclusion_restored",
        user_id=user.id,
        message_ids=result.message_ids,
        kind=kind.value,
        rule=rule,
    )
    return result


@router.post("/exclusions/{exclusion_id}/allow", response_model=AllowResult)
def allow(
    exclusion_id: int,
    body: AllowRequest,
    user: AdminUser,
    session: DbSession,
    settings: AppSettings,
) -> AllowResult:
    """Allow-list the sender (`target: sender`) or their domain (`target: domain`)."""
    exclusion = _get(session, exclusion_id)
    if exclusion.kind != ExclusionKind.MARKETING:
        raise _conflict("not_marketing")
    sender = (exclusion.message.from_address or "").strip().lower()
    value = sender if body.target == FilterTarget.SENDER else domain_of(sender)
    if not value:
        raise _conflict("no_sender")

    entry = session.scalar(
        select(FilterEntry).where(
            FilterEntry.action == FilterAction.ALLOW,
            FilterEntry.target == body.target,
            FilterEntry.value == value,
        )
    )
    created = entry is None
    if entry is None:
        entry = FilterEntry(
            action=FilterAction.ALLOW, target=body.target, value=value, created_by_id=user.id
        )
        session.add(entry)
        session.flush()
    covered = {exclusion.id: exclusion}
    for other in session.scalars(
        select(Exclusion)
        .join(Message, Message.id == Exclusion.message_id)
        .where(
            Exclusion.kind == ExclusionKind.MARKETING,
            Exclusion.source != ResultSource.ANNOTATION_OVERRIDE,
            _from_entry(body.target, value),
        )
        .options(selectinload(Exclusion.message))
        .with_for_update(of=Exclusion)
    ):
        covered.setdefault(other.id, other)
    result = _restore(session, list(covered.values()), settings)
    session.commit()
    logger.info(
        "sender_allowed",
        user_id=user.id,
        entry_id=entry.id,
        target=body.target.value,
        created=created,
        message_ids=result.message_ids,
    )
    return AllowResult(
        **result.model_dump(), entry=FilterEntryInfo.model_validate(entry), created=created
    )
