"""One selection for preview, disagreement review and both offline training files."""

import hashlib
import json
from io import BytesIO

from sqlalchemy import case, func, insert, literal, select
from sqlalchemy.orm import Session

from app.learning.annotations import conflict
from app.learning.audit import record
from app.learning.datasets import Line, members
from app.learning.history_baselines import LICENSE
from app.learning.isolation import held_out_threads, lock_confirmation_changes
from app.models import (
    Annotation,
    AnnotationConfirmation,
    AppUser,
    Category,
    Message,
    ModelPrediction,
    Thread,
    TrainingExport,
    TrainingExportItem,
)
from app.models.enums import CategoryCode

# Persist only identifiers, targets and decisions, even for excluded inputs.
_FIELDS = (
    "thread_id",
    "annotation_id",
    "confirmation_id",
    "group_id",
    "fold",
    "dataset",
    "category",
    "subtype",
    "prediction_id",
    "reason",
)


def _latest(line: Line, version: str | None):
    # Header merges move messages and annotations, not immutable predictions.
    # Rank *before* testing for a disagreement so an older error cannot mask a correction.
    p = ModelPrediction
    thread = func.coalesce(Message.thread_id, Annotation.thread_id, p.thread_id)
    query = (
        select(
            thread.label("thread_id"),
            p.id.label("prediction_id"),
            func.row_number()
            .over(partition_by=thread, order_by=(p.created_at.desc(), p.id.desc()))
            .label("rank"),
        )
        .select_from(p)
        .outerjoin(Message, Message.id == p.message_id)
        .outerjoin(AnnotationConfirmation, AnnotationConfirmation.id == p.confirmation_id)
        .outerjoin(Annotation, Annotation.id == AnnotationConfirmation.annotation_id)
        .where(p.workflow == line)
    )
    if version is not None:
        query = query.where(p.model_version == version)
    ranked = query.subquery()
    return select(ranked.c.thread_id, ranked.c.prediction_id).where(ranked.c.rank == 1).subquery()


def _predictions(query, prediction_id, category):
    p = ModelPrediction
    return query.outerjoin(p, p.id == prediction_id).add_columns(
        p.predicted_category,
        p.model_version,
        p.created_at.label("predicted_at"),
        p.source.label("prediction_source"),
        func.coalesce(p.predicted_category != category, False).label("disagrees"),
    )


def candidates(
    session: Session,
    user: AppUser,
    line: Line,
    limit: int,
    *,
    version: str | None = None,
    include_text: bool = False,
):
    """One row per applicable final decision. Only eligible rows can return input text."""
    data = members(session, user, line, limit=limit, include_text=include_text)
    c = data.c
    latest = _latest(line, version)
    supported = LICENSE if line == "license" else tuple(code.value for code in CategoryCode)
    reason = case(
        (c.dataset != "train", c.dataset),
        (c.held.is_(True) | c.thread_id.in_(held_out_threads()), "eval"),
        (c.availability != "available", c.availability),
        (~c.category.in_(supported), "unsupported"),
        (c.group_id > 2**31 - 1, "group_limit"),
    )
    query = (
        select(
            c.thread_id,
            c.annotation_id,
            c.confirmation_id,
            c.group_id,
            c.fold,
            c.dataset,
            c.category,
            c.subtype,
            c.platform_name_zh,
            c.subject,
            latest.c.prediction_id,
            reason.label("reason"),
            literal(None).label("position"),
        )
        .select_from(data)
        .outerjoin(latest, latest.c.thread_id == c.thread_id)
    )
    if include_text:
        query = query.add_columns(case((reason.is_(None), c.parts)).label("parts"))
    return _predictions(query, latest.c.prediction_id, c.category).subquery()


