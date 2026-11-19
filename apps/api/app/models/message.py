from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Index,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import EMPTY_ARRAY, EMPTY_JSON_OBJECT, Base, TimestampMixin
from app.models.enums import MessageSource, ResultSource, SenderKind, enum_type

# Set when the raw message was too large to keep. A forward then fails.
ORIGINAL_TOO_LARGE = "too_large"

if TYPE_CHECKING:
    from app.models.exclusion import Exclusion
    from app.models.mail_group import MessageGroup
    from app.models.thread import Thread


class Message(TimestampMixin, Base):
    """One email, stored once regardless of how many groups it reached."""

    __tablename__ = "message"
    # Threading looks up replies by any Message-ID they reference.
    __table_args__ = (
        Index("ix_message_reference_ids", "reference_ids", postgresql_using="gin"),
        CheckConstraint(
            "original_block IS NULL OR original_block = 'too_large'",
            name="original_block_known",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    # Normalized Message-ID, or a content fingerprint when the header is missing.
    dedup_key: Mapped[str] = mapped_column(Text, unique=True)
    rfc_message_id: Mapped[str | None] = mapped_column(Text)
    thread_id: Mapped[int | None] = mapped_column(ForeignKey("thread.id"), index=True)

    source: Mapped[MessageSource] = mapped_column(enum_type(MessageSource, "message_source"))
    # File path or Gmail message id, for tracing an import back to its origin.
    source_ref: Mapped[str | None] = mapped_column(Text)

    in_reply_to: Mapped[str | None] = mapped_column(Text, index=True)
    # Message-IDs from the `References` header, oldest first.
    reference_ids: Mapped[list[str]] = mapped_column(default=list, server_default=EMPTY_ARRAY)

    subject: Mapped[str | None] = mapped_column(Text)
    from_address: Mapped[str | None] = mapped_column(String(320), index=True)
    from_name: Mapped[str | None] = mapped_column(Text)
    to_addresses: Mapped[list[str]] = mapped_column(default=list, server_default=EMPTY_ARRAY)
    cc_addresses: Mapped[list[str]] = mapped_column(default=list, server_default=EMPTY_ARRAY)
    # Headers the rule filters need (lowercased name -> list of values), not the full header set.
    headers: Mapped[dict[str, Any]] = mapped_column(default=dict, server_default=EMPTY_JSON_OBJECT)
    # Set when the message is threaded, from the configured company domains.
    sender_kind: Mapped[SenderKind | None] = mapped_column(enum_type(SenderKind, "sender_kind"))

    # `Date` header as sent.
    sent_at: Mapped[datetime | None]
    # Business time: Gmail internalDate, or the parsed `Date` for local imports. Stored in UTC.
    internal_date: Mapped[datetime] = mapped_column(index=True)

    body_text: Mapped[str | None] = mapped_column(Text)
    body_html: Mapped[str | None] = mapped_column(Text)
    # Set by cleaning: the new text without quotes, signature and disclaimers ("" when the
    # mail has no text), and the sender's signature block, which can name the customer.
    cleaned_body: Mapped[str | None] = mapped_column(Text)
    signature: Mapped[str | None] = mapped_column(Text)
    locked_fields: Mapped[list[str]] = mapped_column(default=list, server_default=EMPTY_ARRAY)
    result_source: Mapped[ResultSource] = mapped_column(
        enum_type(ResultSource, "message_result_source"),
        default=ResultSource.LIVE,
        server_default=ResultSource.LIVE.value,
    )
    attachment_names: Mapped[list[str]] = mapped_column(default=list, server_default=EMPTY_ARRAY)
    # RFC 5322 bytes kept for forwarding. Classification still uses the text fields above.
    raw_source: Mapped[bytes | None] = mapped_column(LargeBinary)
    # Why `raw_source` was left empty on purpose. Null means it was never supplied.
    original_block: Mapped[str | None] = mapped_column(String(32))
    # SHA-256 of the Message-ID, kept after the body is removed.
    message_id_hash: Mapped[str | None] = mapped_column(String(64))
    bodies_expired_at: Mapped[datetime | None]

    # Gmail metadata kept explicitly, never inferred from the body.
    gmail_message_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    gmail_thread_id: Mapped[str | None] = mapped_column(String(64), index=True)
    gmail_history_id: Mapped[str | None] = mapped_column(String(32))
    gmail_label_ids: Mapped[list[str]] = mapped_column(default=list, server_default=EMPTY_ARRAY)

    thread: Mapped["Thread | None"] = relationship(back_populates="messages")
    group_links: Mapped[list["MessageGroup"]] = relationship(
        back_populates="message", cascade="all, delete-orphan", passive_deletes=True
    )
    exclusion: Mapped["Exclusion | None"] = relationship(
        back_populates="message", cascade="all, delete-orphan", passive_deletes=True
    )
    original_attachments: Mapped[list["MessageAttachment"]] = relationship(
        back_populates="message",
        cascade="all, delete-orphan",
        order_by="MessageAttachment.position",
    )


class MessageAttachment(Base):
    """Bytes of one named part. A null `content` means the name was seen but not obtained."""

    __tablename__ = "message_attachment"
    __table_args__ = (
        CheckConstraint("position >= 0", name="position_non_negative"),
        UniqueConstraint("message_id", "position"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    message_id: Mapped[int] = mapped_column(
        ForeignKey("message.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int]
    filename: Mapped[str] = mapped_column(Text)
    content_type: Mapped[str | None] = mapped_column(String(255))
    content: Mapped[bytes | None] = mapped_column(LargeBinary)

    message: Mapped[Message] = relationship(back_populates="original_attachments")
