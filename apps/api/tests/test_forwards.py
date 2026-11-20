"""Forwarding sends the stored original from the system address, once per recipient."""

from datetime import UTC, datetime, timedelta
from email import message_from_bytes
from email.policy import default as email_policy
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.delivery.base import OutgoingEmail, SendError, SendResult
from app.models import DepartmentScope, MailGroup, Message, MessageAttachment, MessageGroup, Thread
from app.models.enums import GroupMatch, MessageSource, SenderKind, UserRole
from app.models.forward import ForwardRequest
from tests.api_utils import ADMIN, add_user, sign_in

SENDER = "digest-agent@example.com"
WHEN = datetime(2026, 11, 5, 2, 0, tzinfo=UTC)


class Once:
    """Fails the first send, then accepts the rest."""

    def __init__(self) -> None:
        self.sent: list[str] = []
        self.calls = 0

    def send(self, email: OutgoingEmail) -> SendResult:
        self.calls += 1
        if self.calls == 1:
            raise SendError("mailbox_busy", "try again")
        self.sent.append(email.recipient)
        return SendResult(provider_message_id=f"id-{self.calls}")

    def close(self) -> None:
        return None


def _message(
    session: Session,
    thread: Thread,
    *,
    key: str,
    subject: str,
    body: str,
    sender: str = "buyer@customer.example",
    raw: bytes | None = b"raw",
    filename: str | None = "quote.pdf",
) -> Message:
    message = Message(
        dedup_key=key,
        source=MessageSource.FILE,
        internal_date=WHEN,
        sent_at=WHEN,
        thread_id=thread.id,
        subject=subject,
        from_address=sender,
        from_name="Buyer",
        body_text=body,
        raw_source=raw,
        attachment_names=[filename] if filename else [],
    )
    session.add(message)
    session.flush()
    if filename and raw is not None:
        session.add(
            MessageAttachment(
                message_id=message.id,
                position=0,
                filename=filename,
                content_type="application/pdf",
                content=b"%PDF",
            )
        )
        session.flush()
    return message


def _group(session: Session, address: str, name: str) -> MailGroup:
    group = MailGroup(
        address=address, name=name, list_id=address.partition("@")[0] + ".example.com"
    )
    session.add(group)
    session.flush()
    return group


def _link(session: Session, message: Message, group: MailGroup) -> None:
    session.add(
        MessageGroup(message_id=message.id, mail_group_id=group.id, matched_by=GroupMatch.LIST_ID)
    )
    session.flush()


@pytest.fixture
def outbox(app, tmp_path: Path) -> Path:
    app.state.settings.outbox_dir = tmp_path
    app.state.settings.digest_sender = SENDER
    return tmp_path


def _letters(directory: Path) -> list[Path]:
    return sorted(directory.glob("*.eml"))


def _plain(path: Path) -> str:
    parsed = message_from_bytes(path.read_bytes(), policy=email_policy)
    body = parsed.get_body(preferencelist=("plain",))
    assert body is not None
    return body.get_content()


def _expected(preview: dict) -> dict:
    return {
        "preview_id": preview["preview_id"],
        "message_ids": [message["id"] for message in preview["messages"]],
        "recipients": preview["recipients"],
    }


