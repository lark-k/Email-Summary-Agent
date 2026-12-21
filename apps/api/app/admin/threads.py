"""Thread list with filters and thread detail, read from the database only.

The list holds threads with kept customer mail, latest customer mail first; threads of
only ads or notifications belong to the excluded list. Category and priority read like the
digests: a thread not classified yet is `unclassified` with the default priority.
"""

from collections.abc import Sequence
from datetime import date, datetime
from enum import StrEnum
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import ColumnElement, case, exists, func, or_, select
from sqlalchemy.orm import Session, load_only, selectinload

from app.access import Access, can_see_thread, limit_threads, load_access, visible_messages
from app.admin.auth import AdminUser, AppSettings, CurrentUser, DbSession
from app.admin.common import (
    GroupInfo,
    Page,
    PageQuery,
    Paging,
    count_rows,
    get_customer,
    get_group,
    invalid,
    kept_customer_mail,
    local_days,
    message_groups,
    reject_customer_clash,
    threads_in_group,
    threads_of_customer,
    threads_of_key_customers,
)
from app.admin.review_rules import QueueReason, QueueView, ReviewSet
from app.core.errors import AppError, ErrorCode
from app.learning.catalog import official_codes
from app.models import (
    Category,
    Classification,
    Customer,
    LicenseDecision,
    Message,
    MessageGroup,
    Thread,
)
from app.models.category import UNCLASSIFIED_CODE
from app.models.enums import (
    AssignmentSource,
    ExclusionKind,
    Priority,
    ResultSource,
    SenderKind,
    ThreadStatus,
)
from app.pipeline.dispatch import AgentStatus
from app.pipeline.priority import DEFAULT_PRIORITY
from app.pipeline.workflow_config import Intent

LicenseStatus = Literal["not_dispatched", "review", "pending", "failed", "dispatched"]


class LicenseInfo(BaseModel):
    intent: Intent | None
    status: LicenseStatus
    message_id: int
    effective_config_id: int
    task_id: int | None = None
    agent: AgentStatus | None = None
    retrying: bool = False
    provider: str | None = None
    model: str | None = None
    reasons: list[str]
    scores: dict[str, float] | None = None
    pairs: dict[str, float] | None = None
    specialists: dict[str, float] | None = None
    reviewed: bool = False


class PlatformInfo(BaseModel):
    provider: str
    model: str
    fit: float
    automatic: bool
    reasons: list[str]
    coordinated: bool = False
    original_code: str | None = None


class ThreadSort(StrEnum):
    LAST_CUSTOMER_MESSAGE = "last_customer_message_at"
    PRIORITY = "priority"
    CONFIDENCE = "confidence"


class SortOrder(StrEnum):
    ASC = "asc"
    DESC = "desc"


_effective_priority = func.coalesce(Classification.priority, DEFAULT_PRIORITY)
# Low < medium < high, so descending puts high first.
_PRIORITY_RANK = case(
    (_effective_priority == Priority.HIGH, 3),
    (_effective_priority == Priority.MEDIUM, 2),
    else_=1,
)
LATEST_FIRST: tuple[ColumnElement[Any], ...] = (
    Thread.last_customer_message_at.desc(),
    Thread.id.desc(),
)


def thread_order(sort: ThreadSort, order: SortOrder) -> tuple[ColumnElement[Any], ...]:
    """Threads without a confidence come last either way; ties keep the latest mail first."""
    if sort == ThreadSort.LAST_CUSTOMER_MESSAGE:
        if order == SortOrder.ASC:
            return (Thread.last_customer_message_at.asc(), Thread.id.asc())
        return LATEST_FIRST
    key: ColumnElement[Any] = (
        _PRIORITY_RANK if sort == ThreadSort.PRIORITY else Classification.confidence
    )
    first = key.asc() if order == SortOrder.ASC else key.desc()
    return (first.nulls_last(), *LATEST_FIRST)


class CustomerRef(BaseModel):
    id: int
    name: str


class ThreadAssignment(BaseModel):
    """The ruled customer. `customer` is null when the thread is unassigned."""

    customer: CustomerRef | None
    source: AssignmentSource | None
    # Rules named more than one customer. The thread stays unassigned.
    conflict: bool
    candidates: list[CustomerRef]


