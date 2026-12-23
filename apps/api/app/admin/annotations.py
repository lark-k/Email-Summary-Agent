"""Read annotation history; only administrators may correct or withdraw a field."""

from datetime import datetime
from typing import Annotated, Any, Literal

import structlog
from fastapi import APIRouter, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, PositiveInt
from sqlalchemy import and_, case, func, select

from app.access import can_see_thread, limit_threads, load_access, visible_thread_ids
from app.admin.auth import AdminUser, AppSettings, CurrentUser, DbSession
from app.admin.common import Page, PageQuery, count_rows
from app.admin.labeling import AdminTurn, LabelConversation, predictions, retained_turns
from app.core.errors import AppError, ErrorCode
from app.learning.annotations import (
    AnnotationAction,
    AnnotationRequest,
    Stage,
    adjudicate,
    conflict,
    create_annotation,
    revoke_annotation,
)
from app.learning.confirmations import confirm_annotations, withdraw_confirmation
from app.learning.eval_cases import freeze_eval_case
from app.learning.isolation import Purpose
from app.learning.operations import annotation_jsonl, export_parsing_case
from app.models import (
    Annotation,
    AnnotationConfirmation,
    AnnotationDecision,
    AppUser,
    DatasetFingerprint,
    DatasetGroup,
    Message,
    Thread,
)

logger = structlog.get_logger(__name__)


ReviewStatus = Literal["unlabeled", "labeled", "disputed", "reviewed"]
BusinessLine = Literal["platform", "license"]


def business_decision():
    return and_(
        AnnotationDecision.thread_id == Thread.id,
        AnnotationDecision.message_id.is_(None),
        AnnotationDecision.field == "business_label",
    )


def label_result():
    """Only the current accepted vote classifies the conversation, never the model."""
    return case(
        (Annotation.is_license.is_(True), "license"),
        (Annotation.is_license.is_(False), "platform"),
    )


class ResultCounts(BaseModel):
    platform: int
    license: int
    unlabeled: int
    disputed: int


def result_counts(columns):
    return (
        func.count().filter(columns.business_line == "platform").label("platform"),
        func.count().filter(columns.business_line == "license").label("license"),
        func.count().filter(columns.review_status == "unlabeled").label("unlabeled"),
        func.count().filter(columns.review_status == "disputed").label("disputed"),
    )


class AnnotationInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    thread_id: int
    message_id: int | None
    stage: str
    field: str
    action: AnnotationAction
    old_value: Any
    new_value: Any
    is_license: bool | None
    license_label: str | None
    platform_label: str | None
    subtype: str | None
    review_status: ReviewStatus = "unlabeled"
    is_final: bool = False
    created_by_name: str | None = None
    reviewed_by_id: int | None = None
    reviewed_at: datetime | None = None
    reason: str
    created_by_id: int
    created_at: datetime
    status: str
    confirmation_status: str
    purpose: Purpose | None
    # This stays fixed when a confirmation is withdrawn.
    thread_purpose: Purpose | None = None
    supersedes_id: int | None
    revoked_by_id: int | None
    revoked_at: datetime | None
    effective_config_id: int | None


def _infos(session: DbSession, rows: list[Annotation]) -> list[AnnotationInfo]:
    if not rows:
        return []
    thread_ids = {row.thread_id for row in rows}
    purposes = dict(
        session.execute(
            select(DatasetFingerprint.thread_id, DatasetGroup.purpose)
            .join(DatasetGroup)
            .where(DatasetFingerprint.thread_id.in_(thread_ids))
        ).all()
    )
    decisions = {
        (d.thread_id, d.message_id, d.field): d
        for d in session.scalars(
            select(AnnotationDecision).where(AnnotationDecision.thread_id.in_(thread_ids))
        )
    }
    names = dict(
        session.execute(
            select(AppUser.id, AppUser.name).where(
                AppUser.id.in_({row.created_by_id for row in rows})
            )
        ).all()
    )
    infos = []
    for row in rows:
        info = AnnotationInfo.model_validate(row)
        info.thread_purpose = purposes.get(row.thread_id)
        info.created_by_name = names.get(row.created_by_id)
        decision = decisions.get((row.thread_id, row.message_id, row.field))
        if decision:
            info.review_status = decision.status
            info.is_final = decision.annotation_id == row.id
            info.reviewed_by_id = decision.reviewed_by_id
            info.reviewed_at = decision.reviewed_at
        infos.append(info)
    return infos


