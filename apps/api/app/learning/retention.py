"""Delete expired bodies, stored originals and log details. Classifications stay.

A legal hold keeps a thread's mail, examples and evaluation text until its expiry date.
Sent digest mail cannot be recalled; a deletion only clears what this system still stores.
"""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, or_, select, text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.console_settings import load_console_settings
from app.digest.periods import business_date
from app.learning.annotations import conflict
from app.learning.audit import allow_purge, record
from app.models import (
    AuditEvent,
    Delivery,
    Digest,
    EvalCase,
    Example,
    JobRun,
    LegalHold,
    Message,
)
from app.models.enums import DigestStatus


def apply_retention(
    session: Session, settings: Settings, *, now: datetime | None = None
) -> dict[str, int]:
    """Clear expired content. The caller commits."""
    moment = now or datetime.now(UTC)
    _allow_retention(session)
    today = business_date(moment, settings.tz)
    held = _held_threads(session, today)
    policy = load_console_settings(session, settings)
    counts = {
        "bodies": _expire_bodies(
            session, moment - timedelta(days=policy.body_retention_days), held
        ),
        "examples": _expire_examples(
            session, moment - timedelta(days=policy.example_retention_days), held, moment
        ),
        "eval_cases": _expire_cases(
            session, moment - timedelta(days=policy.eval_retention_days), held, today, moment
        ),
        "logs": _expire_logs(session, moment - timedelta(days=policy.log_retention_days)),
        "audit_events": _expire_audit(
            session, moment - timedelta(days=policy.audit_retention_days)
        ),
    }
    record(session, actor_id=None, action="retention_applied", after=counts)
    return counts


def delete_thread_content(
    session: Session, thread_id: int, *, actor_id: int, tz: Any
) -> dict[str, int]:
    """Clear stored mail text, example text and evaluation text for one thread.

    Sent digests are counted and left in place.
    """
    from zoneinfo import ZoneInfo

    from app.core.errors import AppError, ErrorCode
    from app.models import Thread

    zone = tz if isinstance(tz, ZoneInfo) else ZoneInfo(str(tz))
    _allow_retention(session)
    if session.get(Thread, thread_id) is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    if thread_id in _held_threads(session, business_date(datetime.now(UTC), zone)):
        raise conflict("legal_hold")
    messages = session.scalars(select(Message).where(Message.thread_id == thread_id)).all()
    cleared = 0
    for message in messages:
        if _clear_body(message):
            cleared += 1
    examples = 0
    for example in session.scalars(select(Example).where(Example.thread_id == thread_id)):
        if example.expired_at is None:
            _expire_example(example, datetime.now(UTC))
            examples += 1
    cases = 0
    for case in session.scalars(select(EvalCase).where(EvalCase.thread_id == thread_id)):
        if case.disabled_at is None:
            _disable_case(case, datetime.now(UTC))
            cases += 1
    sent = _sent_digests(session, thread_id)
    result = {"messages": cleared, "examples": examples, "eval_cases": cases, "sent_digests": sent}
    record(
        session,
        actor_id=actor_id,
        action="content_deleted",
        subject_type="thread",
        subject_id=thread_id,
        after=result,
    )
    session.flush()
    return result


def set_legal_hold(
    session: Session, thread_id: int, *, expires_on: Any, reason: str, actor_id: int
) -> LegalHold:
    from app.models import Thread

    if session.get(Thread, thread_id) is None:
        from app.core.errors import AppError, ErrorCode

        raise AppError(ErrorCode.NOT_FOUND, 404)
    text = reason.strip()
    if not text:
        raise conflict("legal_hold_reason_required")
    row = session.scalar(select(LegalHold).where(LegalHold.thread_id == thread_id))
    before = (
        None if row is None else {"expires_on": row.expires_on.isoformat(), "reason": row.reason}
    )
    if row is None:
        row = LegalHold(
            thread_id=thread_id, expires_on=expires_on, reason=text, created_by_id=actor_id
        )
        session.add(row)
    else:
        row.expires_on = expires_on
        row.reason = text
    session.flush()
    record(
        session,
        actor_id=actor_id,
        action="legal_hold_set",
        subject_type="thread",
        subject_id=thread_id,
        before=before,
        after={"expires_on": expires_on.isoformat(), "reason": text},
    )
    return row


def clear_legal_hold(session: Session, thread_id: int, *, actor_id: int) -> None:
    row = session.scalar(select(LegalHold).where(LegalHold.thread_id == thread_id))
    if row is None:
        from app.core.errors import AppError, ErrorCode

        raise AppError(ErrorCode.NOT_FOUND, 404)
    before = {"expires_on": row.expires_on.isoformat(), "reason": row.reason}
    session.delete(row)
    session.flush()
    record(
        session,
        actor_id=actor_id,
        action="legal_hold_cleared",
        subject_type="thread",
        subject_id=thread_id,
        before=before,
    )


