"""Permanent partitions. A source deletion must not erase the evidence of prior use."""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class DatasetGroup(Base):
    __tablename__ = "dataset_group"
    __table_args__ = (
        UniqueConstraint("id", "purpose", "split_key"),
        CheckConstraint("purpose IN ('train', 'eval')", name="purpose"),
        CheckConstraint("fold BETWEEN 0 AND 4", name="fold"),
    )

    # Platform training uses id as its group. All License rows in this group share fold.
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    split_key: Mapped[str] = mapped_column(String(64), unique=True)
    purpose: Mapped[str] = mapped_column(String(16))
    fold: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class DatasetFingerprint(Base):
    __tablename__ = "dataset_fingerprint"
    __table_args__ = (
        Index("ix_dataset_fingerprint_keys", "lookup_keys", postgresql_using="gin"),
        UniqueConstraint("thread_id", "input_hash"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("dataset_group.id"), index=True)
    # Deliberately independent of the lifetimes of threads, annotations and frozen cases.
    thread_id: Mapped[int] = mapped_column(BigInteger, index=True)
    input_hash: Mapped[str] = mapped_column(String(64))
    lookup_keys: Mapped[list[str]]
    fingerprints: Mapped[dict[str, Any]]
