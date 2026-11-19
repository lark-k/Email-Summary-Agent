"""Forward one message or a visible thread, with an optional review before sending."""

from datetime import datetime
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.access import can_see_thread, load_access
from app.admin.auth import AdminUser, AppSettings, CurrentUser, DbSession
from app.admin.common import GroupInfo
from app.core.errors import AppError, ErrorCode
from app.forwarding.compose import ComposedForward
from app.forwarding.request import (
    ForwardChoice,
    PreviewMatch,
    approve_forward,
    create_forward,
    list_forwards,
    preview_forward,
    reject_forward,
    retry_forward,
)
from app.models import AppUser, DepartmentScope, ForwardRequest, MailGroup, Message
from app.models.enums import ForwardDeliveryStatus, ForwardStatus, ForwardTarget, SenderKind

router = APIRouter(prefix="/api")

Ids = Annotated[list[int], Field(max_length=200)]


class ForwardWrite(BaseModel):
    """`message_id` empty forwards every message of the thread the requester can see."""

    model_config = ConfigDict(extra="forbid")

    message_id: int | None = None
    user_ids: Ids = Field(default_factory=list)
    scope_id: int | None = None
    group_id: int | None = None
    review: bool = False


class ForwardSelection(BaseModel):
    message_ids: list[int]
    recipients: list[str]
    preview_id: UUID | None = None


class ForwardCreate(ForwardWrite):
    expected: ForwardSelection | None = None


