"""Forward one message or a visible thread, with an optional review before sending."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from app.admin.auth import AdminUser, AppSettings, CurrentUser, DbSession
from app.forwarding.compose import ComposedForward
from app.forwarding.request import (
    ForwardChoice,
    approve_forward,
    create_forward,
    list_forwards,
    preview_forward,
    reject_forward,
    retry_forward,
)
from app.models import ForwardRequest, Message
from app.models.enums import ForwardDeliveryStatus, ForwardStatus, ForwardTarget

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


class PreviewAttachment(BaseModel):
    filename: str
    content_type: str | None
    size: int


class PreviewMessage(BaseModel):
    id: int
    from_address: str | None
    from_name: str | None
    sent_at: datetime
    subject: str | None
    body_text: str | None
    attachments: list[PreviewAttachment]


class ForwardPreview(BaseModel):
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


@router.post("/threads/{thread_id}/forwards", response_model=ForwardItem, status_code=201)
def create(
    thread_id: int, body: ForwardWrite, user: CurrentUser, session: DbSession, settings: AppSettings
) -> ForwardItem:
    forward = create_forward(session, user, thread_id, _choice(body), settings)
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
