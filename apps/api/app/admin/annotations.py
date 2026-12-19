"""Read annotation history; only administrators may correct or withdraw a field."""

from datetime import datetime
from typing import Any

import structlog
from fastapi import APIRouter
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from app.access import can_see_thread, load_access, visible_thread_ids
from app.admin.auth import AdminUser, AppSettings, CurrentUser, DbSession
from app.admin.common import Page, PageQuery, count_rows
from app.core.errors import AppError, ErrorCode
from app.learning.annotations import (
    AnnotationAction,
    AnnotationRequest,
    Stage,
    conflict,
    create_annotation,
    revoke_annotation,
)
from app.learning.confirmations import change_purpose, confirm_annotation, withdraw_confirmation
from app.learning.eval_cases import freeze_eval_case
from app.learning.examples import generate_example
from app.learning.isolation import Purpose
from app.learning.operations import annotation_jsonl, export_parsing_case
from app.models import Annotation, AnnotationConfirmation, Thread

logger = structlog.get_logger(__name__)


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
    reason: str
    created_by_id: int
    created_at: datetime
    status: str
    confirmation_status: str
    purpose: str | None
    supersedes_id: int | None
    revoked_by_id: int | None
    revoked_at: datetime | None
    effective_config_id: int | None


class PendingAnnotation(AnnotationInfo):
    thread_subject: str | None
    # A confirmation joins the purpose the thread's confirmed annotations already serve.
    thread_purpose: Purpose | None


class ConfirmationInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    annotation_id: int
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


class PurposeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    purpose: Purpose


class PurposeResult(BaseModel):
    confirmations: list[ConfirmationInfo]


router = APIRouter(prefix="/api")


class ParsingCaseInfo(BaseModel):
    name: str


@router.get("/annotations/export")
def export_annotations(user: AdminUser, session: DbSession) -> Response:
    """Active annotations as JSONL. The file is for a later training run, not one done here."""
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
    """Corrections in effect that wait for an administrator to confirm their purpose."""
    query = select(Annotation).where(
        Annotation.status == "active", Annotation.confirmation_status == "pending"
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
    purposes = dict(
        session.execute(
            select(Annotation.thread_id, AnnotationConfirmation.purpose)
            .join(AnnotationConfirmation, AnnotationConfirmation.annotation_id == Annotation.id)
            .where(Annotation.thread_id.in_(thread_ids), AnnotationConfirmation.active)
        ).all()
    )
    return paging.wrap(
        [
            PendingAnnotation(
                **AnnotationInfo.model_validate(row).model_dump(),
                thread_subject=subjects.get(row.thread_id),
                thread_purpose=purposes.get(row.thread_id),
            )
            for row in rows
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
    thread_id: int, user: CurrentUser, session: DbSession, paging: PageQuery
) -> Page[AnnotationInfo]:
    if not can_see_thread(session, thread_id, load_access(session, user)):
        raise AppError(ErrorCode.NOT_FOUND, 404)
    query = select(Annotation).where(Annotation.thread_id == thread_id)
    rows = session.scalars(paging.apply(query.order_by(Annotation.id.desc())))
    return paging.wrap(
        [AnnotationInfo.model_validate(row) for row in rows], count_rows(session, query)
    )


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
    return AnnotationInfo.model_validate(annotation)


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
    return AnnotationInfo.model_validate(annotation)


@router.post("/annotations/{annotation_id}/confirm", response_model=ConfirmationInfo)
def confirm(
    annotation_id: int,
    user: AdminUser,
    session: DbSession,
    settings: AppSettings,
    body: ConfirmRequest | None = None,
) -> ConfirmationInfo:
    row = confirm_annotation(
        session, annotation_id, user_id=user.id, purpose=body.purpose if body else None
    )
    from app.learning.audit import record

    record(
        session,
        actor_id=user.id,
        action="annotation_confirmed",
        subject_type="annotation",
        subject_id=annotation_id,
        after={"purpose": row.purpose},
    )
    generate_example(session, row.id, settings=settings, user_id=user.id, strict=False)
    freeze_eval_case(session, row.id, settings=settings, strict=False)
    session.commit()
    logger.info(
        "annotation_confirmed",
        user_id=user.id,
        annotation_id=annotation_id,
        confirmation_id=row.id,
        purpose=row.purpose,
    )
    return ConfirmationInfo.model_validate(row)


@router.put("/annotations/{annotation_id}/purpose", response_model=PurposeResult)
def purpose(
    annotation_id: int,
    body: PurposeRequest,
    user: AdminUser,
    session: DbSession,
    settings: AppSettings,
) -> PurposeResult:
    rows = change_purpose(session, annotation_id, body.purpose, user_id=user.id)
    from app.learning.audit import record

    record(
        session,
        actor_id=user.id,
        action="annotation_purpose_changed",
        subject_type="annotation",
        subject_id=annotation_id,
        after={"purpose": body.purpose},
    )
    for row in rows:
        generate_example(session, row.id, settings=settings, user_id=user.id, strict=False)
        freeze_eval_case(session, row.id, settings=settings, strict=False)
    session.commit()
    logger.info(
        "annotation_purpose_changed",
        user_id=user.id,
        annotation_id=annotation_id,
        confirmation_ids=[r.id for r in rows],
        purpose=body.purpose,
    )
    return PurposeResult(confirmations=[ConfirmationInfo.model_validate(row) for row in rows])


@router.post("/annotations/{annotation_id}/unconfirm", response_model=ConfirmationInfo)
def unconfirm(annotation_id: int, user: AdminUser, session: DbSession) -> ConfirmationInfo:
    row = withdraw_confirmation(session, annotation_id, user_id=user.id)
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