class ThreadCustomerUpdate(BaseModel):
    """An admin choice. Null leaves the thread unassigned and keeps it that way."""

    model_config = ConfigDict(extra="forbid")

    customer_id: int | None


class CategoryScore(BaseModel):
    code: str
    probability: float


class ThreadSummary(BaseModel):
    id: int
    subject: str | None
    # Named by the model, else the sender of the latest kept customer mail.
    customer: str | None
    # Ruled customer. Independent of `customer` and of the model suggestion.
    assignment: ThreadAssignment
    # Model name only. It does not decide `assignment`.
    suggestion: str | None
    groups: list[GroupInfo]
    category: str
    category_name: str
    priority: Priority
    status: ThreadStatus
    # Not classified yet.
    pending: bool
    # Mandatory queue work, including License verification but not a pure quality sample.
    needs_review: bool
    confidence: float | None
    category_scores: list[CategoryScore]
    platform: PlatformInfo | None
    license: LicenseInfo | None
    summary_en: str | None
    summary_zh: str | None
    last_customer_message_at: datetime | None
    last_message_at: datetime | None
    message_count: int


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
    locked_fields: list[str]
    result_source: ResultSource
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
    effective_config_hash: str | None
    effective_config_id: int | None
    examples_used: list[dict[str, Any]]
    updated_at: datetime


class ThreadDetail(ThreadSummary):
    # True while the sampled category still needs confirmation, even alongside other work.
    quality_sample: bool
    claimed_at: datetime | None
    first_message_at: datetime | None
    # The stored model output; None until the thread is classified.
    classification: ClassificationDetail | None
    # Oldest first, excluded mail included.
    messages: list[MessageDetail]


def _customer(thread: Thread, messages: Sequence[Message] | None = None) -> str | None:
    if thread.classification is not None and thread.classification.customer:
        return thread.classification.customer
    kept = [
        m
        for m in (thread.messages if messages is None else messages)
        if m.sender_kind == SenderKind.CUSTOMER and m.exclusion is None
    ]
    if not kept:
        return None
    latest = max(kept, key=lambda m: (m.internal_date, m.id))
    return latest.from_name or latest.from_address


def _assignment(thread: Thread, names: dict[int, str]) -> ThreadAssignment:
    candidates = []
    for customer_id in thread.assignment_candidates or []:
        ref = _ref(customer_id, names)
        if ref is not None:
            candidates.append(ref)
    return ThreadAssignment(
        customer=_ref(thread.customer_id, names),
        source=thread.assignment_source,
        conflict=thread.assignment_conflict,
        candidates=candidates,
    )


def _ref(customer_id: int | None, names: dict[int, str]) -> CustomerRef | None:
    if customer_id is None or customer_id not in names:
        return None
    return CustomerRef(id=customer_id, name=names[customer_id])


def _customer_names(session: Session, threads: Sequence[Thread]) -> dict[int, str]:
    ids: set[int] = set()
    for thread in threads:
        if thread.customer_id is not None:
            ids.add(thread.customer_id)
        ids.update(thread.assignment_candidates or [])
    if not ids:
        return {}
    rows = session.execute(select(Customer.id, Customer.name).where(Customer.id.in_(ids)))
    return dict(rows.all())


def _score_codes(session: Session, access: Access) -> set[str] | None:
    if access.category_ids is None:
        return None
    return set(session.scalars(select(Category.code).where(Category.id.in_(access.category_ids))))


