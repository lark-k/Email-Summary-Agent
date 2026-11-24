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

from app.access import limit_thread_messages, load_access
from app.admin.auth import AppSettings, CurrentUser, DbSession
from app.admin.common import (
    GroupInfo,
    days_window,
    get_customer,
    get_group,
    kept_customer_mail,
    local_date,
    reject_customer_clash,
    threads_in_group,
    threads_of_customer,
    threads_of_key_customers,
)
from app.digest.content import CategoryCount, ExcludedCounts
from app.digest.daily import PRIORITY_ORDER
from app.digest.periods import business_date
from app.learning.catalog import official_categories
from app.models import Classification, Customer, Exclusion, MailGroup, Message, Thread
from app.models.category import UNCLASSIFIED_CODE
from app.models.enums import ExclusionKind, Priority, ThreadStatus
from app.pipeline.priority import DEFAULT_PRIORITY
from app.pipeline.thread_status import UNREPLIED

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


class CustomerTrendPoint(BaseModel):
    date: date
    total: int


class CustomerOverview(BaseModel):
    """Threads of one ruled customer, or of every thread that has none."""

    id: int | None
    name: str | None
    # Threads with kept customer mail on the selected day.
    threads: int
    # How many of those are still unreplied.
    unreplied: int
    # Thread counts for the 14 days ending on the selected day, oldest first.
    trend: list[CustomerTrendPoint]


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
    # One row per customer that had mail in the trend, unassigned last.
    customers: list[CustomerOverview]


def build_overview(
    session: Session,
    day: date,
    *,
    tz: ZoneInfo,
    group: MailGroup | None = None,
    customer: Customer | None = None,
    unassigned: bool = False,
    key_customers: bool = False,
    access=None,
) -> Overview:
    first = day - timedelta(days=TREND_DAYS - 1)
    start, end = days_window(first, day, tz)
    categories = official_categories(session)
    official_ids = {category.id for category in categories}
    unclassified = next(c.id for c in categories if c.code == UNCLASSIFIED_CODE)

    mail_day = local_date(Message.internal_date, tz).label("day")
    active = (
        select(
            Message.thread_id,
            mail_day,
            Thread.customer_id.label("customer_id"),
            Thread.status.label("status"),
        )
        .join(Thread, Thread.id == Message.thread_id)
        .where(*kept_customer_mail(start, end))
        .distinct()
    )
    if group is not None:
        active = active.where(Message.thread_id.in_(threads_in_group(group.id)))
    owned = threads_of_customer(customer.id if customer else None, unassigned=unassigned)
    if owned is not None:
        active = active.where(Message.thread_id.in_(owned))
    if key_customers:
        active = active.where(Message.thread_id.in_(threads_of_key_customers()))
    if access is not None:
        active = limit_thread_messages(active, access)
    active_sq = active.subquery()
    placed = select(
        active_sq.c.day,
        Classification.category_id,
        Classification.priority,
        active_sq.c.customer_id,
        active_sq.c.status,
    ).outerjoin(Classification, Classification.thread_id == active_sq.c.thread_id)
    by_priority: dict[date, Counter[Priority]] = {}
    by_category: Counter[int] = Counter()
    by_customer_day: dict[int | None, Counter[date]] = {}
    unreplied: Counter[int | None] = Counter()
    for mail_date, category_id, priority, customer_id, status in session.execute(placed):
        by_priority.setdefault(mail_date, Counter())[priority or DEFAULT_PRIORITY] += 1
        by_customer_day.setdefault(customer_id, Counter())[mail_date] += 1
        if mail_date == day:
            chosen = category_id or unclassified
            if chosen in official_ids:
                by_category[chosen] += 1
            if ThreadStatus(status) in UNREPLIED:
                unreplied[customer_id] += 1

    excluded_query = (
        select(mail_day, Exclusion.kind, func.count())
        .join(Message, Message.id == Exclusion.message_id)
        .where(Message.internal_date >= start, Message.internal_date < end)
        .group_by(mail_day, Exclusion.kind)
    )
    if group is not None:
        excluded_query = excluded_query.where(Message.thread_id.in_(threads_in_group(group.id)))
    if owned is not None:
        excluded_query = excluded_query.where(Message.thread_id.in_(owned))
    if key_customers:
        excluded_query = excluded_query.where(Message.thread_id.in_(threads_of_key_customers()))
    if access is not None:
        excluded_query = limit_thread_messages(excluded_query, access)
    excluded: dict[date, Counter[ExclusionKind]] = {}
    for mail_date, kind, n in session.execute(excluded_query):
        excluded.setdefault(mail_date, Counter())[kind] = n

    trend = []
    customer_trends: dict[int | None, list[CustomerTrendPoint]] = {}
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
        for customer_id, days in by_customer_day.items():
            customer_trends.setdefault(customer_id, []).append(
                CustomerTrendPoint(date=d, total=days[d])
            )
    if customer is not None and customer.id not in by_customer_day:
        by_customer_day[customer.id] = Counter()
        customer_trends[customer.id] = [
            CustomerTrendPoint(date=first + timedelta(days=offset), total=0)
            for offset in range(TREND_DAYS)
        ]
    if unassigned and None not in by_customer_day:
        by_customer_day[None] = Counter()
        customer_trends[None] = [
            CustomerTrendPoint(date=first + timedelta(days=offset), total=0)
            for offset in range(TREND_DAYS)
        ]
    names = _customer_names(session, [cid for cid in by_customer_day if cid is not None])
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
        customers=_customer_rows(by_customer_day, unreplied, customer_trends, names, day),
    )


