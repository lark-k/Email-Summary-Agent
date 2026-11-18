"""Digests: the console's daily and weekly views, issued digests with their deliveries, resend.

The views are built by the digest builder the emails use, so they list the same threads in
the same order with the same counts. Issued digest records are admin-only and return what
was finalized and sent, unchanged. Resending finalizes a new revision with the current mail
and rule; the worker's `send` job delivers it.
"""

from datetime import UTC, date, datetime
from typing import Annotated, Any
from zoneinfo import ZoneInfo

import structlog
from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.access import load_access
from app.admin.auth import AdminUser, AppSettings, CurrentUser, DbSession
from app.admin.common import (
    Page,
    PageQuery,
    count_rows,
    get_customer,
    get_group,
    invalid,
    local_days,
    reject_customer_clash,
)
from app.core.errors import AppError, ErrorCode
from app.digest.content import DigestScope
from app.digest.daily import DailyDigestContent, build_daily_digest
from app.digest.issue import issue_digests, latest_digest, new_revision
from app.digest.periods import business_date, previous_business_day, previous_week_start
from app.digest.weekly import WeeklyDigestContent, build_weekly_digest
from app.learning.catalog import official_codes
from app.models import Category, Digest, RecipientRule
from app.models.enums import (
    DeliveryStatus,
    DigestLanguage,
    DigestPeriod,
    DigestStatus,
    Priority,
)

logger = structlog.get_logger(__name__)


