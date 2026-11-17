from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin
from app.models.enums import CategoryCode, Priority, enum_type

UNCLASSIFIED_CODE = CategoryCode.UNCLASSIFIED.value


class Category(TimestampMixin, Base):
    """A business category. `code` is permanent; `name` is English and `name_zh` is Chinese."""

    __tablename__ = "category"
    __table_args__ = (
        CheckConstraint(
            "code <> 'unclassified' OR archived_at IS NULL",
            name="unclassified_open",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # Stable identifier used by the model output. It is not edited after creation.
    code: Mapped[str] = mapped_column(String(64), unique=True)
    # English display name, kept verbatim for the seeded rows, e.g. `Invoice( Extend)`.
    name: Mapped[str] = mapped_column(String(100), unique=True)
    name_zh: Mapped[str] = mapped_column(Text, default="", server_default="")
    description_en: Mapped[str] = mapped_column(Text, default="", server_default="")
    description_zh: Mapped[str] = mapped_column(Text, default="", server_default="")
    sort_order: Mapped[int]
    # Set on the working copy. The active snapshot decides what classification still offers.
    archived_at: Mapped[datetime | None]

    priority_rule: Mapped["PriorityRule | None"] = relationship(back_populates="category")


class PriorityRule(TimestampMixin, Base):
    """Default priority of a category; a manual override on a thread takes precedence."""

    __tablename__ = "priority_rule"

    id: Mapped[int] = mapped_column(primary_key=True)
    category_id: Mapped[int] = mapped_column(
        ForeignKey("category.id", ondelete="CASCADE"), unique=True
    )
    priority: Mapped[Priority] = mapped_column(
        enum_type(Priority, "priority"),
        default=Priority.MEDIUM,
        server_default=Priority.MEDIUM.value,
    )

    category: Mapped[Category] = relationship(back_populates="priority_rule")
