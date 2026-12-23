"""Read-only coverage and drill-down for manual labeling and optimization."""

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import and_, select

from app.admin.auth import AppSettings, DbSession, SignedInUser
from app.admin.common import Page, PageQuery, count_rows, invalid
from app.admin.labeling import Turn, retained_turns
from app.core.errors import AppError, ErrorCode
from app.learning.datasets import Availability, Line, Partition, coverage, members
from app.learning.partitions import MIN_EVAL
from app.models import (
    Annotation,
    AppUser,
    DatasetFingerprint,
    EvalResult,
    HistoricalAnnotation,
    Message,
)
from app.models.enums import UserRole

router = APIRouter(prefix="/api/datasets")


def _reader(user: SignedInUser) -> AppUser:
    if user.role not in (UserRole.ADMIN, UserRole.ANNOTATOR):
        raise AppError(ErrorCode.FORBIDDEN, 403)
    return user


Reader = Annotated[AppUser, Depends(_reader)]
CategoryFilter = Annotated[str, Query(min_length=1, max_length=64)]
Assessment = Literal[
    "correct", "incorrect", "correct_dispatch", "missed", "wrong_class", "false_dispatch"
]


class CoverageRow(BaseModel):
    category: str
    name: str | None
    name_zh: str | None
    train: int = 0
    train_with_text: int = 0
    eval: int = 0
    eval_with_text: int = 0
    pending: int = 0
    isolated: int = 0
    train_units: int = 0
    train_minimum: int | None
    train_gap: int | None
    eval_gap: int


class Coverage(BaseModel):
    business_line: Line
    eval_minimum: int
    categories: list[CoverageRow]


class DatasetThread(BaseModel):
    thread_id: int
    subject: str | None
    last_at: datetime | None
    category: str
    platform_name: str | None
    platform_name_zh: str | None
    review_status: Literal["labeled", "reviewed"]
    dataset: Partition
    availability: Availability


class Source(BaseModel):
    file: str
    row: int


class Mail(Turn):
    expired: bool


class Detail(DatasetThread):
    source: Literal["import", "label", "correction"]
    sources: list[Source]
    author: str | None
    reason: str | None
    reviewed_by: str | None
    reviewed_at: datetime | None
    confirmed_at: datetime | None
    group_id: int | None
    fold: int | None
    membership: Literal["pending", "train", "holdout", "isolated", "negative", "eval"]
    messages: list[Mail]


@router.get("/summary")
def summary(
    session: DbSession, user: Reader, settings: AppSettings, business_line: Line
) -> Coverage:
    rows = members(session, user, business_line, limit=settings.eval_max_messages)
    return Coverage(
        business_line=business_line,
        eval_minimum=MIN_EVAL,
        categories=[
            CoverageRow.model_validate(item) for item in coverage(session, rows, business_line)
        ],
    )


def _score_filter(query, c, line, dataset, run_id, result, expected, predicted):
    """Support existing platform runs. Never substitute live predictions for run results."""
    if not any((run_id, result, expected, predicted)):
        return query
    if not run_id or dataset != "eval":
        raise invalid("run_id", "evaluation_run_required")
    if line != "platform":
        # The current EvalResult stores platform classes only. Reserve the same
        # URL contract for License reports without mixing the two populations.
        return query.where(False)
    if result not in (None, "correct", "incorrect"):
        raise invalid("result", "invalid_evaluation_result")
    query = query.join(
        EvalResult,
        and_(EvalResult.eval_case_id == c.case_id, EvalResult.eval_run_id == run_id),
    )
    if result:
        query = query.where(EvalResult.correct.is_(result == "correct"))
    if expected:
        query = query.where(EvalResult.expected_category == expected)
    if predicted:
        query = query.where(EvalResult.predicted_category == predicted)
    return query


def search_threads(query, c, q: str):
    if text := q.strip():
        number = text.removeprefix("#")
        if number.isdecimal() and int(number) < 2**63:
            return query.where(c.thread_id == int(number))
        return query.where(c.subject.icontains(text, autoescape=True))
    return query


@router.get("/threads")
def threads(
    session: DbSession,
    user: Reader,
    settings: AppSettings,
    paging: PageQuery,
    business_line: Line,
    dataset: Partition,
    category: CategoryFilter | None = None,
    review_status: Literal["labeled", "reviewed"] | None = None,
    usable: bool | None = None,
    q: Annotated[str, Query(max_length=200)] = "",
    run_id: Annotated[int, Query(gt=0, le=2**63 - 1)] | None = None,
    result: Assessment | None = None,
    expected: CategoryFilter | None = None,
    predicted: CategoryFilter | None = None,
) -> Page[DatasetThread]:
    rows = members(session, user, business_line, limit=settings.eval_max_messages)
    c = rows.c
    query = select(rows).where(c.dataset == dataset)
    if category:
        query = query.where(c.category == category)
    if review_status:
        query = query.where(c.review_status == review_status)
    if usable is not None:
        query = query.where((c.availability == "available") == usable)
    query = search_threads(query, c, q)
    query = _score_filter(query, c, business_line, dataset, run_id, result, expected, predicted)
    total = count_rows(session, query)
    page = paging.apply(query.order_by(c.last_at.desc().nullslast(), c.thread_id.desc()))
    return paging.wrap(
        [DatasetThread.model_validate(row) for row in session.execute(page).mappings()], total
    )


@router.get("/threads/{thread_id}")
def detail(
    thread_id: int, business_line: Line, session: DbSession, user: Reader, settings: AppSettings
) -> Detail:
    if not 0 < thread_id < 2**63:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    rows = members(
        session, user, business_line, limit=settings.eval_max_messages, thread_id=thread_id
    )
    row = session.execute(select(rows)).mappings().one_or_none()
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    annotation = session.get_one(Annotation, row.annotation_id)
    source = session.scalar(
        select(HistoricalAnnotation).where(HistoricalAnnotation.annotation_id == annotation.id)
    )
    admin = user.role == UserRole.ADMIN
    group_id = row.group_id
    if group_id is None:
        # Withdrawing confirmation does not remove the permanent similarity group.
        group_id = session.scalar(
            select(DatasetFingerprint.group_id)
            .where(DatasetFingerprint.thread_id == thread_id)
            .order_by(DatasetFingerprint.id.desc())
            .limit(1)
        )
    membership = row.dataset
    if row.dataset == "eval":
        if business_line == "license" and annotation.is_license is False:
            membership = "negative"
        elif business_line == "platform" and row.held:
            membership = "holdout"
    messages = retained_turns(thread_id).add_columns(
        Message.bodies_expired_at.is_not(None).label("expired")
    )

    def name(user_id: int | None):
        if admin and user_id is not None:
            person = session.get_one(AppUser, user_id)
            return person.name or f"#{user_id}"
        return None

    return Detail(
        **DatasetThread.model_validate(row).model_dump(),
        source="import" if source else "correction" if annotation.field == "category" else "label",
        sources=source.sources if source and admin else [],
        author=name(annotation.created_by_id),
        reason=annotation.reason if admin else None,
        reviewed_by=name(row.reviewed_by_id),
        reviewed_at=row.reviewed_at,
        confirmed_at=row.confirmed_at,
        group_id=group_id,
        fold=row.fold if business_line == "license" and row.dataset == "train" else None,
        membership=membership,
        messages=[
            Mail.model_validate({**mail, "cleaned_body": None} if mail.expired else mail)
            for mail in session.execute(messages).mappings()
        ],
    )
