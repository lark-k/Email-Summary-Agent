"""Read redacted examples and build a candidate revision from a confirmed source."""

from datetime import datetime
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from app.admin.auth import AdminUser, AppSettings, CurrentUser, DbSession
from app.admin.common import Page, PageQuery, count_rows
from app.core.errors import AppError, ErrorCode
from app.learning.examples import eligible_query, generate_example, set_examples
from app.models import Example, ExampleSetMember, ExampleSetVersion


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


@router.get("/examples", response_model=Page[ExampleInfo])
def examples(
    user: CurrentUser,
    session: DbSession,
    paging: PageQuery,
    example_set_version_id: int | None = None,
) -> Page[ExampleInfo]:
    # No endpoint returns unconfirmed/withdrawn examples, including from old versions.
    query = eligible_query()
    if example_set_version_id is not None:
        if session.get(ExampleSetVersion, example_set_version_id) is None:
            raise AppError(ErrorCode.NOT_FOUND, 404)
        query = query.join(ExampleSetMember, ExampleSetMember.example_id == Example.id).where(
            ExampleSetMember.example_set_version_id == example_set_version_id
        )
    rows = session.scalars(paging.apply(query.order_by(Example.id.desc())))
    return paging.wrap(
        [ExampleInfo.model_validate(row) for row in rows], count_rows(session, query)
    )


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