def archived(batch: TrainingExport):
    """Only the subject comes from the current mailbox. Decisions belong to the batch."""
    item = TrainingExportItem
    query = (
        select(
            *[getattr(item, key) for key in _FIELDS],
            item.position,
            Thread.subject,
            Category.name_zh.label("platform_name_zh"),
        )
        .select_from(item)
        .outerjoin(Thread, Thread.id == item.thread_id)
        .outerjoin(Category, Category.name == item.subtype)
        .where(item.batch_id == batch.id)
    )
    return _predictions(query, item.prediction_id, item.category).subquery()


def file_order(c):
    return c.reason.is_not(None), c.disagrees.desc(), c.thread_id


def _jsonl(obj: dict) -> bytes:
    return (
        json.dumps(obj, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n"
    ).encode()


def _example(row, line: Line) -> bytes:
    # The offline readers whitelist their own features. Never include model scores,
    # labels from other annotators, review notes, mailbox addresses or internal replies.
    parts = [part.strip() for part in row.parts]
    data = {
        "key": str(row.thread_id),
        "subject": row.subject or "",
        "label": row.category,
        "group": row.group_id,
        "subtype": row.subtype or "",
    }
    if line == "license":
        data.update(opening=parts[0], replies=parts[1:], fold=row.fold)
    else:
        data.update(messages=[{"opening": part} for part in parts])
    return _jsonl(data)


def create_export(
    session: Session, user: AppUser, line: Line, limit: int
) -> tuple[TrainingExport, bytes]:
    """Build the file and its text-free manifest from the same database snapshot."""
    lock_confirmation_changes(session)
    rows = candidates(session, user, line, limit, include_text=True)
    output = BytesIO()
    items = []
    included = priority = 0
    for row in session.execute(select(rows).order_by(*file_order(rows.c))).mappings():
        position = None
        if row.reason is None:
            output.write(_example(row, line))
            included += 1
            priority += int(row.disagrees)
            position = included
        items.append({**{key: row[key] for key in _FIELDS}, "position": position})
    if not included:
        raise conflict("no_training_examples")
    content = output.getvalue()
    batch = TrainingExport(
        business_line=line,
        data_version=hashlib.sha256(content).hexdigest(),
        included=included,
        excluded=len(items) - included,
        priority=priority,
        created_by_id=user.id,
    )
    session.add(batch)
    session.flush()
    session.execute(insert(TrainingExportItem.__table__).values(batch_id=batch.id), items)
    record(
        session,
        actor_id=user.id,
        action="training_exported",
        subject_type="training_export",
        subject_id=batch.id,
        after={
            "business_line": line,
            "data_version": batch.data_version,
            "included": included,
            "excluded": batch.excluded,
            "priority": priority,
        },
    )
    return batch, content


def reproduce(session: Session, user: AppUser, batch: TrainingExport, limit: int) -> bytes:
    """Replay the original order, never bypass current retention or use restrictions."""
    lock_confirmation_changes(session)
    current = candidates(session, user, batch.business_line, limit, include_text=True)
    item = TrainingExportItem
    query = (
        select(current)
        .join(item, item.confirmation_id == current.c.confirmation_id)
        .where(
            item.batch_id == batch.id,
            item.position.is_not(None),
            item.thread_id == current.c.thread_id,
            current.c.reason.is_(None),
        )
        .order_by(item.position)
    )
    content = b"".join(_example(row, batch.business_line) for row in session.execute(query))
    if hashlib.sha256(content).hexdigest() != batch.data_version:
        raise conflict("training_data_changed")
    return content


def manifest(session: Session, batch: TrainingExport) -> bytes:
    """File positions are one-based. Null positions are the explicit exclusion list."""
    rows = archived(batch)
    return b"".join(
        _jsonl(
            {
                "batch_id": batch.id,
                "business_line": batch.business_line,
                "data_version": batch.data_version,
                "position": row.position,
                "predicted_category": row.predicted_category,
                "model_version": row.model_version,
                **{key: row[key] for key in _FIELDS},
            }
        )
        for row in session.execute(select(rows).order_by(*file_order(rows.c))).mappings()
    )