def _summary_fields(
    thread: Thread,
    unclassified: Category,
    names: dict[int, str],
    access: Access,
    score_codes: set[str] | None,
    *,
    needs_review: bool,
) -> dict[str, Any]:
    row = thread.classification
    license_row = thread.license_decision
    category = (row.category if row is not None else None) or unclassified
    platform = row.platform_result if row is not None else None
    # Accepting a coordinated result locks the category but keeps its original evidence.
    if platform and platform.get("coordinated_code") == category.code:
        # The original category has the same visibility rules as the original scores.
        original = platform["code"]
        platform = {
            **platform,
            "coordinated": True,
            "original_code": original if score_codes is None or original in score_codes else None,
        }
    messages = visible_messages(thread.messages, access)
    allowed = None if access.unrestricted else access.group_ids
    return {
        "id": thread.id,
        "subject": thread.subject,
        "customer": _customer(thread, messages),
        "assignment": _assignment(thread, names),
        "suggestion": row.customer if row is not None and row.customer else None,
        "groups": message_groups(messages, allowed=allowed),
        "category": category.code,
        "category_name": category.name,
        "platform": platform,
        "license": LicenseInfo(
            intent=license_row.intent,
            status=license_row.status,
            message_id=license_row.message_id,
            effective_config_id=license_row.effective_config_id,
            **license_row.details,
        )
        if license_row
        else None,
        "priority": (row.priority if row is not None else None) or DEFAULT_PRIORITY,
        "status": thread.status,
        "pending": row is None or row.category_id is None,
        "needs_review": needs_review,
        "confidence": row.confidence if row is not None else None,
        "category_scores": [
            score
            for score in (row.category_scores if row is not None else [])
            if score_codes is None or score["code"] in score_codes
        ],
        "summary_en": row.summary_en if row is not None else None,
        "summary_zh": row.summary_zh if row is not None else None,
        "last_customer_message_at": thread.last_customer_message_at,
        "last_message_at": thread.last_message_at,
        "message_count": len(messages),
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
    paging: Paging,
    order_by: Sequence[ColumnElement[Any]] = LATEST_FIRST,
    access: Access,
    needs_review: bool | None = None,
) -> Page[ThreadSummary]:
    base = limit_threads(
        select(Thread.id)
        .outerjoin(Classification, Classification.thread_id == Thread.id)
        .where(Thread.last_customer_message_at.is_not(None), *conditions),
        access,
    )
    if needs_review is not None:
        pending = ReviewSet(session, access.unclassified_id, Thread.id.in_(base)).ids()
        base = base.where(Thread.id.in_(pending) == needs_review)
    query = (
        select(Thread)
        .outerjoin(Classification, Classification.thread_id == Thread.id)
        .where(Thread.id.in_(base))
        .order_by(*order_by)
    )
    threads = session.scalars(
        paging.apply(query).options(
            selectinload(Thread.license_decision),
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
    names = _customer_names(session, threads)
    score_codes = _score_codes(session, access)
    # On the unfiltered list, evaluate example disagreements only for this page.
    pending_ids = set()
    if needs_review is None and threads:
        reviews = ReviewSet(session, unclassified.id, Thread.id.in_([t.id for t in threads]))
        pending_ids = set(session.scalars(reviews.ids()))
    return paging.wrap(
        [
            ThreadSummary(
                **_summary_fields(
                    t,
                    unclassified,
                    names,
                    access,
                    score_codes,
                    needs_review=needs_review if needs_review is not None else t.id in pending_ids,
                )
            )
            for t in threads
        ],
        count_rows(session, base),
    )


def thread_detail(session: Session, thread_id: int, access: Access | None = None) -> ThreadDetail:
    if access is None:
        unclassified = session.scalar(select(Category.id).where(Category.code == UNCLASSIFIED_CODE))
        access = Access.allow_all(unclassified or 0)
    if not can_see_thread(session, thread_id, access):
        raise AppError(ErrorCode.NOT_FOUND, 404)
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
    names = _customer_names(session, [thread])
    messages = visible_messages(thread.messages, access)
    allowed = None if access.unrestricted else access.group_ids
    score_codes = _score_codes(session, access)
    reviews = ReviewSet(session, access.unclassified_id, Thread.id == thread_id)
    flags = session.execute(
        select(reviews.views[QueueView.PENDING], reviews.reasons[QueueReason.LOW_MATCH_SAMPLE])
    ).one_or_none()
    return ThreadDetail(
        **_summary_fields(
            thread,
            _unclassified(session),
            names,
            access,
            score_codes,
            needs_review=flags[0] if flags else False,
        ),
        quality_sample=flags[1] if flags else False,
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
                locked_fields=m.locked_fields,
                result_source=m.result_source,
                attachment_names=m.attachment_names,
                groups=message_groups([m], allowed=allowed),
                exclusion=ExclusionInfo.model_validate(m.exclusion) if m.exclusion else None,
            )
            for m in messages
        ],
    )


