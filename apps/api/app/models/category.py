from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin
from app.models.enums import CategoryCode, Priority, enum_type

UNCLASSIFIED_CODE = CategoryCode.UNCLASSIFIED.value


class Category(TimestampMixin, Base):
    """A business category. Names stay in English in both UI languages."""

    __tablename__ = "category"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Stable identifier used by the model output, fake model and UI.
    code: Mapped[str] = mapped_column(String(64), unique=True)
    # Original display name, kept verbatim, e.g. `Invoice( Extend)`.
    name: Mapped[str] = mapped_column(String(100), unique=True)
    description_en: Mapped[str] = mapped_column(Text, default="", server_default="")
    description_zh: Mapped[str] = mapped_column(Text, default="", server_default="")
    sort_order: Mapped[int]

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
