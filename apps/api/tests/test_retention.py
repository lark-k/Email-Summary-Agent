"""Retention removes expired text, and a legal hold or a restriction keeps it out."""

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.learning.audit import record
from app.learning.retention import apply_retention
from app.models import (
    AuditEvent,
    Classification,
    ContentRestriction,
    EvalCase,
    Example,
    JobRun,
    LegalHold,
    Message,
    MessageAttachment,
)
from app.models.enums import ReviewReason, UserRole
from app.pipeline.classify import classify_threads
from tests.api_utils import sign_in
from tests.test_annotation_confirmations import confirm, new_annotation
from tests.test_classify import POLICY, Recorder, prepare, quote

SHANGHAI = ZoneInfo("Asia/Shanghai")
OLD = datetime(2024, 1, 1, tzinfo=UTC)
NOW = datetime(2026, 11, 17, tzinfo=UTC)
SETTINGS = Settings(_env_file=None)


@pytest.fixture
def admin(api: TestClient, db_session: Session) -> TestClient:
    sign_in(api, db_session, UserRole.ADMIN)
    return api


def test_retention_clears_expired_text_and_keeps_a_held_thread(
    admin: TestClient, db_session: Session
) -> None:
    kept = new_annotation(
        admin, db_session, "kept", "Please keep this held demo request.", value="demo"
    )
    dropped = new_annotation(
        admin,
        db_session,
        "dropped",
        "Please price a new inquiry for twenty seats.",
        value="inquiry",
    )
    confirm(admin, dropped, "example")
    confirm(
        admin,
        new_annotation(
            admin, db_session, "case", "Arrange a separate product demonstration.", value="demo"
        ),
        "eval_case",
    )
    held = db_session.get_one(Message, _message(db_session, "kept"))
    expired = db_session.get_one(Message, _message(db_session, "dropped"))
    for message in (held, expired):
        message.internal_date = OLD
        message.body_text = "secret body"
        message.cleaned_body = "secret cleaned"
        message.raw_source = b"raw original"
    expired.original_attachments.append(
        MessageAttachment(
            position=0, filename="note.txt", content_type="text/plain", content=b"secret"
        )
    )
    recent = db_session.get_one(Message, _message(db_session, "case"))
    recent.internal_date = datetime(2027, 12, 1, tzinfo=UTC)
    example = db_session.scalar(select(Example).where(Example.thread_id == dropped["thread_id"]))
    assert example is not None
    case = db_session.scalars(select(EvalCase)).one()
    db_session.add(JobRun(job_name="sync", started_at=OLD, error_detail="stack trace"))
    db_session.add(
        LegalHold(
            thread_id=kept["thread_id"],
            expires_on=date(2030, 1, 1),
            reason="counsel asked us to keep it",
        )
    )
    db_session.flush()

    counts = apply_retention(db_session, SETTINGS, now=datetime(2028, 1, 1, tzinfo=UTC))

    assert counts["bodies"] == 1
    assert counts["examples"] == 1
    assert counts["eval_cases"] == 1
    assert counts["logs"] == 1
    assert held.body_text == "secret body"
    assert held.raw_source == b"raw original"
    assert expired.body_text is None
    assert expired.cleaned_body is None
    assert expired.raw_source is None
    assert expired.original_block is None
    assert expired.original_attachments == []
    assert expired.message_id_hash
    assert example.text == ""
    assert example.embedding is None
    assert example.expired_at is not None
    assert case.text == ""
    assert case.disabled_at is not None
    assert db_session.scalars(select(JobRun.error_detail)).one() is None
    assert db_session.scalar(
        select(Classification).where(Classification.thread_id == dropped["thread_id"])
    )


def test_a_confirmed_evaluation_case_is_kept(admin: TestClient, db_session: Session) -> None:
    confirm(
        admin,
        new_annotation(admin, db_session, "held-case", "Keep this evaluation text.", value="demo"),
        "eval_case",
    )
    case = db_session.scalars(select(EvalCase)).one()
    case.retention_until = date(2030, 1, 1)
    db_session.flush()

    apply_retention(db_session, SETTINGS, now=datetime(2028, 1, 1, tzinfo=UTC))

    assert case.text
    assert case.disabled_at is None


def test_audit_rows_cannot_be_edited_and_old_ones_are_purged(db_session: Session) -> None:
    fresh = record(db_session, actor_id=None, action="login")
    stale = AuditEvent(action="login", created_at=OLD)
    db_session.add(stale)
    db_session.flush()
    with pytest.raises(ProgrammingError, match="audit_event_immutable"), db_session.begin_nested():
        db_session.execute(
            update(AuditEvent).where(AuditEvent.id == fresh.id).values(action="edited")
        )

    removed = apply_retention(db_session, SETTINGS, now=NOW)["audit_events"]

    assert removed == 1
    assert db_session.get(AuditEvent, stale.id) is None
    assert db_session.get(AuditEvent, fresh.id) is not None


def test_deletion_clears_stored_text_unless_a_hold_is_active(
    admin: TestClient, db_session: Session
) -> None:
    source = new_annotation(admin, db_session, "delete-me", value="demo")
    message = db_session.get_one(Message, _message(db_session, "delete-me"))
    message.body_text = "secret"
    db_session.flush()
    held = set_hold(admin, source["thread_id"])
    assert held.status_code == 200, held.text
    blocked = admin.post(f"/api/threads/{source['thread_id']}/delete-content")
    assert blocked.status_code == 409
    assert blocked.json()["error"]["details"][0]["code"] == "legal_hold"
    assert message.body_text == "secret"

    released = admin.delete(f"/api/threads/{source['thread_id']}/legal-hold")
    assert released.status_code == 204
    deleted = admin.post(f"/api/threads/{source['thread_id']}/delete-content")
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["messages"] == 1
    assert deleted.json()["sent_digests"] == 0
    db_session.refresh(message)
    assert message.body_text is None
    assert db_session.scalar(
        select(Classification).where(Classification.thread_id == source["thread_id"])
    )


def test_a_restricted_sender_is_not_sent_to_the_model(db_session: Session) -> None:
    (thread_id,) = prepare(db_session, quote())
    db_session.add(ContentRestriction(target="domain", value="customer.example"))
    db_session.flush()
    client = Recorder()

    classify_threads(db_session, [thread_id], client=client, policy=POLICY)

    assert client.requests == []
    row = db_session.scalar(select(Classification).where(Classification.thread_id == thread_id))
    assert row is not None
    assert row.needs_review is True
    assert ReviewReason.RESTRICTED.value in row.review_reasons


def _message(session: Session, key: str) -> int:
    message_id = session.scalar(select(Message.id).where(Message.rfc_message_id == f"<{key}@x>"))
    assert message_id is not None
    return message_id


def set_hold(api: TestClient, thread_id: int):
    return api.put(
        f"/api/threads/{thread_id}/legal-hold",
        json={"expires_on": "2026-12-31", "reason": "open matter"},
    )