def confirm_eval_retention(
    session: Session, case_id: int, *, until: Any, actor_id: int
) -> EvalCase:
    case = session.get(EvalCase, case_id)
    if case is None:
        from app.core.errors import AppError, ErrorCode

        raise AppError(ErrorCode.NOT_FOUND, 404)
    if case.disabled_at is not None:
        raise conflict("eval_case_expired")
    before = None if case.retention_until is None else case.retention_until.isoformat()
    case.retention_until = until
    session.flush()
    record(
        session,
        actor_id=actor_id,
        action="eval_retention_confirmed",
        subject_type="eval_case",
        subject_id=case_id,
        before={"retention_until": before},
        after={"retention_until": until.isoformat()},
    )
    return case


def _allow_retention(session: Session) -> None:
    session.execute(text("SELECT set_config('email_digest.retention', 'on', true)"))


def _held_threads(session: Session, today: Any) -> set[int]:
    return set(session.scalars(select(LegalHold.thread_id).where(LegalHold.expires_on >= today)))


def _expire_bodies(session: Session, cutoff: datetime, held: set[int]) -> int:
    rows = session.scalars(
        select(Message).where(
            Message.internal_date < cutoff,
            Message.bodies_expired_at.is_(None),
            or_(
                Message.body_text.is_not(None),
                Message.body_html.is_not(None),
                Message.cleaned_body.is_not(None),
                Message.signature.is_not(None),
                Message.raw_source.is_not(None),
                Message.original_block.is_not(None),
            ),
        )
    ).all()
    count = 0
    for message in rows:
        if message.thread_id in held:
            continue
        _clear_body(message)
        count += 1
    return count


def _clear_body(message: Message) -> bool:
    if (
        message.body_text is None
        and message.body_html is None
        and message.cleaned_body is None
        and message.signature is None
        and message.raw_source is None
        and message.original_block is None
        and not message.original_attachments
        and message.bodies_expired_at is not None
    ):
        return False
    identity = message.rfc_message_id or message.dedup_key
    message.message_id_hash = hashlib.sha256(identity.encode()).hexdigest()
    message.body_text = None
    message.body_html = None
    message.cleaned_body = None
    message.signature = None
    message.from_name = None
    message.raw_source = None
    message.original_block = None
    message.original_attachments.clear()
    message.bodies_expired_at = datetime.now(UTC)
    return True


def _expire_examples(session: Session, cutoff: datetime, held: set[int], now: datetime) -> int:
    rows = session.scalars(
        select(Example).where(Example.created_at < cutoff, Example.expired_at.is_(None))
    ).all()
    count = 0
    for example in rows:
        if example.thread_id in held:
            continue
        _expire_example(example, now)
        count += 1
    return count


def _expire_example(example: Example, now: datetime) -> None:
    example.text = ""
    example.subject = None
    example.reason = None
    example.embedding = None
    example.embedding_model = None
    example.embedding_hash = None
    example.expired_at = now


def _expire_cases(
    session: Session, cutoff: datetime, held: set[int], today: Any, now: datetime
) -> int:
    rows = session.scalars(
        select(EvalCase).where(EvalCase.created_at < cutoff, EvalCase.disabled_at.is_(None))
    ).all()
    count = 0
    for case in rows:
        if case.thread_id in held or (
            case.retention_until is not None and case.retention_until >= today
        ):
            continue
        _disable_case(case, now)
        count += 1
    return count


def _disable_case(case: EvalCase, now: datetime) -> None:
    case.text = ""
    case.post_starts = None
    case.subject = None
    case.disabled_at = now


def _expire_logs(session: Session, cutoff: datetime) -> int:
    runs = session.scalars(
        select(JobRun).where(JobRun.started_at < cutoff, JobRun.error_detail.is_not(None))
    ).all()
    for run in runs:
        run.error_detail = None
    deliveries = session.scalars(
        select(Delivery)
        .join(Digest, Digest.id == Delivery.digest_id)
        .where(Digest.created_at < cutoff, Delivery.error_detail.is_not(None))
    ).all()
    for delivery in deliveries:
        delivery.error_detail = None
    return len(runs) + len(deliveries)


def _expire_audit(session: Session, cutoff: datetime) -> int:
    allow_purge(session)
    result = session.execute(delete(AuditEvent).where(AuditEvent.created_at < cutoff))
    return int(result.rowcount or 0)


def _sent_digests(session: Session, thread_id: int) -> int:
    count = 0
    for digest in session.scalars(select(Digest).where(Digest.status == DigestStatus.SENT)):
        if _mentions(digest.content, thread_id):
            count += 1
    return count


def _mentions(value: Any, thread_id: int) -> bool:
    if isinstance(value, dict):
        if value.get("thread_id") == thread_id:
            return True
        return any(_mentions(item, thread_id) for item in value.values())
    if isinstance(value, list):
        return any(_mentions(item, thread_id) for item in value)
    if isinstance(value, str):
        try:
            return _mentions(json.loads(value), thread_id)
        except ValueError:
            return False
    return False
