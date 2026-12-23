"""Labeling work is granted explicitly, independently of department membership."""

from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy import or_, select, tuple_
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.learning.annotations import AnnotationRequest, conflict, create_annotation
from app.learning.audit import record
from app.learning.isolation import lock_confirmation_changes
from app.models import (
    Annotation,
    AnnotationAssignment,
    AnnotationBatch,
    AnnotationDecision,
    AppUser,
    Thread,
)
from app.models.enums import DigestLanguage, UserRole


def suggested_name(
    batches: Sequence[AnnotationBatch], settings: Settings, language: DigestLanguage
) -> str:
    """Use the console's business day and keep counting even after a rename."""
    today = datetime.now(settings.tz).date()
    number = 1 + sum(batch.created_at.astimezone(settings.tz).date() == today for batch in batches)
    names = {batch.name for batch in batches}
    while True:
        suffix = f"第 {number} 批" if language == DigestLanguage.ZH_CN else f"Batch {number}"
        name = f"{today} {suffix}"
        if name not in names:
            return name
        number += 1


def _existing_batch(session: Session, batch_id: int) -> AnnotationBatch:
    batch = session.get(AnnotationBatch, batch_id, with_for_update=True)
    if batch is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    return batch


def _require_unused_name(session: Session, name: str) -> None:
    if session.scalar(select(AnnotationBatch.id).where(AnnotationBatch.name == name)):
        raise conflict("annotation_batch_exists")


def rename_batch(session: Session, batch_id: int, name: str, *, actor_id: int) -> AnnotationBatch:
    lock_confirmation_changes(session)
    batch = _existing_batch(session, batch_id)
    if batch.name != name:
        _require_unused_name(session, name)
        previous = batch.name
        batch.name = name
        record(
            session,
            actor_id=actor_id,
            action="annotation_batch_renamed",
            subject_type="annotation_batch",
            subject_id=batch.id,
            before={"name": previous},
            after={"name": name},
        )
    return batch


def _check_assignees(session: Session, ids: list[int]) -> None:
    users = session.scalars(
        select(AppUser.id)
        .where(AppUser.id.in_(ids), AppUser.enabled.is_(True), AppUser.role == UserRole.ANNOTATOR)
        .order_by(AppUser.id)
        .with_for_update(read=True)
    )
    if set(users) != set(ids):
        raise conflict("assignee_unavailable")


def _grant(
    session: Session,
    *,
    batch_id: int,
    thread_ids: list[int],
    assignee_ids: list[int],
    actor_id: int,
) -> list[AnnotationAssignment]:
    existing = set(
        session.execute(
            select(AnnotationAssignment.thread_id, AnnotationAssignment.assignee_id).where(
                AnnotationAssignment.batch_id == batch_id,
                AnnotationAssignment.thread_id.in_(thread_ids),
                AnnotationAssignment.assignee_id.in_(assignee_ids),
                AnnotationAssignment.released_at.is_(None),
            )
        )
    )
    rows = [
        AnnotationAssignment(
            thread_id=thread_id,
            batch_id=batch_id,
            assignee_id=owner,
            assigned_by_id=actor_id,
        )
        for thread_id in dict.fromkeys(thread_ids)
        for owner in dict.fromkeys(assignee_ids)
        if (thread_id, owner) not in existing
    ]
    session.add_all(rows)
    session.flush()
    return rows


def assign(
    session: Session,
    *,
    actor: AppUser,
    settings: Settings,
    batch: str | None,
    batch_id: int | None,
    thread_ids: list[int],
    assignee_ids: list[int],
) -> tuple[AnnotationBatch, list[AnnotationAssignment]]:
    # Use the same transaction boundary as submissions and thread merges.
    lock_confirmation_changes(session)
    _check_assignees(session, assignee_ids)
    labeled = select(AnnotationDecision.thread_id).where(
        AnnotationDecision.field == "business_label"
    )
    found = session.scalars(
        select(Thread.id)
        .where(
            Thread.id.in_(thread_ids),
            or_(Thread.last_customer_message_at.is_not(None), Thread.id.in_(labeled)),
        )
        .order_by(Thread.id)
        .with_for_update()
    )
    if set(found) != set(thread_ids):
        raise AppError(ErrorCode.NOT_FOUND, 404)
    if batch_id is not None:
        group = _existing_batch(session, batch_id)
    else:
        # The preview can be stale when another administrator submits first.
        # Resolve the actual name under the assignment lock, never implicitly append.
        if batch is None:
            batch = suggested_name(
                session.scalars(select(AnnotationBatch)).all(), settings, actor.language
            )
        else:
            _require_unused_name(session, batch)
        group = AnnotationBatch(name=batch)
        session.add(group)
        session.flush()
    rows = _grant(
        session,
        actor_id=actor.id,
        batch_id=group.id,
        thread_ids=thread_ids,
        assignee_ids=assignee_ids,
    )
    if rows:
        record(
            session,
            actor_id=actor.id,
            action="annotation_assigned",
            subject_type="annotation_assignment",
            after={
                "batch_id": group.id,
                "batch": group.name,
                "ids": [r.id for r in rows],
                "assignee_ids": assignee_ids,
            },
        )
    return group, rows


