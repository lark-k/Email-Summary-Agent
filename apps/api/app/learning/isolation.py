"""Deterministic splitting, duplicate detection and invalidation shared by all writers.

Take the transaction advisory lock BEFORE thread/message row locks. Purpose checks and
writes must be serialized: separate threads with near-duplicate text share no row lock.
"""

import hashlib
import re
import unicodedata
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models import Annotation, AnnotationConfirmation, Message, Thread
from app.models.enums import SenderKind

Purpose = Literal["example", "eval_case"]
NEAR_THRESHOLD = 0.85
MIN_NEAR_CHARS = 48
_LOCK_KEY = int.from_bytes(
    hashlib.sha256(b"email-digest-agent:annotation-isolation").digest()[:8], "big", signed=True
)


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def lock_confirmation_changes(session: Session) -> None:
    # Shared lock order: configuration -> purpose isolation -> thread/message rows.
    from app.learning.configs import lock_configs

    lock_configs(session)
    session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _LOCK_KEY})


def default_purpose(category: str, split_key: str) -> Purpose:
    # Separate deterministic hash space for each category; 80/20 in expectation.
    bucket = int(digest(f"annotation-split-v1:{category}:{split_key}"), 16) % 100
    return "example" if bucket < 80 else "eval_case"


def normalize_body(body: str) -> str:
    value = unicodedata.normalize("NFKC", body).casefold()
    value = "".join(c for c in value if not unicodedata.category(c).startswith("C") or c.isspace())
    return re.sub(r"\s+", " ", value).strip()


def body_fingerprint(body: str) -> dict[str, Any] | None:
    value = normalize_body(body)
    if not value:
        return None
    return {
        "hash": digest(value),
        "length": len(value),
        "shingles": sorted({digest(value[i : i + 5]) for i in range(len(value) - 4)})
        if len(value) >= MIN_NEAR_CHARS
        else [],
    }


def input_fingerprints(thread: Thread, messages: Iterable[Message]) -> dict[str, Any]:
    members = sorted(messages, key=lambda m: (m.internal_date, m.dedup_key))
    bodies = {}
    for message in members:
        # Internal replies are context, not examples of customer requests.
        if message.sender_kind == SenderKind.INTERNAL:
            continue
        body = message.cleaned_body if message.cleaned_body is not None else message.body_text
        fingerprint = body_fingerprint(body or "")
        if fingerprint:
            bodies[fingerprint["hash"]] = fingerprint
    return {
        "message_ids": sorted({m.rfc_message_id for m in members if m.rfc_message_id}),
        "message_keys": sorted({m.dedup_key for m in members}),
        "gmail_threads": sorted(
            {v for v in [thread.gmail_thread_id, *[m.gmail_thread_id for m in members]] if v}
        ),
        "bodies": [bodies[key] for key in sorted(bodies)],
    }


def duplicate_reason(left: dict[str, Any], right: dict[str, Any]) -> str | None:
    for key, reason in (
        ("message_ids", "message_id"),
        ("gmail_threads", "gmail_thread_id"),
        ("message_keys", "message_fingerprint"),
    ):
        if set(left[key]) & set(right[key]):
            return reason
    for a in left["bodies"]:
        for b in right["bodies"]:
            if a["hash"] == b["hash"]:
                return "body_fingerprint"
            if min(a["length"], b["length"]) < MIN_NEAR_CHARS:
                continue
            aa, bb = set(a["shingles"]), set(b["shingles"])
            if aa and bb and len(aa & bb) / len(aa | bb) >= NEAR_THRESHOLD:
                return "near_duplicate"
    return None


def invalidate_confirmations(
    session: Session, thread_ids: Iterable[int], *, reason: str, user_id: int | None = None
) -> None:
    """Disable use by future examples/evaluations while retaining every decision's history.

    Callers already hold the isolation lock, acquired before any row locks. M2 consumers
    must reference the confirmation id and require it to remain active.
    """
    ids = list(thread_ids)
    if not ids:
        return
    rows = session.scalars(
        select(AnnotationConfirmation)
        .join(Annotation)
        .where(Annotation.thread_id.in_(ids), AnnotationConfirmation.active)
    ).all()
    for row in rows:
        row.active = False
        row.invalidated_at = datetime.now(UTC)
        row.invalidated_by_id = user_id
        row.invalidated_reason = reason
        annotation = session.get_one(Annotation, row.annotation_id)
        annotation.confirmation_status = "pending"
        annotation.purpose = None
    session.flush()
    if rows:
        from app.learning.examples import refresh_candidate

        refresh_candidate(session, user_id=user_id)
