"""Append-only audit events. An admin cannot change or delete a row."""

from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models import AuditEvent

PURGE_FLAG = "email_digest.audit_purge"


def record(
    session: Session,
    *,
    actor_id: int | None,
    action: str,
    subject_type: str | None = None,
    subject_id: str | int | None = None,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
) -> AuditEvent:
    """Add one event. The caller commits. Values must not include mail bodies."""
    event = AuditEvent(
        actor_id=actor_id,
        action=action,
        subject_type=subject_type,
        subject_id=None if subject_id is None else str(subject_id),
        before=before,
        after=after,
    )
    session.add(event)
    session.flush()
    return event


def allow_purge(session: Session) -> None:
    """Let the retention job delete expired events in this transaction."""
    session.execute(text("SELECT set_config(:name, 'on', true)"), {"name": PURGE_FLAG})