class PendingAnnotation(AnnotationInfo):
    thread_subject: str | None


class ConfirmationInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    annotation_id: int
    group_id: int | None
    purpose: Purpose
    category: str
    active: bool
    confirmed_by_id: int
    confirmed_at: datetime
    supersedes_id: int | None
    invalidated_by_id: int | None
    invalidated_at: datetime | None
    invalidated_reason: str | None


class ConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    purpose: Purpose | None = None


class BatchConfirmRequest(ConfirmRequest):
    annotation_ids: list[PositiveInt] = Field(min_length=1, max_length=100)


router = APIRouter(prefix="/api")


class ParsingCaseInfo(BaseModel):
    name: str


class LabelThread(BaseModel):
    id: int
    subject: str | None
    last_customer_message_at: datetime | None
    review_status: ReviewStatus
    business_line: BusinessLine | None


class LabelThreadPage(Page[LabelThread]):
    result_counts: ResultCounts


@router.get("/annotations/history-import")
def import_report(user: AdminUser, session: DbSession) -> dict | None:
    """Frozen cutover counts and verified historical scores, without per-message data."""
    from app.learning.history import historical_report

    return historical_report(session)


@router.get("/annotations/threads")
def label_threads(
    user: AdminUser,
    session: DbSession,
    paging: PageQuery,
    q: Annotated[str, Query(max_length=200)] = "",
    status: ReviewStatus | None = None,
    business_line: BusinessLine | None = None,
) -> LabelThreadPage:
    """List human labels without classifier suggestions or routing decisions."""
    state = func.coalesce(AnnotationDecision.status, "unlabeled")
    query = (
        select(
            Thread.id,
            Thread.subject,
            Thread.last_customer_message_at,
            state.label("review_status"),
            label_result().label("business_line"),
        )
        .outerjoin(AnnotationDecision, business_decision())
        .outerjoin(Annotation, Annotation.id == AnnotationDecision.annotation_id)
        .where(Thread.last_customer_message_at.is_not(None) | AnnotationDecision.id.is_not(None))
    )
    query = limit_threads(query, load_access(session, user))
    if status:
        query = query.where(state == status)
    if business_line:
        query = query.where(label_result() == business_line)
    if q.strip():
        query = query.where(Thread.subject.icontains(q.strip(), autoescape=True))
    candidates = query.subquery()
    totals = (
        session.execute(
            select(func.count().label("total"), *result_counts(candidates.c)).select_from(
                candidates
            )
        )
        .mappings()
        .one()
    )
    rows = session.execute(
        paging.apply(
            query.order_by(
                func.coalesce(Thread.last_customer_message_at, Thread.last_message_at)
                .desc()
                .nullslast(),
                Thread.id.desc(),
            )
        )
    )
    return LabelThreadPage(
        items=[LabelThread.model_validate(row, from_attributes=True) for row in rows],
        total=totals["total"],
        page=paging.page,
        page_size=paging.page_size,
        result_counts=ResultCounts.model_validate(totals),
    )


@router.get("/annotations/threads/{thread_id}")
def label_conversation(thread_id: int, user: AdminUser, session: DbSession) -> LabelConversation:
    if not can_see_thread(session, thread_id, load_access(session, user)):
        raise AppError(ErrorCode.NOT_FOUND, 404)
    rows = session.execute(retained_turns(thread_id).add_columns(Message.from_name)).mappings()
    messages = [AdminTurn.model_validate(row) for row in rows]
    return LabelConversation(
        subject=session.scalar(select(Thread.subject).where(Thread.id == thread_id)),
        messages=messages,
        predictions=predictions(session, thread_id, messages),
    )


