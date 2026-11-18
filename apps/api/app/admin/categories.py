"""Category catalog. Edits stay in the working copy until a gated activation.

`code` is chosen once. Unclassified cannot be renamed or archived. A category that is not
in the active snapshot is absent from classification, filters and digests; its old results
stay on the threads that already have them.
"""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.access import load_access
from app.admin.auth import AdminUser, AppSettings, CurrentUser, DbSession
from app.admin.common import conflict
from app.core.errors import AppError, ErrorCode
from app.learning.audit import record
from app.learning.catalog import official_codes
from app.learning.configs import begin_settings_change, finish_settings_change
from app.models import Category, PriorityRule
from app.models.category import UNCLASSIFIED_CODE
from app.models.enums import Priority

Code = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$", min_length=1, max_length=64)]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]


class CategoryItem(BaseModel):
    id: int
    code: str
    name: str
    name_zh: str
    description_en: str
    description_zh: str
    sort_order: int
    archived: bool
    # Present in the configuration that classification is using now.
    active: bool
    reserved: bool


class CategoryCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: Code
    name: Label
    name_zh: Label
    description_en: Description = ""
    description_zh: Description = ""


class CategoryUpdate(BaseModel):
    """Fields left out stay as they are. `code` is not editable."""

    model_config = ConfigDict(extra="forbid")

    name: Label | None = None
    name_zh: Label | None = None
    description_en: Description | None = None
    description_zh: Description | None = None
    sort_order: Annotated[int, Field(ge=0)] | None = None


class CategoryOrder(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Every category id, archived ones included, in the new display order.
    ids: list[Annotated[int, Field(ge=1)]]


def _item(category: Category, active: set[str]) -> CategoryItem:
    return CategoryItem(
        id=category.id,
        code=category.code,
        name=category.name,
        name_zh=category.name_zh,
        description_en=category.description_en,
        description_zh=category.description_zh,
        sort_order=category.sort_order,
        archived=category.archived_at is not None,
        active=category.code in active,
        reserved=category.code == UNCLASSIFIED_CODE,
    )


def _get(session: Session, category_id: int) -> Category:
    category = session.get(Category, category_id, with_for_update=True)
    if category is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    return category


def _finish(session: Session, settings: AppSettings, user_id: int) -> None:
    finish_settings_change(session, settings, user_id)


router = APIRouter(prefix="/api/categories")


@router.get("", response_model=list[CategoryItem])
def list_categories(user: CurrentUser, session: DbSession) -> list[CategoryItem]:
    active = official_codes(session)
    rows = list(session.scalars(select(Category).order_by(Category.sort_order, Category.id)))
    access = load_access(session, user)
    if access.category_ids is not None:
        rows = [row for row in rows if row.id in access.category_ids]
    return [_item(row, active) for row in rows]


@router.post("", response_model=CategoryItem, status_code=201)
def create_category(
    body: CategoryCreate, user: AdminUser, session: DbSession, settings: AppSettings
) -> CategoryItem:
    begin_settings_change(session, settings)
    if body.code == UNCLASSIFIED_CODE:
        raise conflict("category_reserved")
    last = session.scalar(select(func.max(Category.sort_order))) or 0
    category = Category(
        code=body.code,
        name=body.name,
        name_zh=body.name_zh,
        description_en=body.description_en,
        description_zh=body.description_zh,
        sort_order=last + 1,
    )
    session.add(category)
    try:
        session.flush()
    except IntegrityError:
        raise conflict("category_exists") from None
    session.add(PriorityRule(category_id=category.id, priority=Priority.MEDIUM))
    finish_settings_change(session, settings, user.id)
    record(
        session,
        actor_id=user.id,
        action="category_created",
        subject_type="category",
        subject_id=category.id,
        after={"code": category.code},
    )
    session.commit()
    return _item(category, official_codes(session))


@router.put("/order", response_model=list[CategoryItem])
def reorder_categories(
    body: CategoryOrder, user: AdminUser, session: DbSession, settings: AppSettings
) -> list[CategoryItem]:
    begin_settings_change(session, settings)
    rows = list(session.scalars(select(Category).order_by(Category.id).with_for_update()))
    if sorted(body.ids) != sorted(row.id for row in rows) or len(body.ids) != len(set(body.ids)):
        raise conflict("category_order")
    by_id = {row.id: row for row in rows}
    for position, category_id in enumerate(body.ids):
        by_id[category_id].sort_order = position
    _finish(session, settings, user.id)
    record(
        session,
        actor_id=user.id,
        action="category_reordered",
        subject_type="category",
        after={"ids": body.ids},
    )
    session.commit()
    active = official_codes(session)
    ordered = sorted(rows, key=lambda row: (row.sort_order, row.id))
    return [_item(row, active) for row in ordered]


@router.patch("/{category_id}", response_model=CategoryItem)
def update_category(
    category_id: int,
    body: CategoryUpdate,
    user: AdminUser,
    session: DbSession,
    settings: AppSettings,
) -> CategoryItem:
    begin_settings_change(session, settings)
    category = _get(session, category_id)
    changes = body.model_dump(include=body.model_fields_set)
    renaming = "name" in changes or "name_zh" in changes
    if category.code == UNCLASSIFIED_CODE and renaming:
        raise conflict("category_reserved")
    for name, value in changes.items():
        setattr(category, name, value)
    try:
        session.flush()
    except IntegrityError:
        raise conflict("category_exists") from None
    _finish(session, settings, user.id)
    record(
        session,
        actor_id=user.id,
        action="category_updated",
        subject_type="category",
        subject_id=category.id,
        after=changes,
    )
    session.commit()
    return _item(category, official_codes(session))


@router.post("/{category_id}/archive", response_model=CategoryItem)
def archive_category(
    category_id: int, user: AdminUser, session: DbSession, settings: AppSettings
) -> CategoryItem:
    begin_settings_change(session, settings)
    category = _get(session, category_id)
    if category.code == UNCLASSIFIED_CODE:
        raise conflict("category_reserved")
    if category.archived_at is not None:
        raise conflict("category_archived")
    category.archived_at = datetime.now(UTC)
    _finish(session, settings, user.id)
    record(
        session,
        actor_id=user.id,
        action="category_archived",
        subject_type="category",
        subject_id=category.id,
        after={"code": category.code},
    )
    session.commit()
    return _item(category, official_codes(session))
