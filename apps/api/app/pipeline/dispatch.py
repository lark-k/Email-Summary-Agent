"""Opt-in local License Agent outbox. A receipt acknowledges routing, never approval."""

import hashlib
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Literal

import httpx2
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.db import session_scope
from app.learning.configs import active_config
from app.learning.restrictions import Restrictions
from app.models import LicenseTask, Thread
from app.models.enums import MessageSource
from app.pipeline.classify import customer_messages
from app.pipeline.license import request_context, same_license_policy
from app.pipeline.workflow_config import Intent

LAB_URL = "http://agent:8091"
POLL = timedelta(seconds=20)


class AgentStatus(BaseModel):
    """Read-only projection exposed in the email console."""

    ticket: str = Field(pattern=r"^LA-[A-F0-9]{12}$")
    state: Literal[
        "review",
        "diagnosed",
        "staged",
        "confirmed",
        "executed",
        "rejected",
        "expired",
        "duplicate",
        "failed",
    ]


class Receipt(AgentStatus):
    """The only fields a remote response may put in a stored task."""

    model_config = ConfigDict(extra="ignore", strict=True)
    request_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    intent: Intent
    conversation: int
    matched: Literal["none", "customer", "license"]
    test: bool
    proposal_id: str | None = Field(default=None, pattern=r"^[A-Z2-7]{6}$")
    action: Literal["renew", "reset_all_serials", "create_trial", "provision_trial"] | None = None
    reason: str | None = Field(default=None, pattern=r"^[a-z_]{1,48}$")


def enabled(settings: Settings) -> bool:
    return bool(
        settings.license_agent_url == LAB_URL
        and settings.license_agent_token
        and settings.license_agent_token.get_secret_value()
        and settings.mail_source == "file"
        and settings.email_sender == "file"
        and settings.auth_mode == "dev"
    )


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def payload(thread: Thread, task: LicenseTask) -> dict | None:
    """Customer-only context. Never send attachments, staff replies or original mail."""
    posts = customer_messages(thread.messages)
    if (
        not posts
        or posts[-1].id != task.message_id
        or thread.assignment_conflict
        or any(
            m.source != MessageSource.FILE
            or m.bodies_expired_at is not None
            or m.cleaned_body is None
            for m in posts
        )
    ):
        return None
    latest = posts[-1]
    sender = latest.from_address or ""
    if len({m.from_address for m in posts if m.from_address}) > 1:
        sender = ""  # Different correspondents require a fresh customer check.
    first = posts[0]
    conversation = thread.gmail_thread_id or _digest(first.dedup_key)
    # The reference survives retries and clarifying replies.
    key = _digest(f"{conversation}\0{task.intent}\0{task.request_key}")
    source = (
        "fixture"
        if all(
            (m.source_ref or "").startswith("/fixtures/")
            and (m.rfc_message_id or "").strip("<>").endswith("@fixture.test")
            for m in posts
        )
        else "archive"
    )
    # A new explicit request must not inherit a previous object's key or expiry.
    context = request_context(posts, task.request_key)
    if len(context) > 12:
        context = [context[0], *context[-11:]]
    return {
        "request_id": key,
        "conversation": thread.id,
        "thread_id": conversation,
        "message_id": latest.gmail_message_id or _digest(latest.dedup_key),
        "rfc_id": (latest.rfc_message_id or "")[:512],
        "intent": task.intent,
        "sender": sender,
        "subject": (thread.subject or "")[:512],
        "posts": [(m.cleaned_body or "")[:8000] for m in context],
        "source": source,
    }


def _eligible(session, thread, task):
    decision = thread.license_decision
    current = active_config(session)
    return (
        decision is not None
        and decision.status == "pending"
        and decision.intent == task.intent
        and decision.message_id == task.message_id
        and decision.details.get("task_id") == task.id
        and not decision.details.get("reasons")
        and decision.effective_config_id == task.effective_config_id
        and same_license_policy(session, task.effective_config_id, current)
        and not Restrictions.load(session).blocks(thread)
    )


