"""Shared pieces of the console APIs: paging, errors, input checks, groups, local dates and
the kept customer mail.

The counts and filters follow the digests: a thread belongs to a local business day when it
received kept customer mail that day, and to a group when any of its mail reached the group.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Annotated, Any
from zoneinfo import ZoneInfo

from fastapi import Depends, Query
from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
)
from pydantic_core import PydanticCustomError
from sqlalchemy import ColumnElement, Date, Select, cast, func, select
from sqlalchemy.orm import Session

from app.admin.auth import normalize_email
from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.digest.periods import daily_window
from app.llm.factory import summary_provider
from app.models import Customer, EffectiveConfig, MailGroup, Message, MessageGroup, Thread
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


def conflict(code: str) -> AppError:
    return AppError(ErrorCode.CONFLICT, 409, [{"code": code}])


def checked_summary_provider(settings: Settings, config: EffectiveConfig) -> str:
    try:
        return summary_provider(settings, config.snapshot)
    except ValueError:
        raise conflict("real_summary_required") from None


def invalid(field: str, code: str) -> AppError:
    return AppError(ErrorCode.VALIDATION_FAILED, 422, [{"field": field, "code": code}])


DOMAIN = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9-]{2,63}")


def clean_domain(value: str) -> str:
    """Lowercase, without a leading `@`; raises `invalid_domain` for anything else."""
    domain = value.strip().lstrip("@").lower()
    if not DOMAIN.fullmatch(domain):
        raise PydanticCustomError("invalid_domain", "not a domain")
    return domain


def clean_email(value: str) -> str:
    """Lowercase and trimmed; raises `invalid_email` for something that is not an address."""
    try:
        email = normalize_email(value)
    except ValueError:
        raise PydanticCustomError("invalid_email", "not an email address") from None
    if not DOMAIN.fullmatch(email.partition("@")[2]):
        raise PydanticCustomError("invalid_email", "not an email address")
    return email


def unique[T](values: Iterable[T]) -> list[T]:
    return list(dict.fromkeys(values))


Email = Annotated[str, Field(max_length=320), AfterValidator(clean_email)]
Domain = Annotated[str, Field(max_length=253), AfterValidator(clean_domain)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


def _not_null(value: object) -> object:
    if value is None:
        raise PydanticCustomError("null_not_allowed", "may be left out but not null")
    return value


# For update fields that may be left out but not cleared, e.g. `Annotated[str | None, NOT_NULL]`.
NOT_NULL = BeforeValidator(_not_null)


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


def get_customer(session: Session, customer_id: int) -> Customer:
    customer = session.get(Customer, customer_id)
    if customer is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    return customer


def reject_customer_clash(customer_id: int | None, unassigned: bool) -> None:
    """A request names one customer or the unassigned bucket, not both."""
    if customer_id is not None and unassigned:
        raise invalid("query.unassigned", "customer_and_unassigned")


def threads_of_key_customers() -> Select[tuple[int]]:
    """Threads assigned to a key customer. Unassigned threads are not included."""
    keys = select(Customer.id).where(Customer.key_customer.is_(True))
    return select(Thread.id).where(Thread.customer_id.in_(keys))


def threads_of_customer(customer_id: int | None, *, unassigned: bool) -> Select[tuple[int]] | None:
    """Thread ids of one customer, of the unassigned bucket, or None when the filter is off."""
    if customer_id is None and not unassigned:
        return None
    query = select(Thread.id)
    if unassigned:
        return query.where(Thread.customer_id.is_(None))
    return query.where(Thread.customer_id == customer_id)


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


def message_groups(
    messages: Iterable[Message], *, allowed: frozenset[int] | None = None
) -> list[GroupInfo]:
    """Every group the messages reached, by address. Needs `group_links` loaded."""
    from sqlalchemy.orm import object_session

    from app.learning.configs import active_config

    groups = {}
    for message in messages:
        for link in message.group_links:
            if allowed is not None and link.mail_group_id not in allowed:
                continue
            groups[link.mail_group.address] = link.mail_group
    first = next(iter(groups.values()), None)
    session = object_session(first) if first is not None else None
    current = active_config(session) if session is not None else None
    active = {g["id"]: g for g in current.snapshot["groups"]} if current else {}
    items = [GroupInfo.model_validate(active.get(g.id, g)) for g in groups.values()]
    return sorted(items, key=lambda g: g.address)
