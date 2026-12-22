"""Confirm final labels against a permanent group assignment."""

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.learning.annotations import conflict, lock_thread
from app.learning.isolation import (
    Purpose,
    digest,
    input_fingerprints,
    invalidate_confirmations,
    lock_confirmation_changes,
)
from app.learning.partitions import Sample, assign_groups
from app.models import (
    Annotation,
    AnnotationConfirmation,
    AnnotationDecision,
    Category,
    Classification,
    DatasetGroup,
    Message,
    Thread,
)
from app.models.category import UNCLASSIFIED_CODE


def _get(session: Session, annotation_id: int) -> tuple[Annotation, Thread]:
    lock_confirmation_changes(session)
    annotation = session.get(Annotation, annotation_id)
    if annotation is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    thread = lock_thread(session, annotation.thread_id)
    session.refresh(annotation)
    if annotation.status != "active":
        raise conflict("annotation_not_active")
    if not session.scalar(
        select(AnnotationDecision.id).where(AnnotationDecision.annotation_id == annotation.id)
    ):
        raise conflict("annotation_not_final_correction")
    return annotation, thread


def _input(session: Session, thread: Thread) -> tuple[str, dict, str]:
    classification = session.scalar(
        select(Classification)
        .where(Classification.thread_id == thread.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    category = (
        session.get(Category, classification.category_id)
        if classification and classification.category_id
        else None
    )
    members = session.scalars(
        select(Message)
        .where(Message.thread_id == thread.id)
        .order_by(Message.internal_date, Message.dedup_key)
        .execution_options(populate_existing=True)
    ).all()
    if not members:
        raise conflict("annotation_input_unavailable")
    return category.code if category else UNCLASSIFIED_CODE, *partition_input(thread, members)


def partition_input(thread: Thread, members: list[Message]) -> tuple[dict, str]:
    """Use the same first message and fingerprints for bulk and interactive labels."""
    fingerprints = input_fingerprints(thread, members)
    identity = (
        f"gmail:{thread.gmail_thread_id}"
        if thread.gmail_thread_id
        else f"message:{min(members, key=lambda m: (m.internal_date, m.dedup_key)).dedup_key}"
    )
    return fingerprints, digest(identity)


def _active(session: Session, thread_id: int) -> list[AnnotationConfirmation]:
    return list(
        session.scalars(
            select(AnnotationConfirmation)
            .join(Annotation)
            .where(Annotation.thread_id == thread_id, AnnotationConfirmation.active)
            .order_by(AnnotationConfirmation.id)
        )
    )


def _record(
    session: Session,
    annotation: Annotation,
    *,
    category: str,
    fingerprints: dict,
    group: DatasetGroup,
    user_id: int,
) -> AnnotationConfirmation:
    previous = session.scalar(
        select(AnnotationConfirmation)
        .where(AnnotationConfirmation.annotation_id == annotation.id)
        .order_by(AnnotationConfirmation.id.desc())
    )
    row = new_confirmation(
        annotation, category=category, fingerprints=fingerprints, group=group, user_id=user_id
    )
    row.supersedes_id = previous.id if previous else None
    session.add(row)
    session.flush()
    return row


def new_confirmation(
    annotation: Annotation, *, category: str, fingerprints: dict, group: DatasetGroup, user_id: int
) -> AnnotationConfirmation:
    annotation.confirmation_status = "confirmed"
    annotation.purpose = group.purpose
    return AnnotationConfirmation(
        annotation_id=annotation.id,
        category=category,
        fingerprints=fingerprints,
        split_key=group.split_key,
        group_id=group.id,
        purpose=group.purpose,
        confirmed_by_id=user_id,
    )


def confirm_annotation(
    session: Session, annotation_id: int, *, user_id: int, purpose: Purpose | None = None
) -> AnnotationConfirmation:
    return confirm_annotations(session, [annotation_id], user_id=user_id, purpose=purpose)[0]


def confirm_annotations(
    session: Session,
    annotation_ids: list[int],
    *,
    user_id: int,
    purpose: Purpose | None = None,
) -> list[AnnotationConfirmation]:
    """Plan a batch together. A refused input leaves every assignment unchanged."""
    if not annotation_ids:
        return []
    samples = []
    current = {}
    inputs = {}
    for annotation_id in sorted(set(annotation_ids)):
        annotation, thread = _get(session, annotation_id)
        if thread.id not in inputs:
            inputs[thread.id] = _input(session, thread)
            _, fingerprints, _ = inputs[thread.id]
            active = _active(session, thread.id)
            if any(row.fingerprints != fingerprints for row in active):
                invalidate_confirmations(
                    session, [thread.id], reason="input_changed", user_id=user_id
                )
            else:
                current.update({row.annotation_id: row for row in active})
        category, fingerprints, key = inputs[thread.id]
        if annotation.field == "business_label":
            category = annotation.platform_label or UNCLASSIFIED_CODE
        if annotation_id in current:
            if purpose and current[annotation_id].purpose != purpose:
                raise conflict("annotation_already_confirmed")
            continue
        samples.append(Sample(annotation, category, fingerprints, key))

    groups = assign_groups(session, samples, purpose) if samples else {}
    for sample in samples:
        annotation_id = sample.annotation.id
        current[annotation_id] = _record(
            session,
            sample.annotation,
            category=sample.category,
            fingerprints=sample.fingerprints,
            group=groups[annotation_id],
            user_id=user_id,
        )
    return [current[i] for i in dict.fromkeys(annotation_ids)]


def withdraw_confirmation(
    session: Session, annotation_id: int, *, user_id: int
) -> AnnotationConfirmation:
    annotation, _thread = _get(session, annotation_id)
    row = session.scalar(
        select(AnnotationConfirmation).where(
            AnnotationConfirmation.annotation_id == annotation.id,
            AnnotationConfirmation.active,
        )
    )
    if row is None:
        raise conflict("annotation_not_confirmed")
    row.active = False
    row.invalidated_at = datetime.now(UTC)
    row.invalidated_by_id = user_id
    row.invalidated_reason = "withdrawn"
    annotation.confirmation_status = "pending"
    annotation.purpose = None
    session.flush()
    from app.learning.examples import refresh_candidate

    refresh_candidate(session, user_id=user_id)
    return row
