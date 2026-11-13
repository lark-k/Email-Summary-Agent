"""Minimal example revisions and immutable example-set membership."""

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class Example(Base):
    __tablename__ = "example"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    confirmation_id: Mapped[int] = mapped_column(
        ForeignKey("annotation_confirmation.id", ondelete="CASCADE"), index=True
    )
    thread_id: Mapped[int] = mapped_column(ForeignKey("thread.id", ondelete="CASCADE"), index=True)
    category: Mapped[str] = mapped_column(ForeignKey("category.code"))
    subject: Mapped[str | None] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    reason: Mapped[dict[str, Any] | None]
    redaction_policy: Mapped[dict[str, Any]]
    content_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_by_id: Mapped[int] = mapped_column(ForeignKey("app_user.id"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class ExampleSetVersion(Base):
    __tablename__ = "example_set_version"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True)
    # Only ids/hashes, never a second copy of example text.
    snapshot: Mapped[dict[str, Any]]
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class ExampleSetMember(Base):
    __tablename__ = "example_set_member"
    __table_args__ = (
        UniqueConstraint("example_set_version_id", "position"),
        CheckConstraint("position >= 0", name="position_non_negative"),
    )

    example_set_version_id: Mapped[int] = mapped_column(
        ForeignKey("example_set_version.id"), primary_key=True
    )
    example_id: Mapped[int] = mapped_column(
        ForeignKey("example.id", ondelete="CASCADE"), primary_key=True
    )
    position: Mapped[int]