def _category_filter(session: Session, codes: list[str]) -> list[int]:
    """Official categories only. An unknown or inactive code is not a filter."""
    rows = list(session.scalars(select(Category).where(Category.code.in_(codes))))
    found = {row.code: row.id for row in rows}
    if any(code not in found for code in codes):
        raise invalid("query.category.0", "category_unknown")
    allowed = official_codes(session)
    if any(code not in allowed for code in codes):
        raise invalid("query.category.0", "category_inactive")
    return [found[code] for code in codes]


def _like_pattern(term: str) -> str:
    """A literal substring pattern. `%`, `_` and `\\` in the term stay literal."""
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _contains(column: Any, pattern: str) -> ColumnElement[bool]:
    return column.ilike(pattern, escape="\\")


def _search(term: str) -> ColumnElement[bool]:
    """Subject, sender name, sender address, or either summary. Not the message body."""
    pattern = _like_pattern(term)
    sender = exists(
        select(Message.id).where(
            Message.thread_id == Thread.id,
            or_(
                _contains(Message.subject, pattern),
                _contains(Message.from_name, pattern),
                _contains(Message.from_address, pattern),
            ),
        )
    )
    return or_(
        _contains(Thread.subject, pattern),
        _contains(Classification.summary_en, pattern),
        _contains(Classification.summary_zh, pattern),
        sender,
    )


router = APIRouter(prefix="/api")


@router.get("/threads", response_model=Page[ThreadSummary])
def threads(
    user: CurrentUser,
    session: DbSession,
    settings: AppSettings,
    paging: PageQuery,
    group_id: Annotated[int | None, Query(ge=1)] = None,
    category: Annotated[list[str] | None, Query()] = None,
    priority: Annotated[list[Priority] | None, Query()] = None,
    status: Annotated[list[ThreadStatus] | None, Query()] = None,
    license_status: LicenseStatus | None = None,
    license_intent: Intent | None = None,
    needs_review: bool | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    customer_id: Annotated[int | None, Query(ge=1)] = None,
    unassigned: bool = False,
    key_customers: bool = False,
    q: Annotated[str | None, Query(max_length=200)] = None,
    sort: ThreadSort = ThreadSort.LAST_CUSTOMER_MESSAGE,
    order: SortOrder = SortOrder.DESC,
) -> Page[ThreadSummary]:
    """Repeat `category`, `priority` or `status` to match any of the values.

    `date_from` and `date_to` are local business dates, both included and each optional:
    threads with kept customer mail on those days, as the overview counts them.
    `q` matches the subject, sender name, sender address, or either summary. It does not
    read the original body. Latest customer mail comes first unless `sort` and `order`
    say otherwise.
    """
    conditions: list[ColumnElement[bool]] = []
    if group_id is not None:
        conditions.append(Thread.id.in_(threads_in_group(get_group(session, group_id).id)))
    if category:
        ids = _category_filter(session, category)
        match = Classification.category_id.in_(ids)
        if UNCLASSIFIED_CODE in category:
            match = or_(match, Classification.category_id.is_(None))
        conditions.append(match)
    if priority:
        conditions.append(func.coalesce(Classification.priority, DEFAULT_PRIORITY).in_(priority))
    if status:
        conditions.append(Thread.status.in_(status))
    if license_status:
        conditions.append(Thread.license_decision.has(LicenseDecision.status == license_status))
    if license_intent:
        conditions.append(Thread.license_decision.has(LicenseDecision.intent == license_intent))
    reject_customer_clash(customer_id, unassigned)
    if customer_id is not None:
        get_customer(session, customer_id)
    owned = threads_of_customer(customer_id, unassigned=unassigned)
    if owned is not None:
        conditions.append(Thread.id.in_(owned))
    if key_customers:
        conditions.append(Thread.id.in_(threads_of_key_customers()))
    if q and q.strip():
        conditions.append(_search(q.strip()))
    if date_from is not None or date_to is not None:
        start, end = local_days(date_from, date_to, settings.tz)
        active = select(Message.thread_id).where(*kept_customer_mail(start, end))
        conditions.append(Thread.id.in_(active))
    access = load_access(session, user)
    outside_customer = (
        customer_id is not None
        and access.customer_ids is not None
        and customer_id not in access.customer_ids
    )
    if outside_customer:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    if group_id is not None and not access.unrestricted and group_id not in access.group_ids:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    return list_threads(
        session,
        conditions=conditions,
        paging=paging,
        order_by=thread_order(sort, order),
        access=access,
        needs_review=needs_review,
    )


