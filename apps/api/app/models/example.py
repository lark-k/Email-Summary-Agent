"""Minimal example revisions and immutable example-set membership."""

from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class Example(Base):
    __tablename__ = "example"
    # Same expression Postgres stores for the functional GIN index, so `alembic check` matches it.
    __table_args__ = (
        Index(
            "ix_example_fulltext",
            text(
                "to_tsvector('simple'::regconfig, example_search_text("
                "(COALESCE(subject, ''::text) || ' '::text) || text))"
            ),
            postgresql_using="gin",
        ),
        Index(
            "ix_example_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        CheckConstraint("(disabled_at IS NULL) = (disabled_by_id IS NULL)", name="disabled_by"),
    )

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
    # Null until the async job embeds this text with the current model. A different
    # model or hash means the vector is stale and must not be searched.
    embedding: Mapped[list[float] | None] = mapped_column(Vector(1536))
    embedding_model: Mapped[str | None] = mapped_column(String(200))
    embedding_hash: Mapped[str | None] = mapped_column(String(64))
    created_by_id: Mapped[int] = mapped_column(ForeignKey("app_user.id"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    # A disabled example leaves the next candidate set; the active set keeps it until then.
    disabled_at: Mapped[datetime | None]
    disabled_by_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id"))
    # Set when retention removes the text. The label and the content hash stay.
    expired_at: Mapped[datetime | None]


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
