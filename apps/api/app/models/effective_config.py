"""Immutable processing snapshots; mutable pointers are kept separately."""

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class PipelineVersion(Base):
    __tablename__ = "pipeline_version"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True)
    snapshot: Mapped[dict[str, Any]]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class EffectiveConfig(Base):
    __tablename__ = "effective_config"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    pipeline_version_id: Mapped[int] = mapped_column(ForeignKey("pipeline_version.id"))
    # F51 supplies the example-set table. None denotes the initial empty set.
    example_set_version_id: Mapped[int | None] = mapped_column(BigInteger)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True)
    snapshot: Mapped[dict[str, Any]]
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class ConfigState(Base):
    __tablename__ = "config_state"
    __table_args__ = (CheckConstraint("id = 1", name="singleton"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    active_id: Mapped[int] = mapped_column(ForeignKey("effective_config.id"))
    candidate_id: Mapped[int | None] = mapped_column(ForeignKey("effective_config.id"))