def _receive(task: LicenseTask, client, body, now: datetime):
    if body:
        key = body["request_id"]
        response = client.post("/v1/requests", json=body)
    else:
        key = task.agent_result["request_id"]
        response = client.get(f"/v1/requests/{key}")
    response.raise_for_status()
    receipt = Receipt.model_validate(response.json())
    if (
        receipt.request_id != key
        or receipt.intent != task.intent
        or receipt.ticket != "LA-" + key[:12].upper()
        or receipt.conversation != task.thread_id
        or (body and body["source"] == "archive" and receipt.test)
        or (not body and task.agent_result.get("proposal_id") != receipt.proposal_id)
    ):
        raise ValueError("mismatched receipt")
    task.status = "dispatched"
    task.agent_result = receipt.model_dump()
    task.attempts = 0
    task.retry_at = now + POLL if receipt.state in {"staged", "confirmed"} else None


def _hold(task, decision):
    task.status = "held"
    task.retry_at = None
    if decision and decision.status == "pending" and decision.details.get("task_id") == task.id:
        decision.status = "review"
        decision.details = {
            **decision.details,
            "reasons": ["dispatch_blocked"],
            "retrying": False,
        }
    return "held"


def deliver(session: Session, client, task_id: int, thread_id: int, now: datetime) -> str:
    # Same lock order as classification and manual review. No concurrent stale handoff.
    thread = session.scalar(
        select(Thread).filter_by(id=thread_id).with_for_update(skip_locked=True)
    )
    if thread is None:
        return "skipped"
    task = session.get(LicenseTask, task_id, with_for_update=True)
    if (
        not task
        or task.thread_id != thread.id
        or task.status == "held"
        or (task.retry_at and task.retry_at > now)
    ):
        return "skipped"
    body = None
    sending = task.status == "pending"
    decision = thread.license_decision
    if sending:
        body = payload(thread, task) if _eligible(session, thread, task) else None
        if body is None:
            return _hold(task, decision)
    elif not task.agent_result or task.retry_at is None:
        return "skipped"

    try:
        _receive(task, client, body, now)
    except (httpx2.HTTPError, ValueError) as error:
        if (
            sending
            and isinstance(error, httpx2.HTTPStatusError)
            and error.response.status_code in {400, 409, 413, 415, 422}
        ):
            # Retrying the same malformed or conflicting message cannot resolve it.
            return _hold(task, decision)
        task.attempts += 1
        task.retry_at = now + timedelta(seconds=min(900, 10 * 2 ** min(task.attempts - 1, 7)))
        outcome = "retry"
    else:
        outcome = "delivered" if sending else "refreshed"

    if decision and decision.details.get("task_id") == task.id:
        if task.status == "dispatched":
            decision.status = "dispatched"
        decision.details = {
            **decision.details,
            "agent": task.agent_result,
            "retrying": bool(task.attempts),
        }
    return outcome


def dispatch(factory: sessionmaker[Session], settings: Settings, limit: int = 25) -> dict[str, int]:
    if not enabled(settings):
        return {}
    now = datetime.now(UTC)
    with session_scope(factory) as session:
        due = session.execute(
            select(LicenseTask.id, LicenseTask.thread_id)
            .where(
                or_(
                    (LicenseTask.status == "pending") & LicenseTask.retry_at.is_(None),
                    LicenseTask.status.in_(["pending", "dispatched"])
                    & (LicenseTask.retry_at <= now),
                )
            )
            .order_by(LicenseTask.retry_at.asc().nullsfirst(), LicenseTask.id)
            .limit(limit)
        ).all()
    counts = Counter()
    if due:
        with httpx2.Client(
            base_url=LAB_URL,
            timeout=15,
            trust_env=False,
            headers={"Authorization": "Bearer " + settings.license_agent_token.get_secret_value()},
        ) as client:
            for task_id, thread_id in due:
                with session_scope(factory) as session:
                    result = deliver(session, client, task_id, thread_id, now)
                    counts[result] += 1
                    if result == "retry" and counts["retry"] >= 3:
                        break
    return dict(counts)
