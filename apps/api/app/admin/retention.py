"""Legal hold, content deletion and rules that keep mail out of the model."""

from datetime import date
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.admin.auth import AdminUser, AppSettings, DbSession
from app.learning.audit import record
from app.learning.retention import (
    clear_legal_hold,
    confirm_eval_retention,
    delete_thread_content,
    set_legal_hold,
)
from app.models import ContentRestriction

router = APIRouter(prefix="/api")

Target = Literal["group", "domain", "sender", "thread"]


class HoldRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expires_on: date
    reason: str = Field(min_length=1, max_length=1000)


class HoldInfo(BaseModel):
    thread_id: int
    expires_on: date
    reason: str


class DeletionInfo(BaseModel):
    thread_id: int
    messages: int
    examples: int
    eval_cases: int
    # Digests already sent stay sent. This system cannot recall them.
    sent_digests: int


class RestrictionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: Target
    value: str = Field(min_length=1, max_length=320)


class RestrictionInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    target: Target
    value: str


class EvalRetentionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    until: date


@router.put("/threads/{thread_id}/legal-hold", response_model=HoldInfo)
def hold(thread_id: int, body: HoldRequest, user: AdminUser, session: DbSession) -> HoldInfo:
    row = set_legal_hold(
        session, thread_id, expires_on=body.expires_on, reason=body.reason, actor_id=user.id
    )
    session.commit()
    return HoldInfo(thread_id=row.thread_id, expires_on=row.expires_on, reason=row.reason)


@router.delete("/threads/{thread_id}/legal-hold", status_code=204)
def release_hold(thread_id: int, user: AdminUser, session: DbSession) -> None:
    clear_legal_hold(session, thread_id, actor_id=user.id)
    session.commit()


@router.post("/threads/{thread_id}/delete-content", response_model=DeletionInfo)
def delete_content(
    thread_id: int, user: AdminUser, session: DbSession, settings: AppSettings
) -> DeletionInfo:
    cleared = delete_thread_content(session, thread_id, actor_id=user.id, tz=settings.tz)
    session.commit()
    return DeletionInfo(thread_id=thread_id, **cleared)


@router.post("/restrictions", response_model=RestrictionInfo, status_code=201)
def restrict(body: RestrictionRequest, user: AdminUser, session: DbSession) -> RestrictionInfo:
    value = (
        body.value.strip().lower() if body.target in {"domain", "sender"} else body.value.strip()
    )
    row = session.scalar(
        select(ContentRestriction).where(
            ContentRestriction.target == body.target, ContentRestriction.value == value
        )
    )
    if row is None:
        row = ContentRestriction(target=body.target, value=value, created_by_id=user.id)
        session.add(row)
        session.flush()
    record(
        session,
        actor_id=user.id,
        action="content_restricted",
        subject_type=body.target,
        subject_id=value,
    )
    result = RestrictionInfo.model_validate(row)
    session.commit()
    return result


@router.post("/eval-cases/{case_id}/retain", status_code=204)
def retain_case(
    case_id: int, body: EvalRetentionRequest, user: AdminUser, session: DbSession
) -> None:
    confirm_eval_retention(session, case_id, until=body.until, actor_id=user.id)
    session.commit()
