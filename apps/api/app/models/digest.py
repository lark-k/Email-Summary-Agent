from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin
from app.models.enums import DeliveryStatus, DigestLanguage, DigestPeriod, DigestStatus, enum_type
from app.models.recipient_rule import RecipientRule


class Digest(TimestampMixin, Base):
    """One issue of a digest for one recipient rule.

    Covers the half-open period `[period_start, period_end)`. Content, rule snapshot and
    configuration are immutable once finalized, which a database trigger enforces;
    resending creates a new revision.
    """

    __tablename__ = "digest"
    __table_args__ = (
        UniqueConstraint("period_start", "period_end", "recipient_rule_id", "revision"),
        CheckConstraint("period_end > period_start", name="period_order"),
        CheckConstraint("revision >= 1", name="revision_positive"),
        CheckConstraint(
            "status = 'draft' OR (finalized_at IS NOT NULL AND rule_snapshot IS NOT NULL"
            " AND content IS NOT NULL AND subject IS NOT NULL AND body_html IS NOT NULL"
            " AND body_text IS NOT NULL)",
            name="finalized_is_complete",
        ),
        CheckConstraint("status <> 'sent' OR sent_at IS NOT NULL", name="sent_has_time"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    recipient_rule_id: Mapped[int] = mapped_column(ForeignKey("recipient_rule.id"), index=True)
    period: Mapped[DigestPeriod] = mapped_column(enum_type(DigestPeriod, "digest_period"))
    period_start: Mapped[datetime]
    period_end: Mapped[datetime]
    revision: Mapped[int] = mapped_column(default=1, server_default="1")
    status: Mapped[DigestStatus] = mapped_column(
        enum_type(DigestStatus, "digest_status"),
        default=DigestStatus.DRAFT,
        server_default=DigestStatus.DRAFT.value,
    )
    language: Mapped[DigestLanguage] = mapped_column(enum_type(DigestLanguage, "digest_language"))

    # Rule as it was when the digest was finalized.
    rule_snapshot: Mapped[dict[str, Any] | None]
    # Structured items the templates render from.
    content: Mapped[dict[str, Any] | None]
    subject: Mapped[str | None] = mapped_column(Text)
    body_html: Mapped[str | None] = mapped_column(Text)
    body_text: Mapped[str | None] = mapped_column(Text)
    # Immutable processing configuration; legacy results remain unattributed.
    effective_config_hash: Mapped[str | None] = mapped_column(String(64))
    effective_config_id: Mapped[int | None] = mapped_column(ForeignKey("effective_config.id"))
    error_code: Mapped[str | None] = mapped_column(String(64))

    finalized_at: Mapped[datetime | None]
    sent_at: Mapped[datetime | None]

    recipient_rule: Mapped[RecipientRule] = relationship()
    deliveries: Mapped[list["Delivery"]] = relationship(
        back_populates="digest", cascade="all, delete-orphan", passive_deletes=True
    )


class Delivery(TimestampMixin, Base):
    """Sending one digest to one recipient. Retries reuse this row; they never add one."""

    __tablename__ = "delivery"
    __table_args__ = (
        UniqueConstraint("digest_id", "recipient"),
        CheckConstraint("attempts >= 0", name="attempts_non_negative"),
        CheckConstraint("status <> 'sent' OR sent_at IS NOT NULL", name="sent_has_time"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    digest_id: Mapped[int] = mapped_column(ForeignKey("digest.id", ondelete="CASCADE"))
    # Stored lowercase.
    recipient: Mapped[str] = mapped_column(String(320))
    status: Mapped[DeliveryStatus] = mapped_column(
        enum_type(DeliveryStatus, "delivery_status"),
        default=DeliveryStatus.PENDING,
        server_default=DeliveryStatus.PENDING.value,
    )
    attempts: Mapped[int] = mapped_column(default=0, server_default="0")
    # Gmail message id, or the outbox file for local delivery. Acceptance, not arrival.
    provider_message_id: Mapped[str | None] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_detail: Mapped[str | None] = mapped_column(Text)
    sent_at: Mapped[datetime | None]

    digest: Mapped[Digest] = relationship(back_populates="deliveries")
