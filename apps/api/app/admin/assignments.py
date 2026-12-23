"""Explicitly assigned labeling work, with no general-purpose mailbox access."""

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, StringConstraints, model_validator
from sqlalchemy import case, func, select

from app.admin.annotations import (
    BusinessLine,
    ResultCounts,
    ReviewStatus,
    business_decision,
    label_result,
    result_counts,
)
from app.admin.auth import AdminUser, AppSettings, DbSession, SignedInUser
from app.admin.common import Page, PageQuery, Paging
from app.admin.labeling import Predictions, Turn, predictions, retained_turns
from app.core.errors import AppError, ErrorCode
from app.learning.annotations import AnnotationRequest, PositiveId
from app.learning.assignments import (
    assign,
    assigned_task,
    own_label,
    reassign,
    rename_batch,
    submit,
    suggested_name,
)
from app.models import (
    Annotation,
    AnnotationAssignment,
    AnnotationBatch,
    AnnotationDecision,
    AppUser,
    Category,
    Thread,
)
from app.models.enums import CategoryCode, UserRole

router = APIRouter(prefix="/api/annotations/assignments")


def _worker(user: SignedInUser) -> AppUser:
    if user.role != UserRole.ANNOTATOR:
        raise AppError(ErrorCode.FORBIDDEN, 403)
    return user


Annotator = Annotated[AppUser, Depends(_worker)]
BatchName = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[^\x00-\x1f\x7f]+$"
    ),
]


class AssignmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    batch: BatchName | None = None
    batch_id: PositiveId | None = None
    thread_ids: list[PositiveId] = Field(min_length=1, max_length=100)
    assignee_ids: list[PositiveId] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def one_batch(self) -> "AssignmentRequest":
        if self.batch_id is not None and self.batch is not None:
            raise ValueError("Choose an existing batch or provide a new name")
        return self


class RenameBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: BatchName


class BatchInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str


class TransferRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    assignment_ids: list[PositiveId] = Field(min_length=1, max_length=100)
    assignee_id: PositiveId


class Assigned(BaseModel):
    ids: list[int]


class Allocation(Assigned):
    batch: BatchInfo


class Task(BaseModel):
    id: int
    business_line: BusinessLine | None
    batch_id: int
    batch: str
    assignee_id: int
    assigned_by_id: int
    assigned_at: datetime
    thread_id: int
    subject: str | None
    labeled: bool
    reviewed: bool
    review_status: ReviewStatus


class TaskPage(Page[Task]):
    batches: list[BatchInfo]
    suggested_batch: str | None
    result_counts: ResultCounts
    labeled: int
    reviewed: int
    next_assignment_id: int | None
    next_thread_id: int | None


class Label(BaseModel):
    is_license: bool
    value: str
    reason: str


class Option(BaseModel):
    code: str
    name: str
    name_zh: str


class TaskDetail(Task):
    messages: list[Turn]
    predictions: Predictions
    mine: Label | None
    categories: list[Option]


def _tasks():
    # Review belongs to the shared decision. Only count it for a person
    # who submitted this particular assignment, even when colleagues finished first.
    labeled = AnnotationAssignment.annotation_id.is_not(None)
    state = case((labeled, func.coalesce(AnnotationDecision.status, "labeled")), else_="unlabeled")
    return (
        select(
            AnnotationAssignment.id,
            case((labeled, label_result())).label("business_line"),
            AnnotationAssignment.batch_id,
            AnnotationBatch.name.label("batch"),
            AnnotationAssignment.assignee_id,
            AnnotationAssignment.assigned_by_id,
            AnnotationAssignment.assigned_at,
            AnnotationAssignment.thread_id,
            Thread.subject,
            labeled.label("labeled"),
            (state == "reviewed").label("reviewed"),
            state.label("review_status"),
        )
        .select_from(AnnotationAssignment)
        .join(AnnotationBatch, AnnotationBatch.id == AnnotationAssignment.batch_id)
        .join(Thread, Thread.id == AnnotationAssignment.thread_id)
        .outerjoin(AnnotationDecision, business_decision())
        .outerjoin(Annotation, Annotation.id == AnnotationDecision.annotation_id)
        .where(AnnotationAssignment.released_at.is_(None))
    )


