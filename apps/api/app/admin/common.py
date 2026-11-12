"""Shared pieces of the console read APIs: groups, local dates and the kept customer mail.

The counts and filters follow the digests: a thread belongs to a local business day when it
received kept customer mail that day, and to a group when any of its mail reached the group.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Annotated, Any
from zoneinfo import ZoneInfo

from fastapi import Depends, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import ColumnElement, Date, Select, cast, func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.digest.periods import daily_window
from app.models import MailGroup, Message, MessageGroup
from app.models.enums import SenderKind

MAX_PAGE_SIZE = 100


class Page[T](BaseModel):
    items: list[T]
    total: int
    page: int
    page_size: int


@dataclass(frozen=True, slots=True)
class Paging:
    page: Annotated[int, Query(ge=1)] = 1
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 20

    def apply(self, query: Select[Any]) -> Select[Any]:
        return query.limit(self.page_size).offset((self.page - 1) * self.page_size)

    def wrap[T](self, items: list[T], total: int) -> Page[T]:
        return Page[T](items=items, total=total, page=self.page, page_size=self.page_size)


PageQuery = Annotated[Paging, Depends()]


def count_rows(session: Session, query: Select[Any]) -> int:
    return session.scalar(select(func.count()).select_from(query.order_by(None).subquery())) or 0


def local_days(
    first: date | None, last: date | None, tz: ZoneInfo
) -> tuple[datetime | None, datetime | None]:
    """`[first 00:00, last + 1 00:00)` in UTC; a missing date leaves that side open.

    Raises a validation error when `last` comes before `first`.
    """
    if first is not None and last is not None and first > last:
        raise AppError(
            ErrorCode.VALIDATION_FAILED,
            422,
            [{"field": "query.date_to", "code": "before_date_from"}],
        )
    start = daily_window(first, tz)[0] if first is not None else None
    end = daily_window(last, tz)[1] if last is not None else None
    return start, end


class GroupInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    address: str
    name: str


def get_group(session: Session, group_id: int) -> MailGroup:
    group = session.get(MailGroup, group_id)
    if group is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    return group


def local_date(column: ColumnElement[datetime], tz: ZoneInfo) -> ColumnElement[date]:
    """The local business date of a stored UTC timestamp, computed in Postgres."""
    return cast(func.timezone(tz.key, column), Date)


def days_window(first: date, last: date, tz: ZoneInfo) -> tuple[datetime, datetime]:
    """`[first 00:00, last + 1 00:00)` in local time, as UTC."""
    return daily_window(first, tz)[0], daily_window(last, tz)[1]


def kept_customer_mail(start: datetime | None, end: datetime | None) -> list[ColumnElement[bool]]:
    """Conditions on `message` for kept customer mail of a thread in `[start, end)`.

    A None bound leaves that side open.
    """
    conditions = [
        Message.thread_id.is_not(None),
        Message.sender_kind == SenderKind.CUSTOMER,
        ~Message.exclusion.has(),
    ]
    if start is not None:
        conditions.append(Message.internal_date >= start)
    if end is not None:
        conditions.append(Message.internal_date < end)
    return conditions


def threads_in_group(group_id: int) -> Select[tuple[int | None]]:
    """Ids of threads with any mail that reached the group."""
    return (
        select(Message.thread_id)
        .join(MessageGroup, MessageGroup.message_id == Message.id)
        .where(MessageGroup.mail_group_id == group_id)
    )


def message_groups(messages: Iterable[Message]) -> list[GroupInfo]:
    """Every group the messages reached, by address. Needs `group_links` loaded."""
    groups = {link.mail_group.address: link.mail_group for m in messages for link in m.group_links}
    return [GroupInfo.model_validate(groups[a]) for a in sorted(groups)]
