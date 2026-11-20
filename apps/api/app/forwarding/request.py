"""Create, review and send a forward. Recipients are fixed when the request is saved."""

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, selectinload, sessionmaker

from app.access import can_see_thread, load_access, visible_messages
from app.admin.common import conflict, invalid
from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.delivery import EmailSender, OutgoingEmail, SendError, create_email_sender
from app.forwarding.compose import ComposedForward, compose_forward
from app.forwarding.original import ForwardError
from app.models import (
    AppUser,
    DepartmentScope,
    ForwardDelivery,
    ForwardRequest,
    MailGroup,
    Message,
    Thread,
)
from app.models.enums import ForwardDeliveryStatus, ForwardStatus, ForwardTarget, UserRole
from app.models.user import AppUser as User

_LOADED = (
    selectinload(ForwardRequest.deliveries),
    selectinload(ForwardRequest.thread),
    selectinload(ForwardRequest.requester),
    selectinload(ForwardRequest.reviewer),
)


@dataclass(frozen=True, slots=True)
class ForwardChoice:
    message_id: int | None
    user_ids: list[int]
    scope_id: int | None
    group_id: int | None
    review: bool


@dataclass(frozen=True, slots=True)
class PreviewMatch:
    message_ids: list[int]
    recipients: list[str]
    preview_id: UUID | None = None


def preview_forward(
    session: Session, user: User, thread_id: int, choice: ForwardChoice, settings: Settings
) -> tuple[list[Message], list[str], ComposedForward | None, str | None]:
    """Messages, recipients, the letter, and a refusal code when it cannot be sent."""
    messages = _messages(session, user, thread_id, choice.message_id)
    recipients = _recipients(session, choice)
    thread = session.get(Thread, thread_id)
    assert thread is not None
    try:
        composed = compose_forward(messages, thread, max_bytes=settings.forward_max_bytes)
    except ForwardError as exc:
        return messages, recipients, None, exc.code.value
    return messages, recipients, composed, None


def create_forward(
    session: Session,
    user: User,
    thread_id: int,
    choice: ForwardChoice,
    settings: Settings,
    *,
    expected: PreviewMatch | None = None,
) -> ForwardRequest:
    if expected is not None and expected.preview_id is not None:
        existing = _replayed_forward(session, user, thread_id, choice, expected)
        if existing is not None:
            return existing

    messages, recipients, composed, refusal = preview_forward(
        session, user, thread_id, choice, settings
    )
    if expected is not None and (
        expected.message_ids != [message.id for message in messages]
        or set(expected.recipients) != set(recipients)
    ):
        raise conflict("forward_preview_changed")
    thread = session.get(Thread, thread_id)
    assert thread is not None
    fields = dict(
        thread_id=thread.id,
        message_id=choice.message_id,
        message_ids=[message.id for message in messages],
        preview_id=expected.preview_id if expected else None,
        requester_id=user.id,
        target=ForwardTarget.MESSAGE if choice.message_id is not None else ForwardTarget.THREAD,
        review_required=choice.review,
        status=ForwardStatus.PENDING_REVIEW if choice.review else ForwardStatus.FAILED,
        subject=composed.subject if composed is not None else _fallback_subject(thread, messages),
        error_code=refusal,
    )
    if expected is None or expected.preview_id is None:
        forward = ForwardRequest(**fields)
        session.add(forward)
        session.flush()
    else:
        forward = session.scalar(
            insert(ForwardRequest)
            .values(**fields)
            .on_conflict_do_nothing(index_elements=["requester_id", "preview_id"])
            .returning(ForwardRequest)
        )
        if forward is None:
            existing = _replayed_forward(session, user, thread_id, choice, expected)
            assert existing is not None
            return existing
    for recipient in recipients:
        forward.deliveries.append(ForwardDelivery(recipient=recipient))
    session.flush()
    if choice.review and refusal is None:
        return forward
    if refusal is not None:
        _refuse(forward, refusal)
        return forward
    _deliver(session, forward, settings)
    return forward


