"""Suggestion review APIs; accepting a proposal changes only a candidate snapshot."""

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, StringConstraints, field_validator
from sqlalchemy import select

from app.admin.auth import AdminUser, AppSettings, CurrentUser, DbSession
from app.admin.common import Page, PageQuery, count_rows
from app.admin.examples import ExampleInfo
from app.core.errors import AppError, ErrorCode
from app.learning.examples import eligible_query
from app.learning.redaction import readable
from app.learning.suggestions import (
    accept_suggestion,
    mine_suggestions,
    reject_suggestion,
    revoke_suggestion,
)
from app.models import Example, Suggestion

Kind = Literal["domain_filter", "category_hint", "cleaning_rule", "distinction"]
Status = Literal["pending", "accepted", "rejected", "stale", "revoked"]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class SuggestionInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: Kind
    status: Status
    proposal_hash: str
    payload: dict[str, Any]
    evidence: list[dict[str, Any]]
    support_count: int
    window_start: datetime
    window_end: datetime
    created_at: datetime
    refreshed_at: datetime
    decided_by_id: int | None
    decided_at: datetime | None
    decision_note: str | None
    accepted_payload: dict[str, Any] | None
    effective_config_id: int | None
    filter_entry_id: int | None
    revoked_by_id: int | None
    revoked_at: datetime | None
    revocation_note: str | None


class SuggestionDetail(SuggestionInfo):
    examples: list[ExampleInfo]


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: Note | None = None

    @field_validator("note", mode="before")
    @classmethod
    def normalize_note(cls, value: Any) -> Any:
        return readable(value) if isinstance(value, str) else value


class AcceptRequest(DecisionRequest):
    # Only an administrator can write the distinction instruction, never a mail reason.
    rule: Note | None = None

    @field_validator("rule", mode="before")
    @classmethod
    def normalize_rule(cls, value: Any) -> Any:
        return readable(value) if isinstance(value, str) else value


router = APIRouter(prefix="/api/suggestions")


@router.get("", response_model=Page[SuggestionInfo])
def suggestions(
    user: CurrentUser,
    session: DbSession,
    paging: PageQuery,
    kind: Kind | None = None,
    status: Status | None = None,
) -> Page[SuggestionInfo]:
    query = select(Suggestion)
    if kind is not None:
        query = query.where(Suggestion.kind == kind)
    if status is not None:
        query = query.where(Suggestion.status == status)
    rows = session.scalars(
        paging.apply(query.order_by(Suggestion.created_at.desc(), Suggestion.id.desc()))
    )
    return paging.wrap(
        [SuggestionInfo.model_validate(row) for row in rows], count_rows(session, query)
    )


@router.post("/mine", response_model=dict[str, int])
def mine(user: AdminUser, session: DbSession, settings: AppSettings) -> dict[str, int]:
    result = mine_suggestions(session, settings, user_id=user.id)
    session.commit()
    return result


@router.get("/{suggestion_id}", response_model=SuggestionDetail)
def suggestion(suggestion_id: int, user: CurrentUser, session: DbSession) -> SuggestionDetail:
    row = session.get(Suggestion, suggestion_id)
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    ids = {e["example_id"] for e in row.evidence if e.get("example_id") is not None}
    examples = session.scalars(
        eligible_query().where(Example.id.in_(ids)).order_by(Example.id).limit(5)
    )
    return SuggestionDetail(
        **SuggestionInfo.model_validate(row).model_dump(),
        examples=[ExampleInfo.model_validate(e) for e in examples],
    )


@router.post("/{suggestion_id}/accept", response_model=SuggestionInfo)
def accept(
    suggestion_id: int,
    user: AdminUser,
    session: DbSession,
    settings: AppSettings,
    body: AcceptRequest | None = None,
) -> SuggestionInfo:
    body = body or AcceptRequest()
    row = accept_suggestion(
        session, suggestion_id, settings=settings, user_id=user.id, rule=body.rule, note=body.note
    )
    from app.learning.audit import record

    record(
        session,
        actor_id=user.id,
        action="suggestion_accepted",
        subject_type="suggestion",
        subject_id=suggestion_id,
    )
    result = SuggestionInfo.model_validate(row)
    session.commit()
    return result


@router.post("/{suggestion_id}/reject", response_model=SuggestionInfo)
def reject(
    suggestion_id: int,
    user: AdminUser,
    session: DbSession,
    body: DecisionRequest | None = None,
) -> SuggestionInfo:
    row = reject_suggestion(
        session, suggestion_id, user_id=user.id, note=body.note if body else None
    )
    result = SuggestionInfo.model_validate(row)
    session.commit()
    return result


@router.post("/{suggestion_id}/revoke", response_model=SuggestionInfo)
def revoke(
    suggestion_id: int,
    user: AdminUser,
    session: DbSession,
    settings: AppSettings,
    body: DecisionRequest | None = None,
) -> SuggestionInfo:
    """Take an accepted rule out of the next candidate; the active configuration keeps it."""
    row = revoke_suggestion(
        session,
        suggestion_id,
        settings=settings,
        user_id=user.id,
        note=body.note if body else None,
    )
    result = SuggestionInfo.model_validate(row)
    session.commit()
    return result
