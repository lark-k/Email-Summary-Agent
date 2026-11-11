from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin
from app.models.enums import ThreadStatus, enum_type

if TYPE_CHECKING:
    from app.models.classification import Classification
    from app.models.message import Message


class Thread(TimestampMixin, Base):
    """A conversation: the unit that is classified, summarized and counted."""

    __tablename__ = "thread"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    # Set when the thread comes from Gmail; local imports thread by message headers.
    gmail_thread_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    subject: Mapped[str | None] = mapped_column(Text)
    status: Mapped[ThreadStatus] = mapped_column(
        enum_type(ThreadStatus, "thread_status"),
        default=ThreadStatus.NEW,
        server_default=ThreadStatus.NEW.value,
    )
    # When an admin last claimed the thread; replayed with the mail to derive `status`.
    claimed_at: Mapped[datetime | None]
    first_message_at: Mapped[datetime | None]
    last_message_at: Mapped[datetime | None]
    # Latest kept customer mail; threads newer than their classification are classified.
    last_customer_message_at: Mapped[datetime | None] = mapped_column(index=True)

    messages: Mapped[list["Message"]] = relationship(
        back_populates="thread", order_by="Message.internal_date"
    )
    classification: Mapped["Classification | None"] = relationship(back_populates="thread")