def _replayed_forward(
    session: Session, user: User, thread_id: int, choice: ForwardChoice, expected: PreviewMatch
) -> ForwardRequest | None:
    existing = session.scalar(
        select(ForwardRequest)
        .where(
            ForwardRequest.requester_id == user.id,
            ForwardRequest.preview_id == expected.preview_id,
        )
        .options(*_LOADED)
    )
    if existing is None:
        return None
    if not can_see_thread(session, thread_id, load_access(session, user)):
        raise AppError(ErrorCode.NOT_FOUND, 404)
    if (
        existing.thread_id != thread_id
        or existing.message_id != choice.message_id
        or existing.review_required != choice.review
        or existing.message_ids != expected.message_ids
        or {row.recipient for row in existing.deliveries} != set(expected.recipients)
    ):
        raise conflict("forward_preview_changed")
    return existing


def approve_forward(
    session: Session, user: User, forward_id: int, settings: Settings
) -> ForwardRequest:
    forward = _locked(session, forward_id)
    if forward.status is ForwardStatus.SENT:
        return forward
    if forward.status is not ForwardStatus.PENDING_REVIEW:
        raise _closed()
    forward.reviewer_id = user.id
    forward.reviewed_at = _now()
    _deliver(session, forward, settings)
    return forward


def reject_forward(session: Session, user: User, forward_id: int) -> ForwardRequest:
    forward = _locked(session, forward_id)
    if forward.status is not ForwardStatus.PENDING_REVIEW:
        raise _closed()
    forward.status = ForwardStatus.REJECTED
    forward.reviewer_id = user.id
    forward.reviewed_at = _now()
    return forward


def retry_forward(
    session: Session, user: User, forward_id: int, settings: Settings
) -> ForwardRequest:
    forward = _locked(session, forward_id)
    if forward.requester_id != user.id and user.role is not UserRole.ADMIN:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    if forward.status in (ForwardStatus.PENDING_REVIEW, ForwardStatus.REJECTED):
        raise _closed()
    if forward.status is ForwardStatus.SENT:
        return forward
    _deliver(session, forward, settings)
    return forward


def list_forwards(session: Session, user: User, thread_id: int) -> list[ForwardRequest]:
    if not can_see_thread(session, thread_id, load_access(session, user)):
        raise AppError(ErrorCode.NOT_FOUND, 404)
    query = (
        select(ForwardRequest)
        .where(ForwardRequest.thread_id == thread_id)
        .options(*_LOADED)
        .order_by(ForwardRequest.id.desc())
    )
    if user.role is not UserRole.ADMIN:
        query = query.where(ForwardRequest.requester_id == user.id)
    return list(session.scalars(query))


def _messages(
    session: Session,
    user: User,
    thread_id: int,
    message_id: int | None,
    *,
    snapshot: list[int] | None = None,
    requested_at: datetime | None = None,
) -> list[Message]:
    access = load_access(session, user)
    if not can_see_thread(session, thread_id, access):
        raise AppError(ErrorCode.NOT_FOUND, 404)
    query = (
        select(Message)
        .where(Message.thread_id == thread_id)
        .options(
            selectinload(Message.original_attachments),
            selectinload(Message.exclusion),
            selectinload(Message.group_links),
        )
        .order_by(Message.internal_date, Message.id)
    )
    ids = snapshot if snapshot is not None else ([message_id] if message_id is not None else None)
    if ids is not None:
        query = query.where(Message.id.in_(ids))
    elif requested_at is not None:
        # Older requests did not record the previewed IDs. Exclude later arrivals.
        query = query.where(Message.created_at <= requested_at)
    rows = list(session.scalars(query))
    visible = visible_messages(rows, access)
    if not visible or (ids is not None and len(visible) != len(ids)):
        raise AppError(ErrorCode.NOT_FOUND, 404)
    return visible


