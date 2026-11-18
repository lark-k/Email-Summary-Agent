"""Department scopes. Only administrators edit them; they do not change classification."""

from typing import Annotated

import structlog
from fastapi import APIRouter, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from app.admin.auth import AdminUser, DbSession
from app.admin.common import Name, conflict, unique
from app.core.errors import AppError, ErrorCode
from app.learning.audit import record
from app.models import Category, Customer, MailGroup
from app.models.enums import UserRole
from app.models.scope import DepartmentScope
from app.models.user import AppUser

logger = structlog.get_logger(__name__)

Ids = Annotated[list[int], Field(max_length=200)]


class ScopeItem(BaseModel):
    id: int
    name: str
    group_ids: list[int]
    category_ids: list[int]
    customer_ids: list[int]
    user_ids: list[int]


class ScopeWrite(BaseModel):
    """Empty lists leave that side unlimited."""

    model_config = ConfigDict(extra="forbid")

    name: Name
    group_ids: Ids = Field(default_factory=list)
    category_ids: Ids = Field(default_factory=list)
    customer_ids: Ids = Field(default_factory=list)
    user_ids: Ids = Field(default_factory=list)


def _item(scope: DepartmentScope) -> ScopeItem:
    return ScopeItem(
        id=scope.id,
        name=scope.name,
        group_ids=sorted(group.id for group in scope.groups),
        category_ids=sorted(category.id for category in scope.categories),
        customer_ids=sorted(customer.id for customer in scope.customers),
        user_ids=sorted(user.id for user in scope.members),
    )


def _load(session, scope_id: int, *, lock: bool) -> DepartmentScope:
    scope = session.get(
        DepartmentScope,
        scope_id,
        with_for_update=lock,
        options=[
            selectinload(DepartmentScope.groups),
            selectinload(DepartmentScope.categories),
            selectinload(DepartmentScope.customers),
            selectinload(DepartmentScope.members),
        ],
    )
    if scope is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    return scope


def _rows(session, model, ids: list[int], field: str):
    wanted = unique(ids)
    if not wanted:
        return []
    found = list(session.scalars(select(model).where(model.id.in_(wanted))))
    if len(found) != len(set(wanted)):
        raise AppError(ErrorCode.VALIDATION_FAILED, 422, [{"field": field, "code": "unknown"}])
    return found


def _apply(session, scope: DepartmentScope, body: ScopeWrite) -> None:
    scope.name = body.name
    scope.name_key = body.name.lower()
    scope.groups = _rows(session, MailGroup, body.group_ids, "body.group_ids")
    scope.categories = _rows(session, Category, body.category_ids, "body.category_ids")
    scope.customers = _rows(session, Customer, body.customer_ids, "body.customer_ids")
    scope.members = _rows(session, AppUser, body.user_ids, "body.user_ids")


router = APIRouter(prefix="/api/scopes")


@router.get("", response_model=list[ScopeItem])
def list_scopes(user: AdminUser, session: DbSession) -> list[ScopeItem]:
    rows = session.scalars(
        select(DepartmentScope)
        .options(
            selectinload(DepartmentScope.groups),
            selectinload(DepartmentScope.categories),
            selectinload(DepartmentScope.customers),
            selectinload(DepartmentScope.members),
        )
        .order_by(DepartmentScope.name_key, DepartmentScope.id)
    )
    return [_item(row) for row in rows]


@router.post("", response_model=ScopeItem, status_code=201)
def create_scope(body: ScopeWrite, user: AdminUser, session: DbSession) -> ScopeItem:
    scope = DepartmentScope(name=body.name, name_key=body.name.lower())
    session.add(scope)
    _apply(session, scope, body)
    try:
        session.flush()
    except IntegrityError:
        raise conflict("scope_exists") from None
    record(
        session,
        actor_id=user.id,
        action="scope_created",
        subject_type="scope",
        subject_id=scope.id,
        after={"name": scope.name, "users": sorted(member.id for member in scope.members)},
    )
    session.commit()
    logger.info("scope_created", user_id=user.id, scope_id=scope.id)
    return _item(scope)


@router.patch("/{scope_id}", response_model=ScopeItem)
def update_scope(scope_id: int, body: ScopeWrite, user: AdminUser, session: DbSession) -> ScopeItem:
    scope = _load(session, scope_id, lock=True)
    _apply(session, scope, body)
    try:
        session.flush()
    except IntegrityError:
        raise conflict("scope_exists") from None
    record(
        session,
        actor_id=user.id,
        action="scope_updated",
        subject_type="scope",
        subject_id=scope.id,
        after={"name": scope.name},
    )
    session.commit()
    return _item(scope)


@router.delete("/{scope_id}", status_code=204)
def delete_scope(scope_id: int, user: AdminUser, session: DbSession) -> Response:
    scope = _load(session, scope_id, lock=True)
    session.delete(scope)
    record(
        session,
        actor_id=user.id,
        action="scope_deleted",
        subject_type="scope",
        subject_id=scope_id,
        before={"name": scope.name},
    )
    session.commit()
    return Response(status_code=204)


class ScopeUser(BaseModel):
    id: int
    email: str
    name: str | None
    role: UserRole
    enabled: bool


@router.get("/users", response_model=list[ScopeUser])
def list_scope_users(user: AdminUser, session: DbSession) -> list[ScopeUser]:
    """Registered colleagues for the membership picker; administrators only."""
    return [
        ScopeUser(id=row.id, email=row.email, name=row.name, role=row.role, enabled=row.enabled)
        for row in session.scalars(select(AppUser).order_by(AppUser.email, AppUser.id))
    ]