class RuleRef(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str


class DeliveryInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    recipient: str
    status: DeliveryStatus
    attempts: int
    # Accepted by the provider, not proof of arrival.
    provider_message_id: str | None
    error_code: str | None
    error_detail: str | None
    sent_at: datetime | None
    updated_at: datetime


class DigestIssue(BaseModel):
    id: int
    rule: RuleRef
    period: DigestPeriod
    # First local day covered: the day of a daily digest, the Monday of a weekly one.
    business_date: date
    period_start: datetime
    period_end: datetime
    revision: int
    status: DigestStatus
    language: DigestLanguage
    subject: str | None
    finalized_at: datetime | None
    sent_at: datetime | None
    error_code: str | None
    effective_config_id: int | None
    effective_config_hash: str | None
    deliveries: list[DeliveryInfo]


class DigestIssueDetail(DigestIssue):
    # The rule as it was at finalization, the structured content and the email as sent.
    rule_snapshot: dict[str, Any] | None
    content: dict[str, Any] | None
    body_html: str | None
    body_text: str | None


def _issue(digest: Digest, tz: ZoneInfo) -> dict[str, Any]:
    return {
        "id": digest.id,
        "rule": RuleRef.model_validate(digest.recipient_rule),
        "period": digest.period,
        "business_date": business_date(digest.period_start, tz),
        "period_start": digest.period_start,
        "period_end": digest.period_end,
        "revision": digest.revision,
        "status": digest.status,
        "language": digest.language,
        "subject": digest.subject,
        "finalized_at": digest.finalized_at,
        "sent_at": digest.sent_at,
        "error_code": digest.error_code,
        "effective_config_id": digest.effective_config_id,
        "effective_config_hash": digest.effective_config_hash,
        "deliveries": [
            DeliveryInfo.model_validate(d) for d in sorted(digest.deliveries, key=lambda d: d.id)
        ],
    }


def _scope(
    session: Session,
    group_id: int | None,
    category: str | None,
    customer_id: int | None = None,
    unassigned: bool = False,
) -> DigestScope:
    reject_customer_clash(customer_id, unassigned)
    category_id = None
    if category is not None:
        if category not in official_codes(session):
            found = session.scalar(select(Category.id).where(Category.code == category))
            code = "category_unknown" if found is None else "category_inactive"
            raise invalid("query.category", code)
        category_id = session.scalars(select(Category.id).where(Category.code == category)).one()
    if customer_id is not None:
        get_customer(session, customer_id)
    return DigestScope(
        mail_group_id=get_group(session, group_id).id if group_id is not None else None,
        category_id=category_id,
        customer_id=customer_id,
        unassigned=unassigned,
    )


def _load(session: Session, digest_id: int, *, lock: bool = False) -> Digest:
    digest = session.get(
        Digest,
        digest_id,
        with_for_update=lock,
        options=[selectinload(Digest.recipient_rule), selectinload(Digest.deliveries)],
    )
    if digest is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    return digest


def _conflict(code: str) -> AppError:
    return AppError(ErrorCode.CONFLICT, 409, [{"code": code}])


router = APIRouter(prefix="/api")


@router.get("/digests/daily", response_model=DailyDigestContent)
def daily_view(
    user: CurrentUser,
    session: DbSession,
    settings: AppSettings,
    day: Annotated[date | None, Query(alias="date")] = None,
    group_id: Annotated[int | None, Query(ge=1)] = None,
    category: str | None = None,
    priority: Annotated[list[Priority] | None, Query()] = None,
    customer_id: Annotated[int | None, Query(ge=1)] = None,
    unassigned: bool = False,
) -> DailyDigestContent:
    """The daily digest of `date` (default yesterday), scoped like a recipient rule.

    `priority` only narrows the listed sections; the counts stay those of the scope, as in
    the email.
    """
    tz = settings.tz
    content = build_daily_digest(
        session,
        day or previous_business_day(datetime.now(UTC), tz),
        tz=tz,
        scope=_scope(session, group_id, category, customer_id, unassigned),
        access=load_access(session, user),
    )
    if priority:
        sections = tuple(s for s in content.sections if s.priority in priority)
        content = content.model_copy(update={"sections": sections})
    return content


@router.get("/digests/weekly", response_model=WeeklyDigestContent)
def weekly_view(
    user: CurrentUser,
    session: DbSession,
    settings: AppSettings,
    week: date | None = None,
    group_id: Annotated[int | None, Query(ge=1)] = None,
    category: str | None = None,
    priority: Annotated[list[Priority] | None, Query()] = None,
    customer_id: Annotated[int | None, Query(ge=1)] = None,
    unassigned: bool = False,
) -> WeeklyDigestContent:
    """The weekly digest of the week starting on Monday `week` (default last week).

    `priority` only narrows the unreplied list, as on the daily view; the counts and the
    comparison stay those of the scope, as in the email.
    """
    tz = settings.tz
    week = week or previous_week_start(datetime.now(UTC), tz)
    if week.weekday() != 0:
        raise AppError(
            ErrorCode.VALIDATION_FAILED, 422, [{"field": "query.week", "code": "not_monday"}]
        )
    content = build_weekly_digest(
        session,
        week,
        tz=tz,
        scope=_scope(session, group_id, category, customer_id, unassigned),
        access=load_access(session, user),
    )
    if priority:
        waiting = tuple(i for i in content.unreplied_high if i.priority in priority)
        content = content.model_copy(update={"unreplied_high": waiting})
    return content


@router.get("/digests", response_model=Page[DigestIssue])
def digests(
    user: AdminUser,
    session: DbSession,
    settings: AppSettings,
    paging: PageQuery,
    period: DigestPeriod | None = None,
    rule_id: Annotated[int | None, Query(ge=1)] = None,
    status: Annotated[list[DigestStatus] | None, Query()] = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> Page[DigestIssue]:
    """Issued digests with every delivery, newest period first, latest revision first.

    `date_from` and `date_to` select by the first local day covered, both included.
    """
    query = select(Digest)
    if period is not None:
        query = query.where(Digest.period == period)
    if rule_id is not None:
        query = query.where(Digest.recipient_rule_id == rule_id)
    if status:
        query = query.where(Digest.status.in_(status))
    start, end = local_days(date_from, date_to, settings.tz)
    if start is not None:
        query = query.where(Digest.period_start >= start)
    if end is not None:
        query = query.where(Digest.period_start < end)
    rows = session.scalars(
        paging.apply(
            query.order_by(
                Digest.period_start.desc(), Digest.recipient_rule_id, Digest.revision.desc()
            )
        ).options(selectinload(Digest.recipient_rule), selectinload(Digest.deliveries))
    ).all()
    items = [DigestIssue(**_issue(d, settings.tz)) for d in rows]
    return paging.wrap(items, count_rows(session, query))


@router.get("/digests/{digest_id}", response_model=DigestIssueDetail)
def digest(
    digest_id: int, user: AdminUser, session: DbSession, settings: AppSettings
) -> DigestIssueDetail:
    found = _load(session, digest_id)
    return DigestIssueDetail(
        **_issue(found, settings.tz),
        rule_snapshot=found.rule_snapshot,
        content=found.content,
        body_html=found.body_html,
        body_text=found.body_text,
    )


@router.post("/digests/{digest_id}/resend", response_model=DigestIssue, status_code=202)
def resend(
    digest_id: int, user: AdminUser, session: DbSession, settings: AppSettings
) -> DigestIssue:
    """Finalize the next revision of the period with today's mail and the current rule.

    Only the latest revision can be resent, once it was sent or failed; the worker sends the
    new one within `SEND_INTERVAL_MINUTES`.
    """
    old = _load(session, digest_id, lock=True)
    rule: RecipientRule = old.recipient_rule
    if not rule.enabled or rule.period != old.period:
        raise _conflict("rule_inactive")
    latest = latest_digest(session, rule.id, old.period_start, old.period_end)
    if latest is not old:
        raise _conflict("not_latest_revision")
    if old.status not in (DigestStatus.SENT, DigestStatus.FAILED):
        raise _conflict("digest_in_progress")

    tz = settings.tz
    draft = new_revision(session, old)
    issue_digests(
        session,
        old.period,
        business_date(old.period_start, tz),
        tz=tz,
        console_url=settings.console_base_url,
        now=datetime.now(UTC),
        rule_ids=[rule.id],
        settings=settings,
    )
    from app.learning.audit import record

    record(
        session,
        actor_id=user.id,
        action="digest_resent",
        subject_type="digest",
        subject_id=draft.id,
        before={"digest_id": old.id, "revision": old.revision},
        after={"revision": draft.revision},
    )
    session.commit()
    logger.info(
        "digest_resent",
        user_id=user.id,
        digest_id=draft.id,
        previous_id=old.id,
        revision=draft.revision,
        status=draft.status.value,
    )
    return DigestIssue(**_issue(_load(session, draft.id), tz))