def _recipients(session: Session, choice: ForwardChoice) -> list[str]:
    emails: list[str] = []
    if choice.user_ids:
        wanted = list(dict.fromkeys(choice.user_ids))
        rows = list(
            session.scalars(
                select(AppUser).where(AppUser.id.in_(wanted), AppUser.enabled.is_(True))
            )
        )
        if len(rows) != len(set(wanted)):
            raise invalid("body.user_ids", "not_found")
        emails.extend(row.email for row in rows)
    if choice.scope_id is not None:
        scope = session.get(
            DepartmentScope, choice.scope_id, options=[selectinload(DepartmentScope.members)]
        )
        if scope is None:
            raise invalid("body.scope_id", "not_found")
        emails.extend(member.email for member in scope.members if member.enabled)
    if choice.group_id is not None:
        group = session.get(MailGroup, choice.group_id)
        if group is None:
            raise invalid("body.group_id", "not_found")
        emails.append(group.address.lower())
    found: list[str] = []
    for email in emails:
        lowered = email.strip().lower()
        if lowered and lowered not in found:
            found.append(lowered)
    if not found:
        field = "body.scope_id" if choice.scope_id is not None else "body.user_ids"
        if choice.group_id is not None and not choice.user_ids and choice.scope_id is None:
            field = "body.group_id"
        raise invalid(field, "recipients_required")
    return found


def _deliver(session: Session, forward: ForwardRequest, settings: Settings) -> None:
    if forward.status is ForwardStatus.REJECTED:
        return
    requester = session.get(AppUser, forward.requester_id)
    assert requester is not None
    if not requester.enabled:
        _refuse(forward, "forward_access_lost")
        return
    try:
        messages = _messages(
            session,
            requester,
            forward.thread_id,
            forward.message_id,
            snapshot=forward.message_ids,
            requested_at=forward.created_at,
        )
    except AppError as exc:
        if exc.status_code not in (403, 404):
            raise
        _refuse(forward, "forward_access_lost")
        return
    try:
        composed = compose_forward(messages, forward.thread, max_bytes=settings.forward_max_bytes)
    except ForwardError as exc:
        forward.subject = forward.subject or _fallback_subject(forward.thread, messages)
        _refuse(forward, exc.code.value)
        return
    forward.subject = composed.subject
    forward.error_code = None
    sender = create_email_sender(settings, sessionmaker(bind=session.get_bind()))
    try:
        _send_pending(forward, composed, sender, settings.digest_sender)
    finally:
        sender.close()
    if all(row.status is ForwardDeliveryStatus.SENT for row in forward.deliveries):
        forward.status = ForwardStatus.SENT
    else:
        forward.status = ForwardStatus.FAILED


def _send_pending(
    forward: ForwardRequest, composed: ComposedForward, sender: EmailSender, sender_address: str
) -> None:
    now = _now()
    for delivery in forward.deliveries:
        if delivery.status is ForwardDeliveryStatus.SENT:
            continue
        email = OutgoingEmail(
            reference=f"forward-{forward.id}",
            sender=sender_address,
            recipient=delivery.recipient,
            subject=composed.subject,
            text=composed.text,
            html=composed.html,
            attachments=composed.attachments,
        )
        try:
            result = sender.send(email)
        except SendError as exc:
            delivery.status = ForwardDeliveryStatus.FAILED
            delivery.error_code = exc.code
            delivery.error_detail = exc.detail[:500] if exc.detail else None
            delivery.attempts += 1
            continue
        delivery.status = ForwardDeliveryStatus.SENT
        delivery.provider_message_id = result.provider_message_id
        delivery.error_code = None
        delivery.error_detail = None
        delivery.sent_at = now
        delivery.attempts += 1


def _fail_all(forward: ForwardRequest, code: str) -> None:
    for delivery in forward.deliveries:
        if delivery.status is ForwardDeliveryStatus.SENT:
            continue
        delivery.status = ForwardDeliveryStatus.FAILED
        delivery.error_code = code
        delivery.attempts += 1


def _refuse(forward: ForwardRequest, code: str) -> None:
    forward.error_code = code
    forward.status = ForwardStatus.FAILED
    _fail_all(forward, code)


def _locked(session: Session, forward_id: int) -> ForwardRequest:
    forward = session.get(ForwardRequest, forward_id, with_for_update=True, options=_LOADED)
    if forward is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    return forward


def _fallback_subject(thread: Thread, messages: list[Message]) -> str:
    if thread.subject:
        return thread.subject
    for message in messages:
        if message.subject:
            return message.subject
    return "Forwarded message"


def _closed() -> AppError:
    return AppError(ErrorCode.CONFLICT, 409, [{"code": "forward_closed"}])


def _now() -> datetime:
    return datetime.now(UTC)
