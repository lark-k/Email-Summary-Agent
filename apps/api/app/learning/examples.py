"""Confirmed inputs become minimal, redacted candidates, never active model examples.

Example text and membership are immutable. Eligibility is checked against the live
confirmation as well, so a withdrawn source cannot be used through an old set version.
"""

import copy
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import Select, select
from sqlalchemy.orm import Session, selectinload

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.learning.annotations import conflict, lock_thread
from app.learning.configs import config_hash, ensure_active, save_snapshot
from app.learning.isolation import input_fingerprints, lock_confirmation_changes
from app.learning.redaction import RedactionPolicy
from app.models import (
    Annotation,
    AnnotationConfirmation,
    Category,
    Classification,
    ConfigState,
    EffectiveConfig,
    Example,
    ExampleSetMember,
    ExampleSetVersion,
    Message,
    Thread,
)
from app.models.category import UNCLASSIFIED_CODE
from app.models.enums import SenderKind

logger = structlog.get_logger(__name__)


def eligible_query() -> Select[tuple[Example]]:
    """Mandatory source guard, also used when reading immutable historical versions."""
    return (
        select(Example)
        .join(AnnotationConfirmation, AnnotationConfirmation.id == Example.confirmation_id)
        .join(Annotation, Annotation.id == AnnotationConfirmation.annotation_id)
        .where(
            AnnotationConfirmation.active,
            AnnotationConfirmation.purpose == "train",
            Annotation.status == "active",
            Annotation.confirmation_status == "confirmed",
            Annotation.purpose == "train",
            Annotation.thread_id == Example.thread_id,
            AnnotationConfirmation.category == Example.category,
        )
    )


def set_examples(session: Session, version_id: int) -> list[Example]:
    """Only eligible members of exactly the requested version; never another version."""
    return list(
        session.scalars(
            eligible_query()
            .join(ExampleSetMember, ExampleSetMember.example_id == Example.id)
            .where(ExampleSetMember.example_set_version_id == version_id)
            .order_by(ExampleSetMember.position)
        )
    )


def refresh_candidate(session: Session, *, user_id: int | None = None) -> ExampleSetVersion | None:
    """Call under config/isolation locks. Reuse one newest eligible revision per thread."""
    state = session.get(ConfigState, 1, populate_existing=True)
    if state is None:
        return None
    previous = session.get_one(EffectiveConfig, state.candidate_id or state.active_id)
    version = working_example_set(
        session, user_id=user_id, keep_empty=previous.example_set_version_id is not None
    )
    if version is None:
        return None
    config = copy.deepcopy(previous.snapshot)
    config["example_set_version_id"] = version.id
    candidate = save_snapshot(session, config, user_id=user_id)
    state.candidate_id = candidate.id if candidate.id != state.active_id else None
    session.flush()
    logger.info(
        "example_set_candidate_saved",
        user_id=user_id,
        example_set_version_id=version.id,
        effective_config_id=candidate.id,
        members=len(version.snapshot["members"]),
    )
    return version


def working_example_set(
    session: Session, *, user_id: int | None, keep_empty: bool
) -> ExampleSetVersion | None:
    """The set the enabled examples make now; None while there are none and `keep_empty` is off.

    The initial configuration has no set at all, so an empty one only replaces an earlier set.
    """
    newest: dict[int, Example] = {}
    enabled = eligible_query().where(Example.disabled_at.is_(None), Example.expired_at.is_(None))
    for example in session.scalars(enabled.order_by(Example.id.desc())):
        newest.setdefault(example.thread_id, example)
    examples = sorted(newest.values(), key=lambda e: e.id)
    if not examples and not keep_empty:
        return None
    snapshot = {
        "schema_version": 1,
        "members": [{"example_id": e.id, "content_hash": e.content_hash} for e in examples],
    }
    content_hash = config_hash(snapshot)
    version = session.scalar(
        select(ExampleSetVersion).where(ExampleSetVersion.content_hash == content_hash)
    )
    if version is None:
        version = ExampleSetVersion(
            content_hash=content_hash, snapshot=snapshot, created_by_id=user_id
        )
        session.add(version)
        session.flush()
        session.add_all(
            ExampleSetMember(example_set_version_id=version.id, example_id=e.id, position=position)
            for position, e in enumerate(examples)
        )
        session.flush()
    return version


