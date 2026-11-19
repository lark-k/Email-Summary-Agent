"""One request to forward stored mail, and one row per actual recipient.

Recipients are saved when the request is made. A later change to a department
scope does not add or remove anyone from that request. Sending again reuses the
same row, so a retry cannot create a second copy for someone already sent.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin
from app.models.enums import (
    ForwardDeliveryStatus,
    ForwardStatus,
    ForwardTarget,
    enum_type,
)
from app.models.message import Message
from app.models.thread import Thread
from app.models.user import AppUser


class ForwardRequest(TimestampMixin, Base):
    """A forward of one message or of the thread messages the requester could see."""

    __tablename__ = "forward_request"
    __table_args__ = (UniqueConstraint("requester_id", "preview_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    thread_id: Mapped[int] = mapped_column(ForeignKey("thread.id"), index=True)
    # Set when `target` is one message. Null means the whole visible thread.
    message_id: Mapped[int | None] = mapped_column(ForeignKey("message.id"))
    requester_id: Mapped[int] = mapped_column(ForeignKey("app_user.id"), index=True)
    preview_id: Mapped[UUID | None]
    # Null on requests from before the preview kept a snapshot.
    message_ids: Mapped[list[int] | None] = mapped_column(ARRAY(BigInteger))
    reviewer_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    target: Mapped[ForwardTarget] = mapped_column(enum_type(ForwardTarget, "forward_target"))
    review_required: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    status: Mapped[ForwardStatus] = mapped_column(
        enum_type(ForwardStatus, "forward_status"),
        default=ForwardStatus.PENDING_REVIEW,
        server_default=ForwardStatus.PENDING_REVIEW.value,
    )
    subject: Mapped[str | None] = mapped_column(Text)
    # Why the originals could not be sent. Per-recipient send errors live on the delivery.
    error_code: Mapped[str | None] = mapped_column(String(64))
    reviewed_at: Mapped[datetime | None]

    thread: Mapped[Thread] = relationship()
    message: Mapped[Message | None] = relationship()
    requester: Mapped[AppUser] = relationship(foreign_keys=[requester_id])
    reviewer: Mapped[AppUser | None] = relationship(foreign_keys=[reviewer_id])
    deliveries: Mapped[list["ForwardDelivery"]] = relationship(
        back_populates="forward",
        cascade="all, delete-orphan",
        order_by="ForwardDelivery.id",
    )


class ForwardDelivery(TimestampMixin, Base):
    """One recipient of one forward. A second attempt updates this row."""

    __tablename__ = "forward_delivery"
    __table_args__ = (
        CheckConstraint("recipient = lower(recipient)", name="recipient_lowercase"),
        CheckConstraint("attempts >= 0", name="attempts_non_negative"),
        UniqueConstraint("forward_id", "recipient"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    forward_id: Mapped[int] = mapped_column(
        ForeignKey("forward_request.id", ondelete="CASCADE"), index=True
    )
    recipient: Mapped[str] = mapped_column(String(320))
    status: Mapped[ForwardDeliveryStatus] = mapped_column(
        enum_type(ForwardDeliveryStatus, "forward_delivery_status"),
        default=ForwardDeliveryStatus.PENDING,
        server_default=ForwardDeliveryStatus.PENDING.value,
    )
    attempts: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    provider_message_id: Mapped[str | None] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_detail: Mapped[str | None] = mapped_column(Text)
    sent_at: Mapped[datetime | None]

    forward: Mapped[ForwardRequest] = relationship(back_populates="deliveries")
