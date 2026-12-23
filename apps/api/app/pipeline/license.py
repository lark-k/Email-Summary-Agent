"""Only the live License path and an explicit License review may enqueue work."""

import hashlib
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.learning.configs import runtime_snapshot
from app.models import EffectiveConfig, LicenseDecision, LicenseTask, Message, Thread
from app.pipeline.classify import customer_messages
from app.pipeline.workflow_config import LICENSE_LABELS

_REFERENCE = re.compile(
    r"(?im)^[ \t]*(?:request\s*(?:id|ref)|case\s*(?:id|number)|请求编号|工单号)"
    r"[ \t]*[:：#][ \t]*([\w.-]+)"
)
_TARGET = re.compile(
    r"(?im)^[ \t]*(licen[cs]e key|serial(?: number)?|product(?: name)?"
    r"|授权码|许可密钥|序列号|产品(?:名称)?)"
    r"[ \t]*[:：][ \t]*([^\r\n]+)"
)


def same_license_policy(session: Session, config_id: int, active: EffectiveConfig | None) -> bool:
    if active is None:
        return False
    policy = runtime_snapshot(active.snapshot)["workflows"]["license"]
    original = session.get_one(EffectiveConfig, config_id)
    return bool(policy) and policy == runtime_snapshot(original.snapshot)["workflows"]["license"]


def _markers(message: Message) -> tuple[str | None, str | None]:
    text = message.cleaned_body or ""
    ref = _REFERENCE.search(text)
    target = _TARGET.search(text)
    return (
        hashlib.sha256(("ref:" + ref[1].casefold()).encode()).hexdigest() if ref else None,
        hashlib.sha256(("target:" + " ".join(target[2].casefold().split())).encode()).hexdigest()
        if target
        else None,
    )


def _request_key(tasks: list[LicenseTask], message: Message) -> str:
    """Only an explicit new reference or changed target starts another request."""
    ref, target = _markers(message)
    if ref or not tasks:
        return ref or target or "initial"
    previous = tasks[-1]
    if not target or target == previous.request_key:
        return previous.request_key
    # The most recent reply may provide only a missing field (e.g. seats).
    # Retain the last explicit object within the same request in that case.
    old_target = None
    for post in customer_messages(message.thread.messages):
        old_ref, marker = _markers(post)
        if old_ref or marker:
            old_target = marker
        if post.id == previous.message_id:
            break
    if old_target == target or (
        not old_target
        and (
            previous.status != "dispatched"
            or (previous.agent_result or {}).get("state") == "review"
        )
    ):
        # A customer supplying a missing key is clarifying an existing request.
        return previous.request_key
    return target


def request_context(posts: list[Message], key: str) -> list[Message]:
    """Keep clarifications with their request without mixing two explicitly named cases."""
    context = []
    active = "initial"
    previous_target = None
    for message in posts:
        ref, target = _markers(message)
        if ref:
            active, previous_target = ref, target
        elif target:
            if target == key or (previous_target and target != previous_target):
                active = target
            previous_target = target
        if active == key:
            context.append(message)
    # An intent change without a new reference must never resend stale fields.
    return context if context and context[-1] is posts[-1] else posts[-1:]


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
    row.details = dict(prediction or {"reasons": ["prediction_failed"]})
    # A review can change the intent and starts from the previous prediction.
    for field in ("task_id", "agent", "retrying"):
        row.details.pop(field, None)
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
    tasks = list(
        session.scalars(
            select(LicenseTask)
            .where(LicenseTask.thread_id == thread.id)
            .order_by(LicenseTask.message_id, LicenseTask.id)
            .with_for_update()
        )
    )
    for task in tasks:
        if task.status == "pending":
            task.status = "held"
    if row.status == "pending":
        related = [task for task in tasks if task.intent == row.intent]
        key = _request_key(related, session.get_one(Message, message_id))
        match = next((task for task in related if task.request_key == key), None)
        if match is None:
            match = LicenseTask(thread_id=thread.id, intent=row.intent, request_key=key)
            session.add(match)
        clarified = (
            match.message_id != message_id and (match.agent_result or {}).get("state") == "review"
        )
        if match.status == "dispatched" and not clarified:
            row.status = "dispatched"
            row.details = {
                **row.details,
                "agent": match.agent_result,
                "retrying": bool(match.attempts),
            }
        else:
            if match.message_id != message_id:
                match.retry_at = None
                match.attempts = 0
            match.message_id = message_id
            match.effective_config_id = config_id
            match.status = "pending"
        session.flush()
        row.details = {**row.details, "task_id": match.id}
    return row