class ForwardUser(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str | None
    email: str


class ForwardScope(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str


class ForwardRecipients(BaseModel):
    users: list[ForwardUser]
    scopes: list[ForwardScope]
    groups: list[GroupInfo]


class PreviewAttachment(BaseModel):
    filename: str
    content_type: str | None
    size: int


class PreviewMessage(BaseModel):
    id: int
    from_address: str | None
    from_name: str | None
    sender_kind: SenderKind | None
    sent_at: datetime
    subject: str | None
    body_text: str | None
    attachments: list[PreviewAttachment]


class ForwardPreview(BaseModel):
    preview_id: UUID
    messages: list[PreviewMessage]
    recipients: list[str]
    subject: str | None
    text: str | None
    # Set when the originals cannot be sent. `text` is then empty.
    refusal: str | None


class DeliveryItem(BaseModel):
    id: int
    recipient: str
    status: ForwardDeliveryStatus
    attempts: int
    error_code: str | None
    sent_at: datetime | None


class ForwardItem(BaseModel):
    id: int
    thread_id: int
    message_id: int | None
    requester_id: int
    reviewer_id: int | None
    requester: ForwardUser
    reviewer: ForwardUser | None
    target: ForwardTarget
    review_required: bool
    status: ForwardStatus
    subject: str | None
    error_code: str | None
    created_at: datetime
    reviewed_at: datetime | None
    deliveries: list[DeliveryItem]


def _choice(body: ForwardWrite) -> ForwardChoice:
    return ForwardChoice(
        message_id=body.message_id,
        user_ids=list(body.user_ids),
        scope_id=body.scope_id,
        group_id=body.group_id,
        review=body.review,
    )


def _preview_message(message: Message) -> PreviewMessage:
    when = message.sent_at or message.internal_date
    return PreviewMessage(
        id=message.id,
        from_address=message.from_address,
        from_name=message.from_name,
        sender_kind=message.sender_kind,
        sent_at=when,
        subject=message.subject,
        body_text=message.body_text if message.body_text else message.body_html,
        attachments=[
            PreviewAttachment(
                filename=item.filename,
                content_type=item.content_type,
                size=len(item.content or b""),
            )
            for item in message.original_attachments
        ],
    )


def _item(forward: ForwardRequest) -> ForwardItem:
    return ForwardItem(
        id=forward.id,
        thread_id=forward.thread_id,
        message_id=forward.message_id,
        requester_id=forward.requester_id,
        reviewer_id=forward.reviewer_id,
        requester=ForwardUser.model_validate(forward.requester),
        reviewer=ForwardUser.model_validate(forward.reviewer) if forward.reviewer else None,
        target=forward.target,
        review_required=forward.review_required,
        status=forward.status,
        subject=forward.subject,
        error_code=forward.error_code,
        created_at=forward.created_at,
        reviewed_at=forward.reviewed_at,
        deliveries=[
            DeliveryItem(
                id=row.id,
                recipient=row.recipient,
                status=row.status,
                attempts=row.attempts,
                error_code=row.error_code,
                sent_at=row.sent_at,
            )
            for row in forward.deliveries
        ],
    )


def _preview_body(
    messages: list[Message],
    recipients: list[str],
    composed: ComposedForward | None,
    refusal: str | None,
) -> ForwardPreview:
    return ForwardPreview(
        preview_id=uuid4(),
        messages=[_preview_message(message) for message in messages],
        recipients=recipients,
        subject=composed.subject if composed is not None else None,
        text=composed.text if composed is not None else None,
        refusal=refusal,
    )


@router.post("/threads/{thread_id}/forwards/preview", response_model=ForwardPreview)
def preview(
    thread_id: int, body: ForwardWrite, user: CurrentUser, session: DbSession, settings: AppSettings
) -> ForwardPreview:
    messages, recipients, composed, refusal = preview_forward(
        session, user, thread_id, _choice(body), settings
    )
    return _preview_body(messages, recipients, composed, refusal)


@router.get("/threads/{thread_id}/forwards/recipients", response_model=ForwardRecipients)
def recipients(thread_id: int, user: CurrentUser, session: DbSession) -> ForwardRecipients:
    if not can_see_thread(session, thread_id, load_access(session, user)):
        raise AppError(ErrorCode.NOT_FOUND, 404)
    users = session.scalars(
        select(AppUser).where(AppUser.enabled.is_(True)).order_by(AppUser.email, AppUser.id)
    )
    scopes = session.scalars(
        select(DepartmentScope).order_by(DepartmentScope.name, DepartmentScope.id)
    )
    groups = session.scalars(select(MailGroup).order_by(MailGroup.name, MailGroup.id))
    return ForwardRecipients(
        users=[ForwardUser.model_validate(row) for row in users],
        scopes=[ForwardScope.model_validate(row) for row in scopes],
        groups=[GroupInfo.model_validate(row) for row in groups],
    )


@router.post("/threads/{thread_id}/forwards", response_model=ForwardItem, status_code=201)
def create(
    thread_id: int,
    body: ForwardCreate,
    user: CurrentUser,
    session: DbSession,
    settings: AppSettings,
) -> ForwardItem:
    expected = (
        PreviewMatch(body.expected.message_ids, body.expected.recipients, body.expected.preview_id)
        if body.expected
        else None
    )
    forward = create_forward(session, user, thread_id, _choice(body), settings, expected=expected)
    session.commit()
    session.refresh(forward)
    return _item(forward)


@router.get("/threads/{thread_id}/forwards", response_model=list[ForwardItem])
def forwards(thread_id: int, user: CurrentUser, session: DbSession) -> list[ForwardItem]:
    return [_item(row) for row in list_forwards(session, user, thread_id)]


@router.post("/forwards/{forward_id}/approve", response_model=ForwardItem)
def approve(
    forward_id: int, user: AdminUser, session: DbSession, settings: AppSettings
) -> ForwardItem:
    forward = approve_forward(session, user, forward_id, settings)
    session.commit()
    session.refresh(forward)
    return _item(forward)


@router.post("/forwards/{forward_id}/reject", response_model=ForwardItem)
def reject(forward_id: int, user: AdminUser, session: DbSession) -> ForwardItem:
    forward = reject_forward(session, user, forward_id)
    session.commit()
    session.refresh(forward)
    return _item(forward)


@router.post("/forwards/{forward_id}/retry", response_model=ForwardItem)
def retry(
    forward_id: int, user: CurrentUser, session: DbSession, settings: AppSettings
) -> ForwardItem:
    forward = retry_forward(session, user, forward_id, settings)
    session.commit()
    session.refresh(forward)
    return _item(forward)
