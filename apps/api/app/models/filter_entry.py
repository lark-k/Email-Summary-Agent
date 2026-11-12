from sqlalchemy import CheckConstraint, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin
from app.models.enums import FilterAction, FilterTarget, enum_type


class FilterEntry(TimestampMixin, Base):
    """An allow or block list entry kept in the database.

    The filters use these together with the lists from the environment. Senders and domains
    are stored lowercase; keywords as entered.
    """

    __tablename__ = "filter_entry"
    __table_args__ = (
        UniqueConstraint("action", "target", "value"),
        CheckConstraint("action = 'block' OR target <> 'keyword'", name="allow_has_no_keyword"),
        CheckConstraint("target = 'keyword' OR value = lower(value)", name="value_lowercase"),
        CheckConstraint("length(value) > 0", name="value_not_empty"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    action: Mapped[FilterAction] = mapped_column(enum_type(FilterAction, "filter_action"))
    target: Mapped[FilterTarget] = mapped_column(enum_type(FilterTarget, "filter_target"))
    value: Mapped[str] = mapped_column(String(320))
    created_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )
