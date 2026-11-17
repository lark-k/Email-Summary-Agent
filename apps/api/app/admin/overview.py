"""Overview: thread and exclusion counts of one local business day, with a 14-day trend.

The day counts equal the daily digest of the same day and scope: each thread with kept
customer mail that day under its current category and priority, threads not classified yet
as `unclassified` with the default priority. Excluded mail is counted per message.
"""

from collections import Counter
from datetime import UTC, date, datetime, timedelta
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.admin.auth import AppSettings, CurrentUser, DbSession
from app.admin.common import (
    GroupInfo,
    days_window,
    get_group,
    kept_customer_mail,
    local_date,
    threads_in_group,
)
from app.digest.content import CategoryCount, ExcludedCounts
from app.digest.daily import PRIORITY_ORDER
from app.digest.periods import business_date
from app.learning.catalog import official_categories
from app.models import Classification, Exclusion, MailGroup, Message
from app.models.category import UNCLASSIFIED_CODE
from app.models.enums import ExclusionKind, Priority
from app.pipeline.priority import DEFAULT_PRIORITY

TREND_DAYS = 14


class PriorityCount(BaseModel):
    priority: Priority
    count: int


class TrendPoint(BaseModel):
    date: date
    total: int
    high: int
    medium: int
    low: int
    excluded: int


class Overview(BaseModel):
    date: date
    timezone: str
    group: GroupInfo | None
    total: int
    # Every category in sort order and every priority high first, including zeros.
    categories: list[CategoryCount]
    priorities: list[PriorityCount]
    excluded: ExcludedCounts
    # The 14 days ending on `date`, oldest first.
    trend: list[TrendPoint]


def build_overview(
    session: Session, day: date, *, tz: ZoneInfo, group: MailGroup | None = None
) -> Overview:
    first = day - timedelta(days=TREND_DAYS - 1)
    start, end = days_window(first, day, tz)
    categories = official_categories(session)
    official_ids = {category.id for category in categories}
    unclassified = next(c.id for c in categories if c.code == UNCLASSIFIED_CODE)

    mail_day = local_date(Message.internal_date, tz).label("day")
    active = select(Message.thread_id, mail_day).where(*kept_customer_mail(start, end)).distinct()
    if group is not None:
        active = active.where(Message.thread_id.in_(threads_in_group(group.id)))
    active_sq = active.subquery()
    placed = select(active_sq.c.day, Classification.category_id, Classification.priority).outerjoin(
        Classification, Classification.thread_id == active_sq.c.thread_id
    )
    by_priority: dict[date, Counter[Priority]] = {}
    by_category: Counter[int] = Counter()
    for mail_date, category_id, priority in session.execute(placed):
        by_priority.setdefault(mail_date, Counter())[priority or DEFAULT_PRIORITY] += 1
        if mail_date == day:
            chosen = category_id or unclassified
            if chosen in official_ids:
                by_category[chosen] += 1

    excluded_query = (
        select(mail_day, Exclusion.kind, func.count())
        .join(Message, Message.id == Exclusion.message_id)
        .where(Message.internal_date >= start, Message.internal_date < end)
        .group_by(mail_day, Exclusion.kind)
    )
    if group is not None:
        excluded_query = excluded_query.where(Message.thread_id.in_(threads_in_group(group.id)))
    excluded: dict[date, Counter[ExclusionKind]] = {}
    for mail_date, kind, n in session.execute(excluded_query):
        excluded.setdefault(mail_date, Counter())[kind] = n

    trend = []
    for offset in range(TREND_DAYS):
        d = first + timedelta(days=offset)
        counts = by_priority.get(d, Counter())
        trend.append(
            TrendPoint(
                date=d,
                total=counts.total(),
                high=counts[Priority.HIGH],
                medium=counts[Priority.MEDIUM],
                low=counts[Priority.LOW],
                excluded=excluded.get(d, Counter()).total(),
            )
        )
    today_priorities = by_priority.get(day, Counter())
    today_excluded = excluded.get(day, Counter())
    return Overview(
        date=day,
        timezone=tz.key,
        group=GroupInfo.model_validate(group) if group else None,
        total=today_priorities.total(),
        categories=[
            CategoryCount(category=c.code, name=c.name, count=by_category[c.id]) for c in categories
        ],
        priorities=[PriorityCount(priority=p, count=today_priorities[p]) for p in PRIORITY_ORDER],
        excluded=ExcludedCounts(
            marketing=today_excluded[ExclusionKind.MARKETING],
            system_notifications=today_excluded[ExclusionKind.SYSTEM_NOTIFICATION],
        ),
        trend=trend,
    )


router = APIRouter(prefix="/api")


@router.get("/overview", response_model=Overview)
def overview(
    user: CurrentUser,
    session: DbSession,
    settings: AppSettings,
    day: Annotated[date | None, Query(alias="date")] = None,
    group_id: Annotated[int | None, Query(ge=1)] = None,
) -> Overview:
    """Counts of `date` (default today in `TIMEZONE`), optionally for one group."""
    tz = settings.tz
    group = get_group(session, group_id) if group_id is not None else None
    return build_overview(session, day or business_date(datetime.now(UTC), tz), tz=tz, group=group)