@router.get("/annotations/export")
def export_annotations(user: AdminUser, session: DbSession) -> Response:
    """Export the confirmed training partition only."""
    from app.learning.audit import record

    record(session, actor_id=user.id, action="annotations_exported")
    session.commit()
    return Response(
        content=annotation_jsonl(session),
        media_type="application/jsonl",
        headers={"Content-Disposition": 'attachment; filename="annotations.jsonl"'},
    )


@router.get("/annotations/pending", response_model=Page[PendingAnnotation])
def pending_annotations(
    user: AdminUser, session: DbSession, paging: PageQuery, stage: Stage | None = None
) -> Page[PendingAnnotation]:
    """Final labels and corrections whose use is awaiting confirmation."""
    query = select(Annotation).where(
        Annotation.id.in_(select(AnnotationDecision.annotation_id)),
        Annotation.status == "active",
        Annotation.confirmation_status == "pending",
    )
    visible = visible_thread_ids(load_access(session, user))
    if visible is not None:
        query = query.where(Annotation.thread_id.in_(visible))
    if stage is not None:
        query = query.where(Annotation.stage == stage)
    rows = list(session.scalars(paging.apply(query.order_by(Annotation.id.desc()))))
    thread_ids = {row.thread_id for row in rows}
    subjects = dict(
        session.execute(select(Thread.id, Thread.subject).where(Thread.id.in_(thread_ids))).all()
    )
    return paging.wrap(
        [
            PendingAnnotation(
                **row.model_dump(),
                thread_subject=subjects.get(row.thread_id),
            )
            for row in _infos(session, rows)
        ],
        count_rows(session, query),
    )


@router.post("/annotations/{annotation_id}/parsing-case", response_model=ParsingCaseInfo)
def parsing_case(
    annotation_id: int, user: AdminUser, session: DbSession, settings: AppSettings
) -> ParsingCaseInfo:
    """Write a parsing annotation into the regression-case directory."""
    if settings.parsing_cases_dir is None:
        raise conflict("parsing_cases_dir_unset")
    name = export_parsing_case(session, annotation_id, settings.parsing_cases_dir)
    from app.learning.audit import record

    record(
        session,
        actor_id=user.id,
        action="parsing_case_exported",
        subject_type="annotation",
        subject_id=annotation_id,
        after={"name": name},
    )
    session.commit()
    return ParsingCaseInfo(name=name)


@router.get("/threads/{thread_id}/annotations", response_model=Page[AnnotationInfo])
def annotations(
    thread_id: int,
    user: CurrentUser,
    session: DbSession,
    paging: PageQuery,
    view: Literal["all", "labels", "corrections"] = "all",
) -> Page[AnnotationInfo]:
    if not can_see_thread(session, thread_id, load_access(session, user)):
        raise AppError(ErrorCode.NOT_FOUND, 404)
    query = select(Annotation).where(Annotation.thread_id == thread_id)
    if view == "labels":
        query = query.where(Annotation.field == "business_label", Annotation.status == "active")
    elif view == "corrections":
        query = query.where(Annotation.field != "business_label")
    rows = session.scalars(paging.apply(query.order_by(Annotation.id.desc())))
    return paging.wrap(_infos(session, list(rows)), count_rows(session, query))


@router.post("/threads/{thread_id}/annotations", response_model=AnnotationInfo, status_code=201)
def annotate(
    thread_id: int,
    body: AnnotationRequest,
    user: AdminUser,
    session: DbSession,
    settings: AppSettings,
) -> AnnotationInfo:
    annotation = create_annotation(session, thread_id, body, user_id=user.id, settings=settings)
    session.commit()
    logger.info(
        "annotation_created",
        user_id=user.id,
        annotation_id=annotation.id,
        thread_id=thread_id,
        field=annotation.field,
        action=annotation.action,
    )
    return _infos(session, [annotation])[0]


