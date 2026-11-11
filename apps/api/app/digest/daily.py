"""Daily digest content: the threads with customer mail on one local business day.

A thread is in the digest of every day it received kept customer mail, so regenerating a
past day gives the same threads. Sections go high, medium, low; categories follow their
sort order; inside a category the thread with the latest customer mail of the day comes
first, ties broken by thread id.
"""

from collections import defaultdict
from datetime import date
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime
from sqlalchemy.orm import Session

from app.digest.content import (
    EVERYTHING,
    CategoryCount,
    ContentModel,
    DigestItem,
    DigestQuery,
    DigestScope,
    ExcludedCounts,
    ScopeRef,
    item_order,
)
from app.digest.periods import daily_window
from app.models.enums import CategoryCode, Priority

PRIORITY_ORDER = (Priority.HIGH, Priority.MEDIUM, Priority.LOW)


class CategorySection(ContentModel):
    category: CategoryCode
    name: str
    items: tuple[DigestItem, ...]


class PrioritySection(ContentModel):
    priority: Priority
    categories: tuple[CategorySection, ...]


class DailyDigestContent(ContentModel):
    business_date: date
    timezone: str
    period_start: AwareDatetime
    period_end: AwareDatetime
    scope: ScopeRef = ScopeRef()
    # Non-empty priorities only, high first.
    sections: tuple[PrioritySection, ...]
    # Every category in sort order, including those without threads.
    category_counts: tuple[CategoryCount, ...]
    excluded: ExcludedCounts
    total: int
    # Mail of earlier days synced after their digest was finalized; not in `total`.
    late: tuple[DigestItem, ...] = ()

    @property
    def items(self) -> list[DigestItem]:
        return [i for s in self.sections for c in s.categories for i in c.items]

    @property
    def is_empty(self) -> bool:
        return self.total == 0 and not self.late


def build_daily_digest(
    session: Session, day: date, *, tz: ZoneInfo, scope: DigestScope = EVERYTHING
) -> DailyDigestContent:
    start, end = daily_window(day, tz)
    query = DigestQuery(session, scope)
    latest = query.customer_mail(start, end)

    buckets: dict[tuple[Priority, int], list[DigestItem]] = defaultdict(list)
    for thread in query.threads(latest):
        placement = query.place(thread)
        if placement is not None:
            item = query.item(thread, placement, latest[thread.id], start)
            buckets[(placement.priority, placement.category.id)].append(item)

    sections = []
    for priority in PRIORITY_ORDER:
        parts = []
        for category in query.categories:
            items = buckets.get((priority, category.id))
            if items:
                parts.append(
                    CategorySection(
                        category=CategoryCode(category.code),
                        name=category.name,
                        items=tuple(sorted(items, key=item_order)),
                    )
                )
        if parts:
            sections.append(PrioritySection(priority=priority, categories=tuple(parts)))

    counts: dict[int, int] = defaultdict(int)
    for (_, category_id), items in buckets.items():
        counts[category_id] += len(items)
    return DailyDigestContent(
        business_date=day,
        timezone=tz.key,
        period_start=start,
        period_end=end,
        scope=query.ref,
        sections=tuple(sections),
        category_counts=query.category_counts(counts),
        excluded=query.excluded(start, end),
        total=sum(counts.values()),
    )
