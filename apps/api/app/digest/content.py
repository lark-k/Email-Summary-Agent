"""What daily and weekly digests share: the content models and the scoped queries.

The content is language neutral: it carries both summaries and codes that the templates
translate. A thread is in a period when it received kept customer mail in it, judged by
each message's `internal_date`. A thread shows once with every group it reached, even in
a digest scoped to one of them.
"""

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pydantic import AwareDatetime, BaseModel, ConfigDict
from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session, selectinload

from app.learning.catalog import official_categories
from app.models import Category, Customer, Exclusion, MailGroup, Message, MessageGroup, Thread
from app.models.category import UNCLASSIFIED_CODE
from app.models.enums import ExclusionKind, Priority, SenderKind, ThreadStatus
from app.pipeline.priority import DEFAULT_PRIORITY


class ContentModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class GroupRef(ContentModel):
    address: str
    name: str


class DigestItem(ContentModel):
    thread_id: int
    priority: Priority
    category: str
    customer: str | None
    subject: str | None
    summary_en: str | None
    summary_zh: str | None
    status: ThreadStatus
    # Every group the thread reached, by address.
    groups: tuple[GroupRef, ...]
    # Latest kept customer mail in the period the item is listed for.
    last_customer_message_at: AwareDatetime
    # Not classified yet, e.g. after a model service error; listed as unclassified.
    pending: bool = False
    effective_config_id: int | None = None
    effective_config_hash: str | None = None


class CategoryCount(ContentModel):
    category: str
    name: str
    count: int


class ExcludedCounts(ContentModel):
    marketing: int = 0
    system_notifications: int = 0


class ScopeCustomer(ContentModel):
    id: int
    name: str


class ScopeRef(ContentModel):
    """What the digest covers; a null side means all."""

    group: GroupRef | None = None
    category: str | None = None
    # The ruled customer. Null with `unassigned` means threads that have none.
    customer: ScopeCustomer | None = None
    unassigned: bool = False


@dataclass(frozen=True, slots=True)
class DigestScope:
    """The intersection of one group and one category; None on a side means all.

    A thread is in a group's scope when any of its mail reached the group. Pending threads
    count as unclassified. Excluded mail has no category, so only the group narrows its
    counts.
    """

    mail_group_id: int | None = None
    category_id: int | None = None
    # Set together with `unassigned` is rejected by the API. Neither set means every customer.
    customer_id: int | None = None
    unassigned: bool = False


EVERYTHING = DigestScope()


def item_order(item: DigestItem) -> tuple[float, int]:
    """Latest customer mail first, then thread id."""
    return (-item.last_customer_message_at.timestamp(), item.thread_id)


@dataclass(frozen=True, slots=True)
class Placement:
    category: Category
    priority: Priority
    pending: bool


