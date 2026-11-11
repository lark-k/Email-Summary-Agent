"""Daily digest content: the threads with customer mail on one local business day.

A thread is in the digest of every day it received kept customer mail, judged by each
message's `internal_date`, so regenerating a past day gives the same threads. Sections go
high, medium, low; categories follow their sort order; inside a category the thread with
the latest customer mail of the day comes first, ties broken by thread id. The content is
language neutral: it carries both summaries and codes that the templates translate.
"""

from collections import defaultdict
from datetime import date, datetime
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime, BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.digest.periods import daily_window
from app.models import Category, Exclusion, MailGroup, Message, MessageGroup, Thread
from app.models.enums import CategoryCode, ExclusionKind, Priority, SenderKind, ThreadStatus
from app.pipeline.priority import DEFAULT_PRIORITY

PRIORITY_ORDER = (Priority.HIGH, Priority.MEDIUM, Priority.LOW)


class _Content(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class GroupRef(_Content):
    address: str
    name: str


class DigestItem(_Content):
    thread_id: int
    priority: Priority
    category: CategoryCode
    customer: str | None
    subject: str | None
    summary_en: str | None
    summary_zh: str | None
    status: ThreadStatus
    # Every group the thread reached, by address.
    groups: tuple[GroupRef, ...]
    # Latest kept customer mail of the day.
    last_customer_message_at: AwareDatetime
    # Not classified yet, e.g. after a model service error; listed as unclassified.
    pending: bool = False


class CategorySection(_Content):
    category: CategoryCode
    name: str
    items: tuple[DigestItem, ...]


class PrioritySection(_Content):
    priority: Priority
    categories: tuple[CategorySection, ...]


class CategoryCount(_Content):
    category: CategoryCode
    name: str
    count: int


class ExcludedCounts(_Content):
    marketing: int = 0
    system_notifications: int = 0


class DailyDigestContent(_Content):
    business_date: date
    timezone: str
    period_start: AwareDatetime
    period_end: AwareDatetime
    # Non-empty priorities only, high first.
    sections: tuple[PrioritySection, ...]
    # Every category in sort order, including those without threads.
    category_counts: tuple[CategoryCount, ...]
    excluded: ExcludedCounts
    total: int

    @property
    def items(self) -> list[DigestItem]:
        return [i for s in self.sections for c in s.categories for i in c.items]


def build_daily_digest(session: Session, day: date, *, tz: ZoneInfo) -> DailyDigestContent:
    start, end = daily_window(day, tz)
    in_window = (Message.internal_date >= start, Message.internal_date < end)
    latest: dict[int, datetime] = {
        thread_id: last
        for thread_id, last in session.execute(
            select(Message.thread_id, func.max(Message.internal_date))
            .where(
                *in_window,
                Message.thread_id.is_not(None),
                Message.sender_kind == SenderKind.CUSTOMER,
                ~Message.exclusion.has(),
            )
            .group_by(Message.thread_id)
        )
    }
    categories = session.scalars(select(Category).order_by(Category.sort_order)).all()
    by_id = {c.id: c for c in categories}
    unclassified = next(c for c in categories if c.code == CategoryCode.UNCLASSIFIED)
    threads = session.scalars(
        select(Thread)
        .where(Thread.id.in_(latest))
        .options(
            selectinload(Thread.classification),
            selectinload(Thread.messages).selectinload(Message.exclusion),
            selectinload(Thread.messages)
            .selectinload(Message.group_links)
            .selectinload(MessageGroup.mail_group),
        )
    ).all()

    buckets: dict[tuple[Priority, int], list[DigestItem]] = defaultdict(list)
    for thread in threads:
        row = thread.classification
        pending = row is None or row.category_id is None
        category = unclassified if pending else by_id[row.category_id]
        priority = (row.priority if row is not None else None) or DEFAULT_PRIORITY
        item = DigestItem(
            thread_id=thread.id,
            priority=priority,
            category=CategoryCode(category.code),
            customer=_customer(thread, row.customer if row else None, start, end),
            subject=thread.subject,
            summary_en=row.summary_en if row else None,
            summary_zh=row.summary_zh if row else None,
            status=thread.status,
            groups=_groups(thread),
            last_customer_message_at=latest[thread.id],
            pending=pending,
        )
        buckets[(priority, category.id)].append(item)

    sections = []
    for priority in PRIORITY_ORDER:
        parts = []
        for category in categories:
            items = buckets.get((priority, category.id))
            if items:
                items.sort(key=lambda i: (-i.last_customer_message_at.timestamp(), i.thread_id))
                parts.append(
                    CategorySection(
                        category=CategoryCode(category.code), name=category.name, items=tuple(items)
                    )
                )
        if parts:
            sections.append(PrioritySection(priority=priority, categories=tuple(parts)))

    counts: dict[int, int] = defaultdict(int)
    for (_, category_id), items in buckets.items():
        counts[category_id] += len(items)
    excluded: dict[ExclusionKind, int] = dict(
        session.execute(
            select(Exclusion.kind, func.count())
            .join(Message, Message.id == Exclusion.message_id)
            .where(*in_window)
            .group_by(Exclusion.kind)
        ).all()
    )
    return DailyDigestContent(
        business_date=day,
        timezone=tz.key,
        period_start=start,
        period_end=end,
        sections=tuple(sections),
        category_counts=tuple(
            CategoryCount(category=CategoryCode(c.code), name=c.name, count=counts[c.id])
            for c in categories
        ),
        excluded=ExcludedCounts(
            marketing=excluded.get(ExclusionKind.MARKETING, 0),
            system_notifications=excluded.get(ExclusionKind.SYSTEM_NOTIFICATION, 0),
        ),
        total=len(threads),
    )


def _customer(thread: Thread, named: str | None, start: datetime, end: datetime) -> str | None:
    """The model's customer name, else the sender of the day's latest customer mail."""
    if named:
        return named
    senders = [
        m
        for m in thread.messages
        if m.sender_kind == SenderKind.CUSTOMER
        and m.exclusion is None
        and start <= m.internal_date < end
    ]
    if not senders:
        return None
    last = max(senders, key=lambda m: (m.internal_date, m.id))
    return last.from_name or last.from_address


def _groups(thread: Thread) -> tuple[GroupRef, ...]:
    groups: dict[str, MailGroup] = {
        link.mail_group.address: link.mail_group for m in thread.messages for link in m.group_links
    }
    return tuple(GroupRef(address=a, name=groups[a].name) for a in sorted(groups))
