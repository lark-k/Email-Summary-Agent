"""Admin-only model comparisons and traceable training files."""

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select

from app.admin.auth import AdminUser, AppSettings, DbSession
from app.admin.common import Page, PageQuery, count_rows
from app.admin.datasets import CategoryFilter, search_threads
from app.core.errors import AppError, ErrorCode
from app.learning import training_exports as exports
from app.learning.audit import record
from app.learning.datasets import Line, Partition
from app.models import ModelPrediction, TrainingExport

router = APIRouter(prefix="/api/datasets")
Search = Annotated[str, Query(max_length=200)]
Exclusion = Literal[
    "pending",
    "eval",
    "isolated",
    "missing",
    "expired",
    "disabled",
    "not_frozen",
    "restricted",
    "unsupported",
    "group_limit",
]


class ExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    business_line: Line


class Batch(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    business_line: Line
    created_at: datetime
    created_by_id: int
    data_version: str
    included: int
    excluded: int
    priority: int


class TrainingRow(BaseModel):
    thread_id: int
    subject: str | None
    dataset: Partition
    category: str
    subtype: str | None
    platform_name_zh: str | None
    group_id: int | None
    fold: int | None
    prediction_id: int | None
    predicted_category: str | None
    model_version: str | None
    prediction_source: Literal["live", "reprocess", "eval"] | None
    predicted_at: datetime | None
    disagrees: bool
    reason: Exclusion | None
    position: int | None


class Disagreements(Page[TrainingRow]):
    versions: list[str]
    compared: int
    mismatches: int


class Selection(Page[TrainingRow]):
    batch: Batch | None
    included: int
    priority: int
    reasons: dict[Exclusion, int]


def _page(session, rows, query, paging, q, category, *order):
    c = rows.c
    query = search_threads(query, c, q)
    if category:
        query = query.where(c.category == category)
    records = session.execute(paging.apply(query.order_by(*order))).mappings()
    return dict(
        items=[TrainingRow.model_validate(row) for row in records],
        page=paging.page,
        page_size=paging.page_size,
        total=count_rows(session, query),
    )


@router.get("/disagreements")
def disagreements(
    session: DbSession,
    user: AdminUser,
    settings: AppSettings,
    paging: PageQuery,
    business_line: Line,
    category: CategoryFilter | None = None,
    predicted: CategoryFilter | None = None,
    model_version: Annotated[str, Query(min_length=1, max_length=512)] | None = None,
    q: Search = "",
) -> Disagreements:
    rows = exports.candidates(
        session, user, business_line, settings.eval_max_messages, version=model_version
    )
    c = rows.c
    query = select(rows).where(c.disagrees)
    if predicted:
        query = query.where(c.predicted_category == predicted)
    versions = session.scalars(
        select(ModelPrediction.model_version)
        .where(ModelPrediction.workflow == business_line)
        .group_by(ModelPrediction.model_version)
        .order_by(func.max(ModelPrediction.id).desc())
    )
    compared, mismatches = session.execute(
        select(func.count(c.prediction_id), func.count().filter(c.disagrees))
    ).one()
    return Disagreements(
        **_page(session, rows, query, paging, q, category, c.predicted_at.desc(), c.thread_id),
        versions=list(versions),
        compared=compared,
        mismatches=mismatches,
    )


@router.get("/training-exports")
def batches(
    session: DbSession, user: AdminUser, business_line: Line, paging: PageQuery
) -> Page[Batch]:
    query = select(TrainingExport).where(TrainingExport.business_line == business_line)
    page = paging.apply(query.order_by(TrainingExport.id.desc()))
    return paging.wrap(
        [Batch.model_validate(row) for row in session.scalars(page)], count_rows(session, query)
    )


def _batch(session, line, batch_id) -> TrainingExport:
    batch = session.get(TrainingExport, batch_id) if 0 < batch_id < 2**63 else None
    if not batch or batch.business_line != line:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    return batch


@router.get("/training-exports/rows")
def selection(
    session: DbSession,
    user: AdminUser,
    settings: AppSettings,
    paging: PageQuery,
    business_line: Line,
    batch_id: int | None = None,
    category: CategoryFilter | None = None,
    q: Search = "",
    outcome: Literal["included", "excluded", "priority"] | None = None,
    reason: Exclusion | None = None,
) -> Selection:
    batch = _batch(session, business_line, batch_id) if batch_id is not None else None
    rows = (
        exports.archived(batch)
        if batch
        else exports.candidates(session, user, business_line, settings.eval_max_messages)
    )
    c = rows.c
    # Filters only narrow the on-screen checklist. Counts always describe the whole file.
    reasons = {}
    included = priority = 0
    for key, count, errors in session.execute(
        select(c.reason, func.count(), func.count().filter(c.disagrees)).group_by(c.reason)
    ):
        if key is None:
            included, priority = count, errors
        else:
            reasons[key] = count
    query = select(rows)
    if outcome in ("included", "priority"):
        query = query.where(c.reason.is_(None))
        if outcome == "priority":
            query = query.where(c.disagrees)
    elif outcome == "excluded":
        query = query.where(c.reason.is_not(None))
    if reason:
        query = query.where(c.reason == reason)
    return Selection(
        **_page(session, rows, query, paging, q, category, *exports.file_order(c)),
        batch=Batch.model_validate(batch) if batch else None,
        included=included,
        priority=priority,
        reasons=reasons,
    )


def _download(batch, content, *, manifest=False):
    name = f"{batch.business_line}-train-{batch.id}-{batch.data_version[:12]}"
    if manifest:
        name += "-manifest"
    return Response(
        content=content,
        media_type="application/x-ndjson",
        headers={
            "Content-Disposition": f'attachment; filename="{name}.jsonl"',
            "Cache-Control": "no-store",
            "X-Training-Export-Id": str(batch.id),
            "X-Training-Data-Version": batch.data_version,
        },
    )


@router.post("/training-exports")
def export_training(
    body: ExportRequest, session: DbSession, user: AdminUser, settings: AppSettings
) -> Response:
    batch, content = exports.create_export(
        session, user, body.business_line, settings.eval_max_messages
    )
    session.commit()
    return _download(batch, content)


@router.get("/training-exports/{batch_id}/file")
def download_training(
    batch_id: int, business_line: Line, session: DbSession, user: AdminUser, settings: AppSettings
) -> Response:
    batch = _batch(session, business_line, batch_id)
    content = exports.reproduce(session, user, batch, settings.eval_max_messages)
    record(
        session,
        actor_id=user.id,
        action="training_downloaded",
        subject_type="training_export",
        subject_id=batch.id,
    )
    session.commit()
    return _download(batch, content)


@router.get("/training-exports/{batch_id}/manifest")
def download_manifest(
    batch_id: int, business_line: Line, session: DbSession, user: AdminUser
) -> Response:
    batch = _batch(session, business_line, batch_id)
    return _download(batch, exports.manifest(session, batch), manifest=True)