class TestSend:
    def test_outbox_matches_the_preview(
        self, api: TestClient, db_session: Session, outbox: Path
    ) -> None:
        sign_in(api, db_session)
        colleague = add_user(db_session, "colleague@example.com", name="Colleague")
        thread = Thread(subject="Quote")
        db_session.add(thread)
        db_session.flush()
        message = _message(
            db_session, thread, key="<q@x>", subject="Quote", body="Please send a quote."
        )

        preview = api.post(
            f"/api/threads/{thread.id}/forwards/preview",
            json={"message_id": message.id, "user_ids": [colleague.id]},
        )
        assert preview.status_code == 200, preview.text
        shown = preview.json()
        assert shown["refusal"] is None
        assert shown["text"].count("Please send a quote.") == 1
        assert "Buyer <buyer@customer.example>" in shown["text"]
        assert "Date: 2026-11-05 02:00:00 UTC" in shown["text"]
        assert shown["messages"][0]["attachments"][0]["filename"] == "quote.pdf"

        base = f"/api/threads/{thread.id}/forwards"
        choice = {"message_id": message.id, "user_ids": [colleague.id]}
        submission = {**choice, "expected": _expected(shown)}
        created = api.post(base, json=submission)
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["status"] == "sent"
        assert body["requester_id"]
        assert body["deliveries"][0]["recipient"] == "colleague@example.com"
        assert body["deliveries"][0]["status"] == "sent"

        (letter,) = _letters(outbox)
        parsed = message_from_bytes(letter.read_bytes(), policy=email_policy)
        assert SENDER in parsed["From"]
        assert "buyer@customer.example" not in parsed["From"]
        assert parsed["Subject"] == "Quote"
        assert shown["text"] == _plain(letter).replace("\r\n", "\n")
        attachment = next(parsed.iter_attachments())
        assert attachment.get_filename() == "quote.pdf"
        assert attachment.get_payload(decode=True) == b"%PDF"

        repeated = api.post(base, json=submission)
        assert repeated.status_code == 201, repeated.text
        assert repeated.json()["id"] == body["id"]
        assert len(api.get(base).json()) == 1
        again = api.post(f"/api/forwards/{body['id']}/retry")
        assert again.status_code == 200, again.text
        assert len(_letters(outbox)) == 1
        assert again.json()["deliveries"][0]["attempts"] == 1
        changed = api.post(base, json={**submission, "review": True})
        assert changed.status_code == 409

        fresh = api.post(f"{base}/preview", json=choice)
        assert fresh.status_code == 200
        separate = api.post(base, json={**choice, "expected": _expected(fresh.json())})
        assert separate.status_code == 201, separate.text
        assert separate.json()["id"] != body["id"]
        assert len(_letters(outbox)) == 2

    def test_review_holds_the_message_until_approval(
        self, api: TestClient, db_session: Session, outbox: Path
    ) -> None:
        sign_in(api, db_session)
        colleague = add_user(db_session, "colleague@example.com")
        thread = Thread(subject="Quote")
        db_session.add(thread)
        db_session.flush()
        message = _message(
            db_session, thread, key="<q@x>", subject="Quote", body="Please send a quote."
        )

        created = api.post(
            f"/api/threads/{thread.id}/forwards",
            json={"message_id": message.id, "user_ids": [colleague.id], "review": True},
        )
        assert created.status_code == 201, created.text
        forward_id = created.json()["id"]
        assert created.json()["status"] == "pending_review"
        assert created.json()["requester"]["email"] == ADMIN
        assert _letters(outbox) == []

        rejected = api.post(
            f"/api/threads/{thread.id}/forwards",
            json={"message_id": message.id, "user_ids": [colleague.id], "review": True},
        ).json()
        assert api.post(f"/api/forwards/{rejected['id']}/reject").status_code == 200
        assert api.post(f"/api/forwards/{rejected['id']}/reject").status_code == 409
        assert api.post(f"/api/forwards/{rejected['id']}/approve").status_code == 409
        assert api.post(f"/api/forwards/{rejected['id']}/retry").status_code == 409
        assert _letters(outbox) == []

        approved = api.post(f"/api/forwards/{forward_id}/approve")
        assert approved.status_code == 200, approved.text
        assert approved.json()["status"] == "sent"
        assert approved.json()["reviewer_id"]
        assert approved.json()["reviewer"]["email"] == ADMIN
        assert api.post(f"/api/forwards/{forward_id}/approve").status_code == 200
        assert len(_letters(outbox)) == 1

    def test_changed_recipients_require_a_fresh_preview(
        self, api: TestClient, db_session: Session, outbox: Path
    ) -> None:
        sign_in(api, db_session)
        colleague = add_user(db_session, "colleague@example.com")
        added = add_user(db_session, "added@example.com")
        scope = DepartmentScope(name="Desk", name_key="desk", members=[colleague])
        thread = Thread(subject="Quote")
        db_session.add_all([scope, thread])
        db_session.flush()
        _message(db_session, thread, key="<q@x>", subject="Quote", body="Quote")
        base = f"/api/threads/{thread.id}/forwards"
        choice = {"scope_id": scope.id}
        preview = api.post(f"{base}/preview", json=choice)
        assert preview.status_code == 200
        assert preview.json()["recipients"] == [colleague.email]
        scope.members.append(added)
        db_session.flush()

        response = api.post(
            base,
            json={
                **choice,
                "expected": _expected(preview.json()),
            },
        )

        assert response.status_code == 409
        assert response.json()["error"]["details"] == [{"code": "forward_preview_changed"}]
        assert api.get(base).json() == []
        assert _letters(outbox) == []

    def test_lost_access_is_recorded_when_a_request_is_approved(
        self, api: TestClient, db_session: Session, outbox: Path
    ) -> None:
        reviewer = add_user(db_session, ADMIN, UserRole.ADMIN)
        requester = sign_in(api, db_session, UserRole.VIEWER)
        colleague = add_user(db_session, "colleague@example.com")
        thread = Thread(subject="Quote")
        db_session.add(thread)
        db_session.flush()
        group = _group(db_session, "sales@example.com", "Sales")
        visible = _message(db_session, thread, key="<q@x>", subject="Quote", body="Quote")
        _link(db_session, visible, group)
        created = api.post(
            f"/api/threads/{thread.id}/forwards",
            json={"user_ids": [colleague.id], "review": True},
        )
        assert created.status_code == 201, created.text
        requester.enabled = False
        db_session.flush()
        assert api.post("/api/auth/login", json={"email": reviewer.email}).status_code == 200

        approved = api.post(f"/api/forwards/{created.json()['id']}/approve")
        assert approved.status_code == 200, approved.text
        result = approved.json()
        assert result["status"] == "failed"
        assert result["error_code"] == "forward_access_lost"
        assert result["deliveries"][0]["error_code"] == "forward_access_lost"
        assert result["reviewer"]["email"] == reviewer.email
        assert _letters(outbox) == []

    @pytest.mark.parametrize("reason", ["original_missing", "too_large", "attachment_unavailable"])
    def test_an_unavailable_original_is_explained_and_not_sent(
        self, api: TestClient, db_session: Session, outbox: Path, reason: str
    ) -> None:
        sign_in(api, db_session)
        colleague = add_user(db_session, "colleague@example.com")
        thread = Thread(subject="Quote")
        db_session.add(thread)
        db_session.flush()
        message = _message(
            db_session,
            thread,
            key="<q@x>",
            subject="Quote",
            body="Please send a quote.",
            raw=None if reason == "original_missing" else b"raw",
            filename="quote.pdf" if reason == "attachment_unavailable" else None,
        )
        if reason == "too_large":
            message.original_block = "too_large"
        if reason == "attachment_unavailable":
            message.original_attachments[0].content = None
        db_session.flush()

        base = f"/api/threads/{thread.id}/forwards"
        choice = {"message_id": message.id, "user_ids": [colleague.id]}
        preview = api.post(f"{base}/preview", json=choice)
        assert preview.status_code == 200
        assert preview.json()["refusal"] == reason
        assert preview.json()["text"] is None
        created = api.post(base, json={**choice, "expected": _expected(preview.json())})
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["status"] == "failed"
        assert body["error_code"] == reason
        assert body["deliveries"][0]["error_code"] == reason
        assert "summary" not in body
        assert _letters(outbox) == []