@router.get("")
def tasks(
    user: SignedInUser,
    session: DbSession,
    paging: PageQuery,
    settings: AppSettings,
    business_line: BusinessLine | None = None,
    status: ReviewStatus | None = None,
    batch_id: PositiveInt | None = None,
    batch: BatchName | None = None,
    assignee_id: PositiveInt | None = None,
    order: Literal["pending", "assigned"] = "pending",
    anchor: PositiveInt | Literal["next"] | None = None,
) -> TaskPage:
    """The personal queue can keep a stable order and resume inside the filtered set."""
    if user.role == UserRole.ANNOTATOR:
        if assignee_id is not None and assignee_id != user.id:
            raise AppError(ErrorCode.FORBIDDEN, 403)
        assignee_id = user.id
    elif user.role != UserRole.ADMIN:
        raise AppError(ErrorCode.FORBIDDEN, 403)
    available = select(AnnotationBatch).order_by(AnnotationBatch.id.desc())
    if user.role == UserRole.ANNOTATOR:
        available = available.where(
            AnnotationBatch.id.in_(
                select(AnnotationAssignment.batch_id).where(
                    AnnotationAssignment.assignee_id == user.id,
                    AnnotationAssignment.released_at.is_(None),
                )
            )
        )
    batches = session.scalars(available).all()
    query = _tasks()
    if assignee_id is not None:
        query = query.where(AnnotationAssignment.assignee_id == assignee_id)
    # Use the same per-task result for rows, filters and totals, including pending work.
    if business_line:
        query = query.where(query.selected_columns.business_line == business_line)
    if status:
        query = query.where(query.selected_columns.review_status == status)
    if batch_id is not None:
        query = query.where(AnnotationAssignment.batch_id == batch_id)
    if batch is not None:
        query = query.where(AnnotationBatch.name == batch)

    selected = query.subquery()
    c = selected.c
    # Read both identifiers in one snapshot, even if a transfer happens mid-request.
    summary = (
        select(
            func.count().label("total"),
            func.count().filter(c.labeled).label("labeled"),
            func.count().filter(c.reviewed).label("reviewed"),
            func.min(c.id).filter(~c.labeled).label("next_id"),
            *result_counts(c),
        )
        .select_from(selected)
        .subquery()
    )
    totals = (
        session.execute(
            select(summary, AnnotationAssignment.thread_id).outerjoin_from(
                summary, AnnotationAssignment, AnnotationAssignment.id == summary.c.next_id
            )
        )
        .mappings()
        .one()
    )
    if order == "assigned":
        if anchor is not None:
            target = totals["next_id"] if anchor == "next" else anchor
            # Only count visible assignments. Fall back to the next pending row
            # if the saved task was transferred or left the current filter.
            offset = 0
            if target is not None:
                before, found, pending = session.execute(
                    select(
                        func.count().filter(c.id < target),
                        func.count().filter(c.id == target),
                        func.count().filter(c.id < (totals["next_id"] or 0)),
                    ).select_from(selected)
                ).one()
                offset = before if found else pending
            paging = Paging(page=offset // paging.page_size + 1, page_size=paging.page_size)
        ordered = select(selected).order_by(c.id)
    else:
        ordered = select(selected).order_by(c.labeled, c.id)
    items = session.execute(paging.apply(ordered)).mappings()
    return TaskPage(
        items=[Task.model_validate(item) for item in items],
        page=paging.page,
        page_size=paging.page_size,
        total=totals["total"],
        batches=[BatchInfo.model_validate(batch) for batch in batches],
        suggested_batch=suggested_name(batches, settings, user.language)
        if user.role == UserRole.ADMIN
        else None,
        result_counts=ResultCounts.model_validate(totals),
        labeled=totals["labeled"],
        reviewed=totals["reviewed"],
        next_assignment_id=totals["next_id"],
        next_thread_id=totals["thread_id"],
    )


@router.post("", status_code=201)
def create(
    body: AssignmentRequest, user: AdminUser, session: DbSession, settings: AppSettings
) -> Allocation:
    batch, rows = assign(session, actor=user, settings=settings, **body.model_dump())
    result = Allocation(ids=[row.id for row in rows], batch=BatchInfo.model_validate(batch))
    session.commit()
    return result


@router.patch("/batches/{batch_id}")
def rename(batch_id: int, body: RenameBatch, user: AdminUser, session: DbSession) -> BatchInfo:
    result = BatchInfo.model_validate(rename_batch(session, batch_id, body.name, actor_id=user.id))
    session.commit()
    return result


@router.post("/reassign")
def transfer(body: TransferRequest, user: AdminUser, session: DbSession) -> Assigned:
    rows = reassign(session, actor_id=user.id, **body.model_dump())
    result = Assigned(ids=[row.id for row in rows])
    session.commit()
    return result


@router.get("/{assignment_id}")
def task(assignment_id: int, user: Annotator, session: DbSession) -> TaskDetail:
    """Return retained text, projected model outputs and only the assignee's vote."""
    row = assigned_task(session, assignment_id, user.id)
    item = session.execute(_tasks().where(AnnotationAssignment.id == row.id)).mappings().one()
    rows = session.execute(retained_turns(row.thread_id)).mappings()
    messages = [Turn.model_validate(msg) for msg in rows]
    choices = session.execute(
        select(Category.code, Category.name, Category.name_zh).where(
            Category.code.in_(list(CategoryCode))
        )
    ).mappings()
    mine = own_label(session, row)
    return TaskDetail(
        **item,
        messages=messages,
        predictions=predictions(session, row.thread_id, messages),
        mine=Label(is_license=mine.is_license, value=mine.new_value, reason=mine.reason)
        if mine
        else None,
        categories=[Option.model_validate(option) for option in choices],
    )


@router.post("/{assignment_id}/label")
def label(
    assignment_id: int,
    body: AnnotationRequest,
    user: Annotator,
    session: DbSession,
    settings: AppSettings,
) -> Task:
    row = submit(session, assignment_id, body, user_id=user.id, settings=settings)
    result = session.execute(_tasks().where(AnnotationAssignment.id == row.id)).mappings().one()
    session.commit()
    return Task.model_validate(result)
