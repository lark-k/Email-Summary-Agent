"""What daily and weekly digests share: the content models and the scoped queries.

The content is language neutral: it carries both summaries and codes that the templates
translate. A thread is in a period when it received kept customer mail in it, judged by
each message's `internal_date`. A thread shows once with every group it reached, even when
the digest is limited to some of those groups.
"""

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pydantic import AwareDatetime, BaseModel, ConfigDict
from sqlalchemy import Select, false, func, or_, select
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
    # Blank text is stored as null, so the digest omits the ask label.
    ask: str | None = None
    # The assigned customer is a key customer. Unassigned threads are not.
    key_customer: bool = False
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
    """What the digest covers. An empty side means that side is open.

    `group`, `category`, `customer` and `unassigned` stay for a single choice. The lists
    carry every choice. `include_unassigned` is set only for a recipient rule that names
    the unassigned bucket; the console's `unassigned` filter does not set it.
    """

    group: GroupRef | None = None
    category: str | None = None
    # The ruled customer. Null with `unassigned` means threads that have none.
    customer: ScopeCustomer | None = None
    unassigned: bool = False
    groups: tuple[GroupRef, ...] = ()
    categories: tuple[str, ...] = ()
    customers: tuple[ScopeCustomer, ...] = ()
    include_unassigned: bool = False


@dataclass(frozen=True, slots=True)
class DigestScope:
    """Intersection of groups, categories and customers. An empty side means all.

    A thread is in a group's scope when any of its mail reached one of the groups.
    Several ids on one side match if any of them does. Pending threads count as
    unclassified. Excluded mail has no category, so only groups and customers narrow
    its counts. `mail_group_id`, `category_id`, `customer_id` and `unassigned` are the
    single-value form the console filters use. `include_unassigned` selects threads
    with no customer and can be combined with `customer_ids`.
    """

    mail_group_id: int | None = None
    category_id: int | None = None
    # Set together with `unassigned` is rejected by the console. Neither set means every
    # customer, unless the set fields below narrow it.
    customer_id: int | None = None
    unassigned: bool = False
    mail_group_ids: frozenset[int] = frozenset()
    category_ids: frozenset[int] = frozenset()
    customer_ids: frozenset[int] = frozenset()
    include_unassigned: bool = False

    def selected_group_ids(self) -> frozenset[int] | None:
        if self.mail_group_ids:
            return self.mail_group_ids
        if self.mail_group_id is not None:
            return frozenset({self.mail_group_id})
        return None

    def selected_category_ids(self) -> frozenset[int] | None:
        if self.category_ids:
            return self.category_ids
        if self.category_id is not None:
            return frozenset({self.category_id})
        return None

    def selected_customers(self) -> tuple[frozenset[int], bool] | None:
        """None means every customer. Otherwise ids, and whether unassigned threads match."""
        if self.customer_ids or self.include_unassigned:
            return self.customer_ids, self.include_unassigned
        if self.unassigned:
            return frozenset(), True
        if self.customer_id is not None:
            return frozenset({self.customer_id}), False
        return None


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
        self.groups = _groups_in_scope(session, scope, self.active_groups)
        from app.access import Access

        self.access = access if access is not None else Access.allow_all(self.unclassified.id)

    @property
    def ref(self) -> ScopeRef:
        groups = tuple(
            GroupRef(address=group.address, name=group.name) for group in (self.groups or ())
        )
        chosen = self.scope.selected_category_ids()
        categories: tuple[str, ...] = ()
        if chosen is not None:
            ordered = sorted(
                (self.by_id[category_id] for category_id in chosen if category_id in self.by_id),
                key=lambda category: (category.sort_order, category.id),
            )
            categories = tuple(category.code for category in ordered)
        customers: tuple[ScopeCustomer, ...] = ()
        include_unassigned = False
        customer = None
        unassigned = self.scope.unassigned
        if self.scope.customer_ids or self.scope.include_unassigned:
            include_unassigned = self.scope.include_unassigned
            customers = _customers(self.session, self.scope.customer_ids)
            unassigned = include_unassigned and not customers
            if len(customers) == 1 and not include_unassigned:
                customer = customers[0]
        elif self.scope.customer_id is not None:
            row = self.session.get(Customer, self.scope.customer_id)
            if row is not None:
                customer = ScopeCustomer(id=row.id, name=row.name)
        return ScopeRef(
            group=groups[0] if len(groups) == 1 else None,
            groups=groups,
            category=categories[0] if len(categories) == 1 else None,
            categories=categories,
            customer=customer,
            unassigned=unassigned,
            customers=customers,
            include_unassigned=include_unassigned,
        )

    def in_group(self, query: Select) -> Select:
        """Narrow a query over `message` to the scope's groups and customers, when set."""
        if self.groups is not None:
            ids = [group.id for group in self.groups]
            if not ids:
                query = query.where(false())
            else:
                reached = (
                    select(Message.thread_id)
                    .join(MessageGroup, MessageGroup.message_id == Message.id)
                    .where(MessageGroup.mail_group_id.in_(ids))
                )
                query = query.where(Message.thread_id.in_(reached))
        customers = self.scope.selected_customers()
        if customers is not None:
            ids, include_unassigned = customers
            limits = []
            if ids:
                limits.append(Thread.customer_id.in_(ids))
            if include_unassigned:
                limits.append(Thread.customer_id.is_(None))
            owned = select(Thread.id).where(or_(*limits))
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
                    selectinload(Thread.customer),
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
        allowed = self.scope.selected_category_ids()
        if allowed is not None and category.id not in allowed:
            return None
        priority = (row.priority if row is not None else None) or DEFAULT_PRIORITY
        return Placement(category, priority, pending)

    def item(
        self, thread: Thread, placement: Placement, last: datetime, start: datetime | None = None
    ) -> DigestItem:
        """`last` is the latest customer mail listed; the sender is taken from `[start, last]`."""
        row = thread.classification
        ask = row.ask.strip() if row is not None and row.ask else ""
        assigned = thread.customer
        return DigestItem(
            thread_id=thread.id,
            priority=placement.priority,
            category=placement.category.code,
            customer=(row.customer if row else None) or _sender(thread.messages, start, last),
            subject=thread.subject,
            summary_en=row.summary_en if row else None,
            summary_zh=row.summary_zh if row else None,
            ask=ask or None,
            key_customer=assigned is not None and assigned.key_customer,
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


def _groups_in_scope(
    session: Session, scope: DigestScope, active: dict[int, dict[str, Any]] | None
) -> tuple[MailGroup, ...] | None:
    """Selected groups in address order, or None when every group is in scope."""
    ids = scope.selected_group_ids()
    if ids is None:
        return None
    named: list[MailGroup] = []
    for group in session.scalars(select(MailGroup).where(MailGroup.id.in_(ids))):
        if active is not None and group.id in active:
            group = MailGroup(**active[group.id])
        named.append(group)
    return tuple(sorted(named, key=lambda group: group.address))


def _customers(session: Session, ids: frozenset[int]) -> tuple[ScopeCustomer, ...]:
    if not ids:
        return ()
    rows = session.scalars(select(Customer).where(Customer.id.in_(ids))).all()
    return tuple(
        ScopeCustomer(id=row.id, name=row.name)
        for row in sorted(rows, key=lambda row: (row.name_key, row.id))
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
