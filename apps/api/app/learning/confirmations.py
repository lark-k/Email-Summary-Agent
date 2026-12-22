"""Administrator confirmation and versioned purpose changes, isolated across inputs."""

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.learning.annotations import conflict, lock_thread
from app.learning.isolation import (
    Purpose,
    default_purpose,
    digest,
    duplicate_reason,
    input_fingerprints,
    invalidate_confirmations,
    lock_confirmation_changes,
)
from app.models import (
    Annotation,
    AnnotationConfirmation,
    AnnotationDecision,
    Category,
    Classification,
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
    if annotation.field == "business_label" or not session.scalar(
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
    fingerprints = input_fingerprints(thread, members)
    earlier = session.scalar(
        select(AnnotationConfirmation)
        .join(Annotation)
        .where(Annotation.thread_id == thread.id)
        .order_by(AnnotationConfirmation.id)
    )
    identity = (
        f"gmail:{thread.gmail_thread_id}"
        if thread.gmail_thread_id
        else f"message:{members[0].dedup_key}"
    )
    return (
        category.code if category else UNCLASSIFIED_CODE,
        fingerprints,
        earlier.split_key if earlier else digest(identity),
    )


def _active(session: Session, thread_id: int) -> list[AnnotationConfirmation]:
    return list(
        session.scalars(
            select(AnnotationConfirmation)
            .join(Annotation)
            .where(Annotation.thread_id == thread_id, AnnotationConfirmation.active)
            .order_by(AnnotationConfirmation.id)
        )
    )


def _check_opposite(session: Session, thread_id: int, fingerprints: dict, purpose: Purpose) -> None:
    rows = session.execute(
        select(AnnotationConfirmation, Annotation.thread_id)
        .join(Annotation)
        .where(AnnotationConfirmation.active, AnnotationConfirmation.purpose != purpose)
        .order_by(AnnotationConfirmation.id)
    )
    for other, other_thread_id in rows:
        reason = (
            "same_thread"
            if thread_id == other_thread_id
            else duplicate_reason(fingerprints, other.fingerprints)
        )
        if reason:
            # Do not quote identities or body fingerprints in errors/logs.
            raise AppError(
                ErrorCode.CONFLICT,
                409,
                [
                    {
                        "code": "cross_purpose_duplicate",
                        "match": reason,
                        "annotation_id": other.annotation_id,
                        "purpose": other.purpose,
                    }
                ],
            )


def _record(
    session: Session,
    annotation: Annotation,
    *,
    category: str,
    fingerprints: dict,
    split_key: str,
    purpose: Purpose,
    user_id: int,
) -> AnnotationConfirmation:
    previous = session.scalar(
        select(AnnotationConfirmation)
        .where(AnnotationConfirmation.annotation_id == annotation.id)
        .order_by(AnnotationConfirmation.id.desc())
    )
    row = AnnotationConfirmation(
        annotation_id=annotation.id,
        category=category,
        fingerprints=fingerprints,
        split_key=split_key,
        purpose=purpose,
        confirmed_by_id=user_id,
        supersedes_id=previous.id if previous else None,
    )
    annotation.confirmation_status = "confirmed"
    annotation.purpose = purpose
    session.add(row)
    session.flush()
    return row


def confirm_annotation(
    session: Session, annotation_id: int, *, user_id: int, purpose: Purpose | None = None
) -> AnnotationConfirmation:
    annotation, thread = _get(session, annotation_id)
    category, fingerprints, split_key = _input(session, thread)
    active = _active(session, thread.id)
    if any(row.fingerprints != fingerprints or row.category != category for row in active):
        invalidate_confirmations(session, [thread.id], reason="input_changed", user_id=user_id)
        active = []
    current = next((row for row in active if row.annotation_id == annotation_id), None)
    if current:
        if purpose is not None and current.purpose != purpose:
            raise conflict("annotation_already_confirmed")
        return current
    chosen = purpose or (active[0].purpose if active else default_purpose(category, split_key))
    _check_opposite(session, thread.id, fingerprints, chosen)
    return _record(
        session,
        annotation,
        category=category,
        fingerprints=fingerprints,
        split_key=split_key,
        purpose=chosen,
        user_id=user_id,
    )


def change_purpose(
    session: Session, annotation_id: int, purpose: Purpose, *, user_id: int
) -> list[AnnotationConfirmation]:
    annotation, thread = _get(session, annotation_id)
    active = _active(session, thread.id)
    current = next((row for row in active if row.annotation_id == annotation.id), None)
    if current is None:
        raise conflict("annotation_not_confirmed")
    category, fingerprints, split_key = _input(session, thread)
    if any(row.fingerprints != fingerprints or row.category != category for row in active):
        raise conflict("confirmation_input_changed")
    if current.purpose == purpose:
        return active
    # All confirmed fields of a conversation move together; nobody can split a thread.
    # Exclude them during validation without changing anything on a rejected request.
    others = session.execute(
        select(AnnotationConfirmation)
        .join(Annotation)
        .where(
            Annotation.thread_id != thread.id,
            AnnotationConfirmation.active,
            AnnotationConfirmation.purpose != purpose,
        )
    ).scalars()
    for other in others:
        reason = duplicate_reason(fingerprints, other.fingerprints)
        if reason:
            raise AppError(
                ErrorCode.CONFLICT,
                409,
                [
                    {
                        "code": "cross_purpose_duplicate",
                        "match": reason,
                        "annotation_id": other.annotation_id,
                        "purpose": other.purpose,
                    }
                ],
            )
    annotation_ids = [row.annotation_id for row in active]
    invalidate_confirmations(session, [thread.id], reason="purpose_changed", user_id=user_id)
    return [
        _record(
            session,
            session.get_one(Annotation, i),
            category=category,
            fingerprints=fingerprints,
            split_key=split_key,
            purpose=purpose,
            user_id=user_id,
        )
        for i in annotation_ids
    ]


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