def set_example_enabled(
    session: Session, example_id: int, *, enabled: bool, settings: Settings, user_id: int
) -> Example:
    """Take a usable example out of the next candidate set, or put it back.

    The active set is immutable and keeps the example until a candidate is activated.
    """
    lock_confirmation_changes(session)
    example = session.scalar(
        eligible_query()
        .where(Example.id == example_id)
        .with_for_update(of=Example)
        .execution_options(populate_existing=True)
    )
    if example is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    if (example.disabled_at is None) == enabled:
        return example
    if enabled:
        example.disabled_at = None
        example.disabled_by_id = None
    else:
        example.disabled_at = datetime.now(UTC)
        example.disabled_by_id = user_id
    session.flush()
    ensure_active(session, settings)
    refresh_candidate(session, user_id=user_id)
    logger.info(
        "example_enabled" if enabled else "example_disabled", example_id=example.id, user_id=user_id
    )
    return example


def _source(
    session: Session, confirmation_id: int
) -> tuple[AnnotationConfirmation, Annotation, list[Message]]:
    lock_confirmation_changes(session)
    confirmation = session.get(AnnotationConfirmation, confirmation_id)
    if confirmation is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    annotation = session.get_one(Annotation, confirmation.annotation_id)
    thread = lock_thread(session, annotation.thread_id)
    session.refresh(confirmation)
    session.refresh(annotation)
    if (
        not confirmation.active
        or annotation.status != "active"
        or annotation.confirmation_status != "confirmed"
    ):
        raise conflict("example_confirmation_inactive")
    if (
        annotation.field == "business_label"
        or confirmation.purpose != "train"
        or annotation.purpose != "train"
    ):
        raise conflict("example_purpose_required")
    messages = session.scalars(
        select(Message)
        .where(Message.thread_id == thread.id)
        .order_by(Message.internal_date, Message.dedup_key)
        .options(selectinload(Message.exclusion))
        .execution_options(populate_existing=True)
    ).all()
    category = (
        session.scalar(
            select(Category.code)
            .join(Classification, Classification.category_id == Category.id)
            .where(Classification.thread_id == thread.id)
        )
        or UNCLASSIFIED_CODE
    )
    if (
        confirmation.fingerprints != input_fingerprints(thread, messages)
        or category != confirmation.category
    ):
        raise conflict("confirmation_input_changed")
    return confirmation, annotation, messages


def generate_example(
    session: Session,
    confirmation_id: int,
    *,
    settings: Settings,
    user_id: int,
    include_reason: bool = False,
    strict: bool = True,
) -> Example | None:
    """Explicit builds fail on invalid sources; automatic confirmation builds may skip them."""
    try:
        confirmation, annotation, messages = _source(session, confirmation_id)
        customer = [
            m for m in messages if m.sender_kind == SenderKind.CUSTOMER and m.exclusion is None
        ]
        policy = RedactionPolicy.from_settings(settings)
        recent = customer[-policy.max_messages :]
        if not recent or any(m.cleaned_body is None for m in recent):
            raise conflict("example_cleaned_input_required")
        chunks: list[str] = []
        remaining = policy.max_chars
        for message in reversed(recent):
            # Mask before truncating: an identifier crossing the cut must never leak.
            cleaned = policy.redact(message.cleaned_body or "")
            if cleaned and remaining > 0:
                part = cleaned[:remaining]
                chunks.append(part)
                remaining -= len(part) + 2
        if not chunks:
            raise conflict("example_cleaned_input_required")
        from app.learning.restrictions import ensure_allowed

        ensure_allowed(session, annotation.thread_id)
    except AppError as exc:
        if strict or exc.status_code != 409:
            raise
        logger.info(
            "example_generation_skipped",
            confirmation_id=confirmation_id,
            code=exc.details[0]["code"],
        )
        return None
    ensure_active(session, settings)
    reason = (
        {
            "stage": annotation.stage,
            "field": annotation.field,
            "note": policy.redact(annotation.reason)[:200],
        }
        if include_reason and annotation.reason
        else None
    )
    values: dict[str, Any] = {
        "confirmation_id": confirmation.id,
        "thread_id": annotation.thread_id,
        "category": confirmation.category,
        "subject": policy.redact(session.get_one(Thread, annotation.thread_id).subject or "")[:200]
        or None,
        "text": "\n\n".join(reversed(chunks)),
        "reason": reason,
        "redaction_policy": policy.model_dump(mode="json"),
    }
    content_hash = config_hash(values)
    example = session.scalar(select(Example).where(Example.content_hash == content_hash))
    if example is None:
        example = Example(**values, content_hash=content_hash, created_by_id=user_id)
        session.add(example)
        session.flush()
    refresh_candidate(session, user_id=user_id)
    logger.info(
        "example_generated",
        user_id=user_id,
        example_id=example.id,
        confirmation_id=confirmation.id,
        category=example.category,
    )
    return example