def reassign(
    session: Session,
    *,
    actor_id: int,
    assignment_ids: list[int],
    assignee_id: int,
) -> list[AnnotationAssignment]:
    """Close the old grants. Never transfer an author's vote or give the new owner credit."""
    lock_confirmation_changes(session)
    _check_assignees(session, [assignee_id])
    rows = list(
        session.scalars(
            select(AnnotationAssignment)
            .where(
                AnnotationAssignment.id.in_(assignment_ids),
                AnnotationAssignment.released_at.is_(None),
            )
            .order_by(AnnotationAssignment.id)
            .with_for_update()
        )
    )
    if len(rows) != len(set(assignment_ids)):
        raise conflict("assignment_changed")
    # Reject the entire transfer if two passes would collapse into one.
    keys = {(r.batch_id, r.thread_id) for r in rows}
    existing = select(AnnotationAssignment.id).where(
        AnnotationAssignment.assignee_id == assignee_id,
        AnnotationAssignment.released_at.is_(None),
        tuple_(
            AnnotationAssignment.batch_id,
            AnnotationAssignment.thread_id,
        ).in_(keys),
    )
    if len(keys) != len(rows) or session.scalar(existing.limit(1)) is not None:
        raise conflict("assignment_duplicate")
    created = [
        AnnotationAssignment(
            thread_id=row.thread_id,
            batch_id=row.batch_id,
            assignee_id=assignee_id,
            assigned_by_id=actor_id,
        )
        for row in rows
    ]
    now = datetime.now(UTC)
    for row in rows:
        row.released_at = now
    session.add_all(created)
    session.flush()
    record(
        session,
        actor_id=actor_id,
        action="annotation_reassigned",
        subject_type="annotation_assignment",
        before={"ids": [r.id for r in rows], "assignee_ids": [r.assignee_id for r in rows]},
        after={"ids": [r.id for r in created], "assignee_id": assignee_id},
    )
    return created


def assigned_task(
    session: Session, assignment_id: int, user_id: int, *, writing: bool = False
) -> AnnotationAssignment:
    row = session.scalar(
        select(AnnotationAssignment)
        .where(
            AnnotationAssignment.id == assignment_id,
            AnnotationAssignment.assignee_id == user_id,
            AnnotationAssignment.released_at.is_(None),
        )
        .with_for_update(read=not writing)
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    return row


def own_label(session: Session, row: AnnotationAssignment) -> Annotation | None:
    return session.scalar(
        select(Annotation).where(
            Annotation.thread_id == row.thread_id,
            Annotation.created_by_id == row.assignee_id,
            Annotation.field == "business_label",
            Annotation.status == "active",
        )
    )


def submit(
    session: Session,
    assignment_id: int,
    body: AnnotationRequest,
    *,
    user_id: int,
    settings: Settings,
) -> AnnotationAssignment:
    if body.field != "business_label":
        raise AppError(ErrorCode.FORBIDDEN, 403)
    lock_confirmation_changes(session)
    row = assigned_task(session, assignment_id, user_id, writing=True)
    previous = own_label(session, row)
    # Reuse an identical choice to preserve adjudications and avoid duplicate votes on retries.
    if previous and (previous.is_license, previous.new_value, previous.reason) == (
        body.is_license,
        body.value,
        body.reason,
    ):
        annotation = previous
    else:
        annotation = create_annotation(
            session, row.thread_id, body, user_id=user_id, settings=settings
        )
    if row.annotation_id != annotation.id:
        row.annotation_id = annotation.id
        record(
            session,
            actor_id=user_id,
            action="annotation_submitted",
            subject_type="annotation_assignment",
            subject_id=row.id,
            after={"annotation_id": annotation.id},
        )
    return row


def merge_assignments(session: Session, target_id: int, other_ids: list[int]) -> None:
    """Keep grants through a late thread merge without double-counting the same pass."""
    tasks = session.scalars(
        select(AnnotationAssignment)
        .where(AnnotationAssignment.thread_id.in_([target_id, *other_ids]))
        .order_by(AnnotationAssignment.id)
        .with_for_update()
    ).all()
    if not tasks:
        return
    kept: dict[tuple[int, int], AnnotationAssignment] = {}
    for row in tasks:
        if row.released_at:
            continue
        key = (row.assignee_id, row.batch_id)
        if prior := kept.get(key):
            prior.annotation_id = row.annotation_id or prior.annotation_id
            row.released_at = datetime.now(UTC)
        else:
            kept[key] = row
    session.flush()
    for row in tasks:
        row.thread_id = target_id
