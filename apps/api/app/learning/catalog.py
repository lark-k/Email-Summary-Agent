"""The category catalog classification, digests and filters are allowed to use.

The working copy can contain a category before it is activated, and can mark one archived
before that change is activated. Official reads follow the active snapshot. With no
snapshot yet, every category that is not archived is official.
"""

from collections.abc import Mapping
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.learning.configs import active_config
from app.llm.base import CategoryInput
from app.models import Category


def category_input(row: Mapping[str, Any]) -> CategoryInput:
    """One snapshot category. Older snapshots have no Chinese name or sort order."""
    return CategoryInput(
        code=str(row["code"]),
        name=str(row["name"]),
        description=str(row.get("description") or ""),
        description_zh=str(row.get("description_zh") or ""),
    )


def offered_categories(session: Session, effective: Any | None) -> tuple[CategoryInput, ...]:
    """Categories a model call may return, with the description from the active snapshot."""
    if effective is None:
        effective = active_config(session)
    if effective is not None:
        return tuple(category_input(row) for row in effective.snapshot["pipeline"]["categories"])
    rows = session.scalars(
        select(Category)
        .where(Category.archived_at.is_(None))
        .order_by(Category.sort_order, Category.id)
    )
    return tuple(
        CategoryInput(
            code=row.code,
            name=row.name,
            description=row.description_en,
            description_zh=row.description_zh,
        )
        for row in rows
    )


def official_categories(session: Session) -> list[Category]:
    """Categories that participate in classification, filters and digests right now."""
    rows = list(session.scalars(select(Category).order_by(Category.sort_order, Category.id)))
    active = active_config(session)
    if active is None:
        return [row for row in rows if row.archived_at is None]
    by_id = {row.id: row for row in rows}
    return [
        by_id[int(item["id"])]
        for item in active.snapshot["pipeline"]["categories"]
        if int(item["id"]) in by_id
    ]


def official_codes(session: Session) -> set[str]:
    return {row.code for row in official_categories(session)}


def introduced_codes(active: Mapping[str, Any], candidate: Mapping[str, Any]) -> tuple[str, ...]:
    """Category codes the candidate snapshot adds to the active catalog."""
    current = {str(row["code"]) for row in active["pipeline"]["categories"]}
    return tuple(
        str(row["code"])
        for row in candidate["pipeline"]["categories"]
        if str(row["code"]) not in current
    )
