"""Only the live License path and an explicit License review may enqueue work."""

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import LicenseDecision, LicenseTask, Thread
from app.pipeline.workflow_config import LICENSE_LABELS


def record_decision(
    session: Session,
    thread: Thread,
    message_id: int,
    config_id: int,
    prediction: dict[str, Any] | None,
) -> LicenseDecision:
    """The caller holds the thread lock. Never send an email or call the Agent here."""
    row = thread.license_decision
    if row is None:
        row = LicenseDecision(thread_id=thread.id)
        thread.license_decision = row
        session.add(row)
    row.message_id = message_id
    row.effective_config_id = config_id
    row.details = prediction or {"reasons": ["prediction_failed"]}
    row.intent = prediction["code"] if prediction else None
    if prediction is None:
        row.status = "failed"
    elif prediction["reasons"]:
        row.status = "review"
    elif row.intent == "unclassified":
        row.status = "not_dispatched"
    elif row.intent in LICENSE_LABELS:
        row.status = "pending"
    else:
        raise ValueError("unsupported intent")

    # A later customer message may withdraw or change a previously eligible request.
    # Never leave an earlier pending assignment live after a failed or uncertain decision.
    tasks = session.scalars(
        select(LicenseTask).where(LicenseTask.thread_id == thread.id).with_for_update()
    )
    match = None
    for task in tasks:
        if task.status == "pending":
            task.status = "held"
        if task.intent == row.intent:
            match = task
    if row.status == "pending":
        if match is None:
            match = LicenseTask(thread_id=thread.id, intent=row.intent)
            session.add(match)
        if match.status == "dispatched":
            row.status = "dispatched"
        else:
            match.message_id = message_id
            match.effective_config_id = config_id
            match.status = "pending"
        session.flush()
        row.details = {**row.details, "task_id": match.id}
    return row
