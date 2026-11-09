from datetime import datetime

from sqlalchemy import ColumnElement, ForeignKey, String, exists, func, select, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin
from app.models.enums import GroupMatch, enum_type
from app.models.message import Message


class MailGroup(TimestampMixin, Base):
    """A Google Group the collector mailbox is subscribed to."""

    __tablename__ = "mail_group"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Stored lowercase.
    address: Mapped[str] = mapped_column(String(320), unique=True)
    # `List-Id` value without angle brackets, e.g. `sales.example.com`.
    list_id: Mapped[str | None] = mapped_column(String(255), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    enabled: Mapped[bool] = mapped_column(default=True, server_default=text("true"))

    message_links: Mapped[list["MessageGroup"]] = relationship(back_populates="mail_group")


class MessageGroup(Base):
    """A message stored once and linked to every group it was sent to.

    A message with no link belongs to the unknown group; use `in_unknown_group()`.
    """

    __tablename__ = "message_group"

    message_id: Mapped[int] = mapped_column(
        ForeignKey("message.id", ondelete="CASCADE"), primary_key=True
    )
    mail_group_id: Mapped[int] = mapped_column(
        ForeignKey("mail_group.id"), primary_key=True, index=True
    )
    matched_by: Mapped[GroupMatch] = mapped_column(enum_type(GroupMatch, "group_match"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())

    message: Mapped["Message"] = relationship(back_populates="group_links")
    mail_group: Mapped[MailGroup] = relationship(back_populates="message_links")


def in_unknown_group() -> ColumnElement[bool]:
    """Filter for messages that matched no registered group."""
    return ~exists(select(MessageGroup.message_id).where(MessageGroup.message_id == Message.id))
