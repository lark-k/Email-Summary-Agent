"""Read redacted examples, build a candidate revision from a confirmed source, and choose
which usable examples the next candidate set includes."""

from datetime import datetime
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.admin.auth import AdminUser, AppSettings, CurrentUser, DbSession
from app.admin.common import Page, PageQuery, count_rows
from app.core.errors import AppError, ErrorCode
from app.learning.configs import begin_settings_change
from app.learning.diff import set_members
from app.learning.examples import (
    eligible_query,
    generate_example,
    set_example_enabled,
    set_examples,
)
from app.models import ConfigState, EffectiveConfig, Example, ExampleSetMember, ExampleSetVersion


class ExampleInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    confirmation_id: int
    thread_id: int
    category: str
    subject: str | None
    text: str
    reason: dict[str, Any] | None
    redaction_policy: dict[str, Any]
    content_hash: str
    created_by_id: int
    created_at: datetime
    disabled_at: datetime | None
    disabled_by_id: int | None


class ManagedExample(ExampleInfo):
    # Membership of the immutable sets: the active one keeps a disabled example until a
    # candidate without it is activated.
    in_active: bool
    in_candidate: bool


class BuildRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    include_reason: bool = False


class ExampleSetInfo(BaseModel):
    id: int
    content_hash: str
    snapshot: dict[str, Any]
    usable_example_ids: list[int]
    created_at: datetime


router = APIRouter(prefix="/api")


def _managed(session: Session, rows: list[Example]) -> list[ManagedExample]:
    state = session.get_one(ConfigState, 1)
    active = session.get_one(EffectiveConfig, state.active_id)
    candidate = session.get(EffectiveConfig, state.candidate_id) if state.candidate_id else None
    in_active = set(set_members(session, active.example_set_version_id))
    in_candidate = (
        set(set_members(session, candidate.example_set_version_id)) if candidate else set()
    )
    return [
        ManagedExample(
            **ExampleInfo.model_validate(row).model_dump(),
            in_active=row.id in in_active,
            in_candidate=row.id in in_candidate,
        )
        for row in rows
    ]


@router.post("/examples/from-confirmation/{confirmation_id}", response_model=ExampleInfo)
def build_example(
    confirmation_id: int,
    user: AdminUser,
    session: DbSession,
    settings: AppSettings,
    body: BuildRequest | None = None,
) -> ExampleInfo:
    example = generate_example(
        session,
        confirmation_id,
        settings=settings,
        user_id=user.id,
        include_reason=body.include_reason if body else False,
    )
    assert example is not None
    result = ExampleInfo.model_validate(example)
    session.commit()
    return result


@router.get("/examples", response_model=Page[ManagedExample])
def examples(
    user: CurrentUser,
    session: DbSession,
    settings: AppSettings,
    paging: PageQuery,
    example_set_version_id: int | None = None,
    enabled: bool | None = None,
    category: str | None = None,
) -> Page[ManagedExample]:
    # No endpoint returns unconfirmed/withdrawn examples, including from old versions.
    begin_settings_change(session, settings)
    session.commit()
    query = eligible_query()
    if example_set_version_id is not None:
        if session.get(ExampleSetVersion, example_set_version_id) is None:
            raise AppError(ErrorCode.NOT_FOUND, 404)
        query = query.join(ExampleSetMember, ExampleSetMember.example_id == Example.id).where(
            ExampleSetMember.example_set_version_id == example_set_version_id
        )
    if enabled is not None:
        query = query.where(
            Example.disabled_at.is_(None) if enabled else Example.disabled_at.is_not(None)
        )
    if category is not None:
        query = query.where(Example.category == category)
    rows = list(session.scalars(paging.apply(query.order_by(Example.id.desc()))))
    return paging.wrap(_managed(session, rows), count_rows(session, query))


@router.post("/examples/{example_id}/disable", response_model=ManagedExample)
def disable(
    example_id: int, user: AdminUser, session: DbSession, settings: AppSettings
) -> ManagedExample:
    """Leave the example out of the next candidate set; the active set is not changed."""
    row = set_example_enabled(
        session, example_id, enabled=False, settings=settings, user_id=user.id
    )
    [result] = _managed(session, [row])
    session.commit()
    return result


@router.post("/examples/{example_id}/enable", response_model=ManagedExample)
def enable(
    example_id: int, user: AdminUser, session: DbSession, settings: AppSettings
) -> ManagedExample:
    row = set_example_enabled(session, example_id, enabled=True, settings=settings, user_id=user.id)
    [result] = _managed(session, [row])
    session.commit()
    return result


@router.get("/example-sets/{version_id}", response_model=ExampleSetInfo)
def example_set(version_id: int, user: CurrentUser, session: DbSession) -> ExampleSetInfo:
    version = session.get(ExampleSetVersion, version_id)
    if version is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    return ExampleSetInfo(
        id=version.id,
        content_hash=version.content_hash,
        snapshot=version.snapshot,
        usable_example_ids=[e.id for e in set_examples(session, version.id)],
        created_at=version.created_at,
    )
