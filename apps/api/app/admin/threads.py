"""Thread list with filters and thread detail, read from the database only.

The list holds threads with kept customer mail, latest customer mail first; threads of
only ads or notifications belong to the excluded list. Category and priority read like the
digests: a thread not classified yet is `unclassified` with the default priority.
"""

from collections.abc import Sequence
from datetime import date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import ColumnElement, false, func, or_, select
from sqlalchemy.orm import Session, load_only, selectinload

from app.admin.auth import AppSettings, CurrentUser, DbSession
from app.admin.common import (
    GroupInfo,
    get_group,
    kept_customer_mail,
    message_groups,
    threads_in_group,
)
from app.core.errors import AppError, ErrorCode
from app.digest.periods import daily_window
from app.models import Category, Classification, Message, MessageGroup, Thread
from app.models.category import UNCLASSIFIED_CODE
from app.models.enums import (
    CategoryCode,
    ExclusionKind,
    Priority,
    ResultSource,
    SenderKind,
    ThreadStatus,
)
from app.pipeline.priority import DEFAULT_PRIORITY

MAX_PAGE_SIZE = 100


class ThreadSummary(BaseModel):
    id: int
    subject: str | None
    # Named by the model, else the sender of the latest kept customer mail.
    customer: str | None
    groups: list[GroupInfo]
    category: CategoryCode
    category_name: str
    priority: Priority
    status: ThreadStatus
    # Not classified yet.
    pending: bool
    needs_review: bool
    confidence: float | None
    summary_en: str | None
    summary_zh: str | None
    last_customer_message_at: datetime | None
    last_message_at: datetime | None
    message_count: int


class ThreadPage(BaseModel):
    items: list[ThreadSummary]
    total: int
    page: int
    page_size: int


class ExclusionInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    kind: ExclusionKind
    rule: str
    detail: str | None
    source: ResultSource


class MessageDetail(BaseModel):
    id: int
    rfc_message_id: str | None
    subject: str | None
    from_address: str | None
    from_name: str | None
    to_addresses: list[str]
    cc_addresses: list[str]
    sender_kind: SenderKind | None
    sent_at: datetime | None
    internal_date: datetime
    # The original text and what cleaning kept; None once retention removed them.
    body_text: str | None
    cleaned_body: str | None
    signature: str | None
    attachment_names: list[str]
    groups: list[GroupInfo]
    exclusion: ExclusionInfo | None


