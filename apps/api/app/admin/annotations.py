"""Read annotation history; only administrators may correct or withdraw a field."""

from datetime import datetime
from typing import Any

import structlog
from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from app.admin.auth import AdminUser, AppSettings, CurrentUser, DbSession
from app.admin.common import Page, PageQuery, count_rows
from app.core.errors import AppError, ErrorCode
from app.learning.annotations import AnnotationRequest, create_annotation, revoke_annotation
from app.models import Annotation, Thread

logger = structlog.get_logger(__name__)


class AnnotationInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    thread_id: int
    message_id: int | None
    stage: str
    field: str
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


router = APIRouter(prefix="/api")


@router.get("/threads/{thread_id}/annotations", response_model=Page[AnnotationInfo])
def annotations(
    thread_id: int, user: CurrentUser, session: DbSession, paging: PageQuery
) -> Page[AnnotationInfo]:
    if session.get(Thread, thread_id) is None:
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
    )
    return AnnotationInfo.model_validate(annotation)


@router.post("/annotations/{annotation_id}/revoke", response_model=AnnotationInfo)
def revoke(
    annotation_id: int, user: AdminUser, session: DbSession, settings: AppSettings
) -> AnnotationInfo:
    annotation = revoke_annotation(session, annotation_id, user_id=user.id, settings=settings)
    session.commit()
    logger.info("annotation_revoked", user_id=user.id, annotation_id=annotation.id)
    return AnnotationInfo.model_validate(annotation)