@router.get("/threads/{thread_id}", response_model=ThreadDetail)
def thread(thread_id: int, user: CurrentUser, session: DbSession) -> ThreadDetail:
    detail = thread_detail(session, thread_id, load_access(session, user))
    if any(message.body_text or message.cleaned_body for message in detail.messages):
        from app.learning.audit import record

        record(
            session,
            actor_id=user.id,
            action="body_viewed",
            subject_type="thread",
            subject_id=thread_id,
        )
        session.commit()
    return detail


class LicenseReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message_id: int
    intent: Intent


@router.put("/threads/{thread_id}/license", response_model=ThreadDetail)
def review_license(
    thread_id: int, body: LicenseReview, user: AdminUser, session: DbSession
) -> ThreadDetail:
    """Resolve a pending License review. No platform field is touched."""
    from app.learning.audit import record
    from app.learning.configs import active_config
    from app.learning.restrictions import ensure_allowed
    from app.pipeline.classify import customer_messages
    from app.pipeline.license import record_decision, same_license_policy

    thread = session.get(Thread, thread_id, with_for_update=True)
    if thread is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    ensure_allowed(session, thread_id)
    row = thread.license_decision
    active = active_config(session)
    messages = customer_messages(thread.messages)
    if (
        row is None
        or row.status != "review"
        or row.message_id != body.message_id
        or not messages
        or messages[-1].id != body.message_id
        or active is None
        or messages[-1].bodies_expired_at is not None
    ):
        raise AppError(ErrorCode.CONFLICT, 409, [{"code": "license_review_stale"}])
    if not same_license_policy(session, row.effective_config_id, active):
        raise AppError(ErrorCode.CONFLICT, 409, [{"code": "license_review_stale"}])
    before = {"intent": row.intent, "status": row.status}
    result = {
        **row.details,
        "suggested": row.intent,
        "code": body.intent,
        "reviewed": True,
        "original_reasons": row.details["reasons"],
        "reasons": [],
    }
    record_decision(session, thread, body.message_id, row.effective_config_id, result)
    record(
        session,
        actor_id=user.id,
        action="license_reviewed",
        subject_type="thread",
        subject_id=thread_id,
        before=before,
        after={"intent": row.intent, "status": row.status},
    )
    session.commit()
    return thread_detail(session, thread_id, load_access(session, user))


@router.put("/threads/{thread_id}/customer", response_model=ThreadAssignment)
def set_thread_customer(
    thread_id: int, body: ThreadCustomerUpdate, user: AdminUser, session: DbSession
) -> ThreadAssignment:
    """Record an admin's choice. Later rule changes do not replace it."""
    from app.learning.audit import record

    thread = session.get(Thread, thread_id, with_for_update=True)
    if thread is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    customer = None
    if body.customer_id is not None:
        customer = session.get(Customer, body.customer_id)
        if customer is None:
            raise AppError(ErrorCode.NOT_FOUND, 404)
    before = thread.customer_id
    thread.customer_id = body.customer_id
    thread.assignment_source = AssignmentSource.MANUAL
    thread.assignment_conflict = False
    thread.assignment_candidates = []
    record(
        session,
        actor_id=user.id,
        action="thread_customer_assigned",
        subject_type="thread",
        subject_id=thread_id,
        before={"customer_id": before},
        after={"customer_id": body.customer_id},
    )
    session.commit()
    names = {customer.id: customer.name} if customer is not None else {}
    return _assignment(thread, names)
