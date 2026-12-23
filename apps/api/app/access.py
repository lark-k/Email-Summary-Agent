"""What a signed-in user may see. Administrators are not limited.

A viewer sees a thread when any of their scopes matches it. Inside one scope, each
chosen group, category or customer matches on its own, and the three sides must all
match. A side with nothing chosen is not limited. Mail that reached no registered
group stays visible only to administrators.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import and_, exists, false, func, or_, select, true
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.sql.elements import ColumnElement

from app.models import Category, Classification, MailGroup, Message, MessageGroup, Thread
from app.models.category import UNCLASSIFIED_CODE
from app.models.enums import UserRole
from app.models.scope import DepartmentScope
from app.models.user import AppUser


@dataclass(frozen=True, slots=True)
class ScopeGrant:
    """None on a side means that side is open."""

    group_ids: frozenset[int] | None
    category_ids: frozenset[int] | None
    customer_ids: frozenset[int] | None


@dataclass(frozen=True, slots=True)
class Access:
    unrestricted: bool
    grants: tuple[ScopeGrant, ...]
    # Registered groups this viewer may be shown. Empty when they have no scope.
    group_ids: frozenset[int]
    category_ids: frozenset[int] | None
    customer_ids: frozenset[int] | None
    unclassified_id: int

    @classmethod
    def allow_all(cls, unclassified_id: int) -> "Access":
        return cls(True, (), frozenset(), None, None, unclassified_id)


def load_access(session: Session, user: AppUser) -> Access:
    unclassified_id = session.scalar(select(Category.id).where(Category.code == UNCLASSIFIED_CODE))
    assert unclassified_id is not None
    if user.role == UserRole.ADMIN:
        return Access.allow_all(unclassified_id)
    if user.role != UserRole.VIEWER:
        # An old department membership must not expand an annotator's access.
        return Access(False, (), frozenset(), frozenset(), frozenset(), unclassified_id)
    scopes = session.scalars(
        select(DepartmentScope)
        .join(DepartmentScope.members)
        .where(AppUser.id == user.id)
        .options(
            selectinload(DepartmentScope.groups),
            selectinload(DepartmentScope.categories),
            selectinload(DepartmentScope.customers),
        )
    ).all()
    grants = tuple(_grant(scope) for scope in scopes)
    if any(grant.group_ids is None for grant in grants):
        group_ids = frozenset(session.scalars(select(MailGroup.id)))
    else:
        group_ids = frozenset().union(*(grant.group_ids or () for grant in grants))
    category_ids = _union(grant.category_ids for grant in grants)
    customer_ids = _union(grant.customer_ids for grant in grants)
    return Access(False, grants, group_ids, category_ids, customer_ids, unclassified_id)


def _grant(scope: DepartmentScope) -> ScopeGrant:
    return ScopeGrant(
        None if not scope.groups else frozenset(group.id for group in scope.groups),
        None if not scope.categories else frozenset(category.id for category in scope.categories),
        None if not scope.customers else frozenset(customer.id for customer in scope.customers),
    )


def _union(sides: Sequence[frozenset[int] | None]) -> frozenset[int] | None:
    """None when any side is open. An empty set when no scope grants that side."""
    sides = tuple(sides)
    if any(side is None for side in sides):
        return None
    found: set[int] = set()
    for side in sides:
        if side:
            found.update(side)
    return frozenset(found)


def visible_thread_ids(access: Access):
    """A select of thread ids, or None when nothing is hidden."""
    if access.unrestricted:
        return None
    if not access.grants:
        return select(Thread.id).where(false())
    known = exists(
        select(MessageGroup.message_id)
        .join(Message, Message.id == MessageGroup.message_id)
        .where(Message.thread_id == Thread.id)
    )
    category = func.coalesce(Classification.category_id, access.unclassified_id)
    matches = []
    for grant in access.grants:
        limits: list[ColumnElement[bool]] = []
        if grant.group_ids is not None:
            limits.append(
                exists(
                    select(Message.id)
                    .join(MessageGroup, MessageGroup.message_id == Message.id)
                    .where(
                        Message.thread_id == Thread.id,
                        MessageGroup.mail_group_id.in_(grant.group_ids),
                    )
                )
            )
        if grant.category_ids is not None:
            limits.append(category.in_(grant.category_ids))
        if grant.customer_ids is not None:
            limits.append(Thread.customer_id.in_(grant.customer_ids))
        matches.append(and_(*limits) if limits else true())
    return (
        select(Thread.id)
        .outerjoin(Classification, Classification.thread_id == Thread.id)
        .where(or_(*matches), known)
    )


def limit_threads(query, access: Access):
    ids = visible_thread_ids(access)
    if ids is None:
        return query
    return query.where(Thread.id.in_(ids))


def limit_thread_messages(query, access: Access):
    """Keep messages whose thread is visible and that reached an allowed group."""
    if access.unrestricted:
        return query
    ids = visible_thread_ids(access)
    if not access.group_ids:
        return query.where(false())
    reached = exists(
        select(MessageGroup.message_id).where(
            MessageGroup.message_id == Message.id,
            MessageGroup.mail_group_id.in_(access.group_ids),
        )
    )
    return query.where(Message.thread_id.in_(ids), reached)


def can_see_thread(session: Session, thread_id: int, access: Access) -> bool:
    if access.unrestricted:
        return session.get(Thread, thread_id) is not None
    ids = visible_thread_ids(access)
    found = session.scalar(select(Thread.id).where(Thread.id == thread_id, Thread.id.in_(ids)))
    return found is not None


def visible_messages(messages: Sequence[Message], access: Access) -> list[Message]:
    if access.unrestricted:
        return list(messages)
    allowed = access.group_ids
    return [
        message
        for message in messages
        if any(link.mail_group_id in allowed for link in message.group_links)
    ]
