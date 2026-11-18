"""Weekly digest content: thread counts per category against the week before, and the
high-priority threads still waiting for a reply.

Built from stored threads and summaries only; mail bodies are never read again. The
unreplied list covers every thread with kept customer mail up to the end of the week whose
status is still unreplied when the digest is built, so older threads are not forgotten.
"""

from collections import defaultdict
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.digest.content import (
    EVERYTHING,
    ContentModel,
    DigestItem,
    DigestQuery,
    DigestScope,
    ExcludedCounts,
    ScopeRef,
    item_order,
)
from app.digest.periods import weekly_window
from app.models import Classification, Message, Thread
from app.models.enums import Priority, SenderKind
from app.pipeline.thread_status import UNREPLIED


class CategoryTrend(ContentModel):
    category: str
    name: str
    count: int
    # Threads of the same category in the week before.
    previous: int

    @property
    def change(self) -> int:
        return self.count - self.previous


class WeeklyDigestContent(ContentModel):
    # Monday and Sunday of the week, local dates.
    week_start: date
    week_end: date
    timezone: str
    period_start: AwareDatetime
    period_end: AwareDatetime
    scope: ScopeRef = ScopeRef()
    # Every category in sort order, including those without threads in either week.
    category_counts: tuple[CategoryTrend, ...]
    total: int
    previous_total: int
    excluded: ExcludedCounts
    # Latest customer mail first, then thread id.
    unreplied_high: tuple[DigestItem, ...]
    # Mail of earlier weeks synced after their digest was finalized; not in `total`.
    late: tuple[DigestItem, ...] = ()

    @property
    def is_empty(self) -> bool:
        return self.total == 0 and not self.unreplied_high and not self.late


def build_weekly_digest(
    session: Session,
    week_start: date,
    *,
    tz: ZoneInfo,
    scope: DigestScope = EVERYTHING,
    access=None,
) -> WeeklyDigestContent:
    start, end = weekly_window(week_start, tz)
    query = DigestQuery(session, scope, access)
    counts = _counts(query, start, end)
    previous = _counts(query, *weekly_window(week_start - timedelta(days=7), tz))
    return WeeklyDigestContent(
        week_start=week_start,
        week_end=week_start + timedelta(days=6),
        timezone=tz.key,
        period_start=start,
        period_end=end,
        scope=query.ref,
        category_counts=tuple(
            CategoryTrend(
                category=c.code,
                name=c.name,
                count=counts.get(c.id, 0),
                previous=previous.get(c.id, 0),
            )
            for c in query.categories
        ),
        total=sum(counts.values()),
        previous_total=sum(previous.values()),
        excluded=query.excluded(start, end),
        unreplied_high=_unreplied_high(query, end),
    )


def _counts(query: DigestQuery, start: datetime, end: datetime) -> dict[int, int]:
    """Category id -> threads with kept customer mail in `[start, end)`."""
    counts: dict[int, int] = defaultdict(int)
    for thread in query.threads(query.customer_mail(start, end)):
        placement = query.place(thread)
        if placement is not None:
            counts[placement.category.id] += 1
    return counts


def _unreplied_high(query: DigestQuery, end: datetime) -> tuple[DigestItem, ...]:
    waiting = (
        select(Message.thread_id, func.max(Message.internal_date))
        .join(Thread, Thread.id == Message.thread_id)
        .join(Classification, Classification.thread_id == Message.thread_id)
        .where(
            Message.internal_date < end,
            Message.sender_kind == SenderKind.CUSTOMER,
            ~Message.exclusion.has(),
            Thread.status.in_(UNREPLIED),
            Classification.priority == Priority.HIGH,
        )
    )
    waiting = query.in_group(waiting).group_by(Message.thread_id)
    latest: dict[int, datetime] = {t: last for t, last in query.session.execute(waiting)}
    items = []
    for thread in query.threads(latest):
        placement = query.place(thread)
        if placement is not None:
            items.append(query.item(thread, placement, latest[thread.id]))
    return tuple(sorted(items, key=item_order))