class TestScope:
    def test_a_thread_forward_keeps_mail_the_requester_cannot_see(
        self, api: TestClient, db_session: Session, outbox: Path
    ) -> None:
        viewer = sign_in(api, db_session, UserRole.VIEWER, open_scope=False)
        colleague = add_user(db_session, "colleague@example.com")
        sales = _group(db_session, "sales@example.com", "Sales")
        support = _group(db_session, "support@example.com", "Support")
        scope = DepartmentScope(name="Sales desk", name_key=f"sales-desk-{viewer.id}")
        scope.groups = [sales]
        scope.members = [viewer]
        db_session.add(scope)
        thread = Thread(subject="Quote")
        db_session.add(thread)
        db_session.flush()
        visible = _message(
            db_session, thread, key="<sales@x>", subject="Quote", body="Visible to sales."
        )
        hidden = _message(
            db_session,
            thread,
            key="<support@x>",
            subject="Internal",
            body="Hidden from sales.",
            filename=None,
        )
        _link(db_session, visible, sales)
        _link(db_session, hidden, support)

        visible.sender_kind = SenderKind.INTERNAL
        disabled = add_user(db_session, "disabled@example.com", enabled=False)
        base = f"/api/threads/{thread.id}/forwards"
        choices = api.get(f"{base}/recipients")
        assert choices.status_code == 200, choices.text
        assert colleague.id in {user["id"] for user in choices.json()["users"]}
        assert disabled.id not in {user["id"] for user in choices.json()["users"]}
        assert choices.json()["scopes"] == [{"id": scope.id, "name": scope.name}]
        assert api.get("/api/scopes/users").status_code == 403
        assert api.get("/api/threads/999999/forwards/recipients").status_code == 404
        preview = api.post(f"{base}/preview", json={"user_ids": [colleague.id]})
        assert preview.status_code == 200, preview.text
        (shown,) = preview.json()["messages"]
        assert (shown["id"], shown["sender_kind"]) == (visible.id, "internal")
        assert "Hidden from sales." not in preview.json()["text"]
        assert (
            api.post(
                f"{base}/preview", json={"message_id": hidden.id, "user_ids": [colleague.id]}
            ).status_code
            == 404
        )

        created = api.post(
            f"/api/threads/{thread.id}/forwards",
            json={"user_ids": [colleague.id]},
        )
        assert created.status_code == 201, created.text
        text = _plain(_letters(outbox)[0])
        assert "Visible to sales." in text
        assert "Hidden from sales." not in text

    @pytest.mark.parametrize("legacy_request", [False, True], ids=["snapshot", "legacy"])
    def test_review_keeps_the_previewed_thread_and_department_recipients(
        self, api: TestClient, db_session: Session, outbox: Path, legacy_request: bool
    ) -> None:
        sign_in(api, db_session)
        alice = add_user(db_session, "alice@example.com", name="Alice")
        bob = add_user(db_session, "bob@example.com", name="Bob")
        scope = DepartmentScope(name="Desk", name_key="desk")
        scope.members = [alice]
        db_session.add(scope)
        thread = Thread(subject="Quote")
        db_session.add(thread)
        db_session.flush()
        _message(db_session, thread, key="<q@x>", subject="Quote", body="Please send a quote.")
        reply = _message(
            db_session, thread, key="<r@x>", subject="Re: Quote", body="Internal reply."
        )
        reply.sender_kind = SenderKind.INTERNAL
        db_session.flush()
        base = f"/api/threads/{thread.id}/forwards"
        choice = {"scope_id": scope.id, "review": True}
        preview = api.post(f"{base}/preview", json=choice)
        assert preview.status_code == 200
        shown = preview.json()
        assert shown["messages"][1]["sender_kind"] == "internal"
        assert "Internal reply." in shown["text"]
        submission = {**choice, "expected": _expected(shown)}
        created = api.post(base, json=submission)
        assert created.status_code == 201, created.text
        forward_id = created.json()["id"]
        assert [row["recipient"] for row in created.json()["deliveries"]] == ["alice@example.com"]

        scope.members.append(bob)
        later = _message(
            db_session, thread, key="<new@x>", subject="Re: Quote", body="Later reply."
        )
        if legacy_request:
            forward = db_session.get_one(ForwardRequest, forward_id)
            forward.preview_id = None
            forward.message_ids = None
            later.created_at = forward.created_at + timedelta(seconds=1)
        db_session.flush()
        if not legacy_request:
            repeated = api.post(base, json=submission)
            assert repeated.status_code == 201
            assert repeated.json()["id"] == forward_id
            assert _letters(outbox) == []
        approved = api.post(f"/api/forwards/{forward_id}/approve")
        assert approved.status_code == 200, approved.text
        assert [row["recipient"] for row in approved.json()["deliveries"]] == ["alice@example.com"]
        (letter,) = _letters(outbox)
        assert letter.name == f"forward-{forward_id}--alice@example.com.eml"
        assert shown["text"] == _plain(letter).replace("\r\n", "\n")

    def test_a_mail_group_is_one_recipient(
        self, api: TestClient, db_session: Session, outbox: Path
    ) -> None:
        sign_in(api, db_session)
        group = _group(db_session, "sales@example.com", "Sales")
        thread = Thread(subject="Quote")
        db_session.add(thread)
        db_session.flush()
        message = _message(
            db_session, thread, key="<q@x>", subject="Quote", body="Please send a quote."
        )

        created = api.post(
            f"/api/threads/{thread.id}/forwards",
            json={"message_id": message.id, "group_id": group.id},
        )
        assert created.status_code == 201, created.text
        assert created.json()["deliveries"][0]["recipient"] == "sales@example.com"
        assert len(_letters(outbox)) == 1


def test_a_failed_recipient_is_sent_once_on_retry(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.config import Settings
    from app.forwarding import request as request_module
    from app.forwarding.request import ForwardChoice, create_forward, retry_forward

    requester = add_user(db_session, ADMIN, UserRole.ADMIN)
    colleague = add_user(db_session, "colleague@example.com")
    thread = Thread(subject="Quote")
    db_session.add(thread)
    db_session.flush()
    message = _message(
        db_session, thread, key="<q@x>", subject="Quote", body="Please send a quote."
    )
    sender = Once()
    monkeypatch.setattr(
        request_module, "create_email_sender", lambda _settings, _factory=None: sender
    )
    settings = Settings(_env_file=None, digest_sender=SENDER, email_sender="file")

    forward = create_forward(
        db_session,
        requester,
        thread.id,
        ForwardChoice(message.id, [colleague.id], None, None, False),
        settings,
    )
    assert forward.status.value == "failed"
    assert sender.sent == []

    retry_forward(db_session, requester, forward.id, settings)
    retry_forward(db_session, requester, forward.id, settings)

    assert sender.sent == ["colleague@example.com"]