def _customer_names(session: Session, ids: list[int]) -> dict[int, tuple[str, str]]:
    if not ids:
        return {}
    rows = session.execute(
        select(Customer.id, Customer.name, Customer.name_key).where(Customer.id.in_(ids))
    )
    return {customer_id: (name, key) for customer_id, name, key in rows}


def _customer_rows(
    by_day: dict[int | None, Counter[date]],
    unreplied: Counter[int | None],
    trends: dict[int | None, list[CustomerTrendPoint]],
    names: dict[int, tuple[str, str]],
    day: date,
) -> list[CustomerOverview]:
    def order(customer_id: int | None) -> tuple[int, str]:
        if customer_id is None:
            return (1, "")
        return (0, names[customer_id][1])

    rows = []
    for customer_id in sorted(by_day, key=order):
        name = None if customer_id is None else names[customer_id][0]
        rows.append(
            CustomerOverview(
                id=customer_id,
                name=name,
                threads=by_day[customer_id][day],
                unreplied=unreplied[customer_id],
                trend=trends[customer_id],
            )
        )
    return rows


router = APIRouter(prefix="/api")


@router.get("/overview", response_model=Overview)
def overview(
    user: CurrentUser,
    session: DbSession,
    settings: AppSettings,
    day: Annotated[date | None, Query(alias="date")] = None,
    group_id: Annotated[int | None, Query(ge=1)] = None,
    customer_id: Annotated[int | None, Query(ge=1)] = None,
    unassigned: bool = False,
    key_customers: bool = False,
) -> Overview:
    """Counts of `date` (default today in `TIMEZONE`), optionally for one group or customer.

    `key_customers` keeps only threads assigned to a key customer.
    """
    reject_customer_clash(customer_id, unassigned)
    tz = settings.tz
    group = get_group(session, group_id) if group_id is not None else None
    customer = get_customer(session, customer_id) if customer_id is not None else None
    return build_overview(
        session,
        day or business_date(datetime.now(UTC), tz),
        tz=tz,
        group=group,
        customer=customer,
        unassigned=unassigned,
        key_customers=key_customers,
        access=load_access(session, user),
    )