class ClassificationDetail(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    confidence: float | None
    is_marketing: bool | None
    customer: str | None
    ask: str | None
    signals: list[str]
    review_reasons: list[str]
    source: ResultSource
    locked_fields: list[str]
    effective_config_id: int | None
    examples_used: list[dict[str, Any]]
    updated_at: datetime


class ThreadDetail(ThreadSummary):
    claimed_at: datetime | None
    first_message_at: datetime | None
    # The stored model output; None until the thread is classified.
    classification: ClassificationDetail | None
    # Oldest first, excluded mail included.
    messages: list[MessageDetail]


def _customer(thread: Thread) -> str | None:
    if thread.classification is not None and thread.classification.customer:
        return thread.classification.customer
    kept = [
        m for m in thread.messages if m.sender_kind == SenderKind.CUSTOMER and m.exclusion is None
    ]
    if not kept:
        return None
    latest = max(kept, key=lambda m: (m.internal_date, m.id))
    return latest.from_name or latest.from_address


def _summary_fields(thread: Thread, unclassified: Category) -> dict[str, Any]:
    row = thread.classification
    category = (row.category if row is not None else None) or unclassified
    return {
        "id": thread.id,
        "subject": thread.subject,
        "customer": _customer(thread),
        "groups": message_groups(thread.messages),
        "category": CategoryCode(category.code),
        "category_name": category.name,
        "priority": (row.priority if row is not None else None) or DEFAULT_PRIORITY,
        "status": thread.status,
        "pending": row is None or row.category_id is None,
        "needs_review": row.needs_review if row is not None else False,
        "confidence": row.confidence if row is not None else None,
        "summary_en": row.summary_en if row is not None else None,
        "summary_zh": row.summary_zh if row is not None else None,
        "last_customer_message_at": thread.last_customer_message_at,
        "last_message_at": thread.last_message_at,
        "message_count": len(thread.messages),
    }


def _unclassified(session: Session) -> Category:
    return session.scalars(select(Category).where(Category.code == UNCLASSIFIED_CODE)).one()


def _message_options(*columns: Any) -> Any:
    loader = selectinload(Thread.messages)
    if columns:
        loader = loader.options(load_only(*columns))
    return loader.options(
        selectinload(Message.exclusion),
        selectinload(Message.group_links).selectinload(MessageGroup.mail_group),
    )


def list_threads(
    session: Session,
    *,
    conditions: Sequence[ColumnElement[bool]],
    page: int,
    page_size: int,
) -> ThreadPage:
    base = (
        select(Thread.id)
        .outerjoin(Classification, Classification.thread_id == Thread.id)
        .where(Thread.last_customer_message_at.is_not(None), *conditions)
    )
    total = session.scalar(select(func.count()).select_from(base.subquery())) or 0
    threads = session.scalars(
        select(Thread)
        .where(Thread.id.in_(base))
        .order_by(Thread.last_customer_message_at.desc(), Thread.id.desc())
        .limit(page_size)
        .offset((page - 1) * page_size)
        .options(
            selectinload(Thread.classification).selectinload(Classification.category),
            _message_options(
                Message.id,
                Message.thread_id,
                Message.sender_kind,
                Message.internal_date,
                Message.from_name,
                Message.from_address,
            ),
        )
    ).all()
    unclassified = _unclassified(session)
    return ThreadPage(
        items=[ThreadSummary(**_summary_fields(t, unclassified)) for t in threads],
        total=total,
        page=page,
        page_size=page_size,
    )


def thread_detail(session: Session, thread_id: int) -> ThreadDetail:
    thread = session.scalar(
        select(Thread)
        .where(Thread.id == thread_id)
        .options(
            selectinload(Thread.classification).selectinload(Classification.category),
            _message_options(),
        )
    )
    if thread is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    row = thread.classification
    return ThreadDetail(
        **_summary_fields(thread, _unclassified(session)),
        claimed_at=thread.claimed_at,
        first_message_at=thread.first_message_at,
        classification=ClassificationDetail.model_validate(row) if row is not None else None,
        messages=[
            MessageDetail(
                id=m.id,
                rfc_message_id=m.rfc_message_id,
                subject=m.subject,
                from_address=m.from_address,
                from_name=m.from_name,
                to_addresses=m.to_addresses,
                cc_addresses=m.cc_addresses,
                sender_kind=m.sender_kind,
                sent_at=m.sent_at,
                internal_date=m.internal_date,
                body_text=m.body_text,
                cleaned_body=m.cleaned_body,
                signature=m.signature,
                attachment_names=m.attachment_names,
                groups=message_groups([m]),
                exclusion=ExclusionInfo.model_validate(m.exclusion) if m.exclusion else None,
            )
            for m in thread.messages
        ],
    )


router = APIRouter(prefix="/api")


@router.get("/threads", response_model=ThreadPage)
def threads(
    user: CurrentUser,
    session: DbSession,
    settings: AppSettings,
    group_id: Annotated[int | None, Query(ge=1)] = None,
    category: Annotated[list[CategoryCode] | None, Query()] = None,
    priority: Annotated[list[Priority] | None, Query()] = None,
    status: Annotated[list[ThreadStatus] | None, Query()] = None,
    needs_review: bool | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 20,
) -> ThreadPage:
    """Repeat `category`, `priority` or `status` to match any of the values.

    `date_from` and `date_to` are local business dates, both included and each optional:
    threads with kept customer mail on those days, as the overview counts them.
    """
    conditions: list[ColumnElement[bool]] = []
    if group_id is not None:
        conditions.append(Thread.id.in_(threads_in_group(get_group(session, group_id).id)))
    if category:
        ids = list(session.scalars(select(Category.id).where(Category.code.in_(category))))
        match = Classification.category_id.in_(ids)
        if CategoryCode.UNCLASSIFIED in category:
            match = or_(match, Classification.category_id.is_(None))
        conditions.append(match)
    if priority:
        conditions.append(func.coalesce(Classification.priority, DEFAULT_PRIORITY).in_(priority))
    if status:
        conditions.append(Thread.status.in_(status))
    if needs_review is not None:
        conditions.append(func.coalesce(Classification.needs_review, false()) == needs_review)
    if date_from is not None or date_to is not None:
        if date_from is not None and date_to is not None and date_from > date_to:
            raise AppError(
                ErrorCode.VALIDATION_FAILED,
                422,
                [{"field": "query.date_to", "code": "before_date_from"}],
            )
        tz = settings.tz
        start = daily_window(date_from, tz)[0] if date_from is not None else None
        end = daily_window(date_to, tz)[1] if date_to is not None else None
        active = select(Message.thread_id).where(*kept_customer_mail(start, end))
        conditions.append(Thread.id.in_(active))
    return list_threads(session, conditions=conditions, page=page, page_size=page_size)


@router.get("/threads/{thread_id}", response_model=ThreadDetail)
def thread(thread_id: int, user: CurrentUser, session: DbSession) -> ThreadDetail:
    return thread_detail(session, thread_id)