class DigestQuery:
    """Stored threads, summaries and exclusions within one scope; never the mail bodies."""

    def __init__(self, session: Session, scope: DigestScope, access=None) -> None:
        from app.learning.configs import active_config

        current = active_config(session)
        self.active_groups = {g["id"]: g for g in current.snapshot["groups"]} if current else None
        self.session = session
        self.scope = scope
        self.categories = official_categories(session)
        self.by_id = {c.id: c for c in session.scalars(select(Category))}
        self.official_ids = {c.id for c in self.categories}
        self.unclassified = next(c for c in self.by_id.values() if c.code == UNCLASSIFIED_CODE)
        self.group = (
            session.get_one(MailGroup, scope.mail_group_id)
            if scope.mail_group_id is not None
            else None
        )

        if self.group is not None and self.active_groups is not None:
            values = self.active_groups.get(self.group.id)
            if values is not None:
                self.group = MailGroup(**values)
        from app.access import Access

        self.access = access if access is not None else Access.allow_all(self.unclassified.id)

    @property
    def ref(self) -> ScopeRef:
        category = self.scope.category_id
        customer = None
        if self.scope.customer_id is not None:
            row = self.session.get(Customer, self.scope.customer_id)
            if row is not None:
                customer = ScopeCustomer(id=row.id, name=row.name)
        return ScopeRef(
            group=GroupRef(address=self.group.address, name=self.group.name)
            if self.group
            else None,
            category=self.by_id[category].code if category is not None else None,
            customer=customer,
            unassigned=self.scope.unassigned,
        )

    def in_group(self, query: Select) -> Select:
        """Narrow a query over `message` to the scope's group and customer, when set."""
        if self.group is not None:
            reached = (
                select(Message.thread_id)
                .join(MessageGroup, MessageGroup.message_id == Message.id)
                .where(MessageGroup.mail_group_id == self.group.id)
            )
            query = query.where(Message.thread_id.in_(reached))
        if self.scope.unassigned:
            owned = select(Thread.id).where(Thread.customer_id.is_(None))
            query = query.where(Message.thread_id.in_(owned))
        elif self.scope.customer_id is not None:
            owned = select(Thread.id).where(Thread.customer_id == self.scope.customer_id)
            query = query.where(Message.thread_id.in_(owned))
        from app.access import limit_thread_messages

        return limit_thread_messages(query, self.access)

    def customer_mail(self, start: datetime, end: datetime) -> dict[int, datetime]:
        """Thread id -> latest kept customer mail in `[start, end)`."""
        query = select(Message.thread_id, func.max(Message.internal_date)).where(
            Message.internal_date >= start,
            Message.internal_date < end,
            Message.thread_id.is_not(None),
            Message.sender_kind == SenderKind.CUSTOMER,
            ~Message.exclusion.has(),
        )
        query = self.in_group(query).group_by(Message.thread_id)
        return {thread_id: last for thread_id, last in self.session.execute(query)}

    def threads(self, ids: Collection[int]) -> list[Thread]:
        return list(
            self.session.scalars(
                select(Thread)
                .where(Thread.id.in_(ids))
                .options(
                    selectinload(Thread.classification),
                    selectinload(Thread.messages).selectinload(Message.exclusion),
                    selectinload(Thread.messages)
                    .selectinload(Message.group_links)
                    .selectinload(MessageGroup.mail_group),
                )
            )
        )

    def place(self, thread: Thread) -> Placement | None:
        """Category and priority of a thread, or None when its category is out of scope."""
        row = thread.classification
        category_id = row.category_id if row is not None else None
        pending = category_id is None
        if category_id is not None and category_id not in self.official_ids:
            return None
        category = self.unclassified if category_id is None else self.by_id[category_id]
        if self.scope.category_id is not None and category.id != self.scope.category_id:
            return None
        priority = (row.priority if row is not None else None) or DEFAULT_PRIORITY
        return Placement(category, priority, pending)

    def item(
        self, thread: Thread, placement: Placement, last: datetime, start: datetime | None = None
    ) -> DigestItem:
        """`last` is the latest customer mail listed; the sender is taken from `[start, last]`."""
        row = thread.classification
        return DigestItem(
            thread_id=thread.id,
            priority=placement.priority,
            category=placement.category.code,
            customer=(row.customer if row else None) or _sender(thread.messages, start, last),
            subject=thread.subject,
            summary_en=row.summary_en if row else None,
            summary_zh=row.summary_zh if row else None,
            status=thread.status,
            groups=_groups(thread, self.active_groups),
            effective_config_id=row.effective_config_id if row else None,
            effective_config_hash=row.effective_config_hash if row else None,
            last_customer_message_at=last,
            pending=placement.pending,
        )

    def category_counts(self, counts: dict[int, int]) -> tuple[CategoryCount, ...]:
        """Every category in sort order, including those without threads."""
        return tuple(
            CategoryCount(category=c.code, name=c.name, count=counts.get(c.id, 0))
            for c in self.categories
        )

    def excluded(self, start: datetime, end: datetime) -> ExcludedCounts:
        query = (
            select(Exclusion.kind, func.count())
            .join(Message, Message.id == Exclusion.message_id)
            .where(Message.internal_date >= start, Message.internal_date < end)
        )
        query = self.in_group(query).group_by(Exclusion.kind)
        found: dict[ExclusionKind, int] = {kind: n for kind, n in self.session.execute(query)}
        return ExcludedCounts(
            marketing=found.get(ExclusionKind.MARKETING, 0),
            system_notifications=found.get(ExclusionKind.SYSTEM_NOTIFICATION, 0),
        )


def _sender(messages: Iterable[Message], start: datetime | None, last: datetime) -> str | None:
    """The sender of the latest kept customer mail in `[start, last]`."""
    senders = [
        m
        for m in messages
        if m.sender_kind == SenderKind.CUSTOMER
        and m.exclusion is None
        and (start is None or start <= m.internal_date)
        and m.internal_date <= last
    ]
    if not senders:
        return None
    latest = max(senders, key=lambda m: (m.internal_date, m.id))
    return latest.from_name or latest.from_address


def _groups(
    thread: Thread, active: dict[int, dict[str, Any]] | None = None
) -> tuple[GroupRef, ...]:
    groups: dict[str, MailGroup] = {
        link.mail_group.address: link.mail_group for m in thread.messages for link in m.group_links
    }
    if active is not None:
        fixed = {g.id: MailGroup(**active[g.id]) if g.id in active else g for g in groups.values()}
        groups = {g.address: g for g in fixed.values()}
    return tuple(GroupRef(address=a, name=groups[a].name) for a in sorted(groups))