@router.post("/annotations/{annotation_id}/revoke", response_model=AnnotationInfo)
def revoke(
    annotation_id: int, user: AdminUser, session: DbSession, settings: AppSettings
) -> AnnotationInfo:
    annotation = revoke_annotation(session, annotation_id, user_id=user.id, settings=settings)
    from app.learning.audit import record

    record(
        session,
        actor_id=user.id,
        action="annotation_revoked",
        subject_type="annotation",
        subject_id=annotation_id,
    )
    session.commit()
    logger.info("annotation_revoked", user_id=user.id, annotation_id=annotation.id)
    return _infos(session, [annotation])[0]


@router.post("/annotations/{annotation_id}/adjudicate", response_model=AnnotationInfo)
def review_dispute(
    annotation_id: int, user: AdminUser, session: DbSession, settings: AppSettings
) -> AnnotationInfo:
    annotation = adjudicate(session, annotation_id, user_id=user.id, settings=settings)
    session.commit()
    return _infos(session, [annotation])[0]


@router.post("/annotations/{annotation_id}/confirm", response_model=ConfirmationInfo)
def confirm(
    annotation_id: int,
    user: AdminUser,
    session: DbSession,
    settings: AppSettings,
    body: ConfirmRequest | None = None,
) -> ConfirmationInfo:
    return _confirm(session, user, settings, [annotation_id], body.purpose if body else None)[0]


@router.post("/annotations/confirm-batch")
def confirm_batch(
    body: BatchConfirmRequest,
    user: AdminUser,
    session: DbSession,
    settings: AppSettings,
) -> list[ConfirmationInfo]:
    return _confirm(session, user, settings, body.annotation_ids, body.purpose)


def _confirm(
    session: DbSession,
    user: AdminUser,
    settings: AppSettings,
    ids: list[int],
    purpose: Purpose | None,
) -> list[ConfirmationInfo]:
    from app.learning.audit import record

    rows = confirm_annotations(session, ids, user_id=user.id, purpose=purpose)
    for row in rows:
        record(
            session,
            actor_id=user.id,
            action="annotation_confirmed",
            subject_type="annotation",
            subject_id=row.annotation_id,
            after={"purpose": row.purpose, "group_id": row.group_id},
        )
        if row.purpose == "eval":
            freeze_eval_case(session, row.id, settings=settings, strict=False)
    result = [ConfirmationInfo.model_validate(row) for row in rows]
    session.commit()
    return result


@router.post("/annotations/{annotation_id}/unconfirm", response_model=ConfirmationInfo)
def unconfirm(annotation_id: int, user: AdminUser, session: DbSession) -> ConfirmationInfo:
    from app.learning.audit import record

    row = withdraw_confirmation(session, annotation_id, user_id=user.id)
    record(
        session,
        actor_id=user.id,
        action="annotation_confirmation_withdrawn",
        subject_type="annotation",
        subject_id=row.annotation_id,
        before={"purpose": row.purpose, "group_id": row.group_id},
    )
    session.commit()
    logger.info(
        "annotation_confirmation_withdrawn",
        user_id=user.id,
        annotation_id=annotation_id,
        confirmation_id=row.id,
    )
    return ConfirmationInfo.model_validate(row)


@router.get("/annotations/{annotation_id}/confirmations", response_model=Page[ConfirmationInfo])
def confirmation_history(
    annotation_id: int, user: CurrentUser, session: DbSession, paging: PageQuery
) -> Page[ConfirmationInfo]:
    annotation = session.get(Annotation, annotation_id)
    if annotation is None or not can_see_thread(
        session, annotation.thread_id, load_access(session, user)
    ):
        raise AppError(ErrorCode.NOT_FOUND, 404)
    query = select(AnnotationConfirmation).where(
        AnnotationConfirmation.annotation_id == annotation_id
    )
    rows = session.scalars(paging.apply(query.order_by(AnnotationConfirmation.id.desc())))
    return paging.wrap(
        [ConfirmationInfo.model_validate(row) for row in rows], count_rows(session, query)
    )
