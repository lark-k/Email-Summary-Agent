from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin
from app.models.enums import ExclusionKind, ResultSource, enum_type

if TYPE_CHECKING:
    from app.models.message import Message


class Exclusion(TimestampMixin, Base):
    """Marks a message as an ad or system notification. The message itself is never deleted."""

    __tablename__ = "exclusion"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    message_id: Mapped[int] = mapped_column(
        ForeignKey("message.id", ondelete="CASCADE"), unique=True
    )
    kind: Mapped[ExclusionKind] = mapped_column(enum_type(ExclusionKind, "exclusion_kind"))
    # Code of the rule that matched, e.g. `list_unsubscribe_bulk`.
    rule: Mapped[str] = mapped_column(String(64))
    # What matched, e.g. the blocked domain or keyword.
    detail: Mapped[str | None] = mapped_column(Text)
    source: Mapped[ResultSource] = mapped_column(
        enum_type(ResultSource, "result_source"),
        default=ResultSource.LIVE,
        server_default=ResultSource.LIVE.value,
    )

    message: Mapped["Message"] = relationship(back_populates="exclusion")
