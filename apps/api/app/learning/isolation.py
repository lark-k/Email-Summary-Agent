"""Deterministic splitting, duplicate detection and invalidation shared by all writers.

Take the transaction advisory lock BEFORE thread/message row locks. Purpose checks and
writes must be serialized: separate threads with near-duplicate text share no row lock.
"""

import hashlib
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.learning.grouping_v1 import (
    MIN_NEAR_CHARS,
    NEAR_THRESHOLD,
    body_fingerprint,
    digest,
    duplicate_reason,
    normalize_body,
    template_signature,
)
from app.models import (
    Annotation,
    AnnotationConfirmation,
    DatasetFingerprint,
    DatasetGroup,
    Message,
    Thread,
)
from app.models.enums import SenderKind

__all__ = [
    "MIN_NEAR_CHARS",
    "NEAR_THRESHOLD",
    "Purpose",
    "normalize_body",
    "body_fingerprint",
    "digest",
    "duplicate_reason",
    "default_purpose",
    "input_fingerprints",
    "invalidate_confirmations",
    "lock_confirmation_changes",
    "held_out_threads",
]

Purpose = Literal["train", "eval"]
_LOCK_KEY = int.from_bytes(
    hashlib.sha256(b"email-digest-agent:annotation-isolation").digest()[:8], "big", signed=True
)


def lock_confirmation_changes(session: Session) -> None:
    # Shared lock order: configuration -> purpose isolation -> thread/message rows.
    from app.learning.configs import lock_configs

    lock_configs(session)
    session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _LOCK_KEY})


def held_out_threads():
    """Also protect prior inputs after a confirmation is withdrawn or its thread is merged."""
    return (
        select(DatasetFingerprint.thread_id)
        .join(DatasetGroup, DatasetGroup.id == DatasetFingerprint.group_id)
        .where(DatasetGroup.purpose == "eval")
        .union_all(
            select(Annotation.thread_id)
            .join(AnnotationConfirmation, AnnotationConfirmation.annotation_id == Annotation.id)
            .where(AnnotationConfirmation.purpose == "eval")
        )
    )


def default_purpose(category: str, split_key: str) -> Purpose:
    # Separate deterministic hash space for each category; 80/20 in expectation.
    bucket = int(digest(f"annotation-split-v1:{category}:{split_key}"), 16) % 100
    return "train" if bucket < 80 else "eval"


def input_fingerprints(thread: Thread, messages: Iterable[Message]) -> dict[str, Any]:
    members = sorted(messages, key=lambda m: (m.internal_date, m.dedup_key))
    bodies = {}
    templates = set()
    for message in members:
        # Internal replies are context, not examples of customer requests.
        if message.sender_kind == SenderKind.INTERNAL:
            continue
        body = message.cleaned_body if message.cleaned_body is not None else message.body_text
        fingerprint = body_fingerprint(body or "")
        if fingerprint:
            bodies[fingerprint["hash"]] = fingerprint
            if template := template_signature(
                message.from_address, thread.subject or message.subject, body or ""
            ):
                templates.add(template)
    return {
        "message_ids": sorted({m.rfc_message_id for m in members if m.rfc_message_id}),
        "message_keys": sorted({m.dedup_key for m in members}),
        "gmail_threads": sorted(
            {v for v in [thread.gmail_thread_id, *[m.gmail_thread_id for m in members]] if v}
        ),
        "templates": sorted(templates),
        "bodies": [bodies[key] for key in sorted(bodies)],
    }


def invalidate_confirmations(
    session: Session,
    thread_ids: Iterable[int],
    *,
    reason: str,
    user_id: int | None = None,
    labels_only: bool = False,
) -> None:
    """Disable use by future training/evaluation while retaining every decision's history.

    Callers already hold the isolation lock, acquired before any row locks. M2 consumers
    must reference the confirmation id and require it to remain active.
    """
    ids = list(thread_ids)
    if not ids:
        return
    query = (
        select(AnnotationConfirmation)
        .join(Annotation)
        .where(Annotation.thread_id.in_(ids), AnnotationConfirmation.active)
    )
    if labels_only:
        query = query.where(Annotation.field == "business_label")
    rows = session.scalars(query).all()
    for row in rows:
        row.active = False
        row.invalidated_at = datetime.now(UTC)
        row.invalidated_by_id = user_id
        row.invalidated_reason = reason
        annotation = session.get_one(Annotation, row.annotation_id)
        annotation.confirmation_status = "pending"
        annotation.purpose = None
    session.flush()
