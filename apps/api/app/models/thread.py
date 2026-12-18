from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import EMPTY_ARRAY, Base, TimestampMixin
from app.models.enums import AssignmentSource, ThreadStatus, enum_type

if TYPE_CHECKING:
    from app.models.classification import Classification
    from app.models.customer import Customer
    from app.models.license import LicenseDecision
    from app.models.message import Message


class Thread(TimestampMixin, Base):
    """A conversation: the unit that is classified, summarized and counted."""

    __tablename__ = "thread"
    __table_args__ = (
        CheckConstraint(
            "assignment_source IS NULL OR assignment_source = 'manual' OR customer_id IS NOT NULL",
            name="assignment_has_customer",
        ),
        CheckConstraint(
            "NOT assignment_conflict OR (customer_id IS NULL AND assignment_source IS NULL)",
            name="conflict_unassigned",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    # Set when the thread comes from Gmail; local imports thread by message headers.
    gmail_thread_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    subject: Mapped[str | None] = mapped_column(Text)
    status: Mapped[ThreadStatus] = mapped_column(
        enum_type(ThreadStatus, "thread_status"),
        default=ThreadStatus.NEW,
        server_default=ThreadStatus.NEW.value,
    )
    # When an admin last claimed the thread; replayed with the mail to derive `status`.
    claimed_at: Mapped[datetime | None]
    first_message_at: Mapped[datetime | None]
    last_message_at: Mapped[datetime | None]
    # Latest kept customer mail; threads newer than their classification are classified.
    last_customer_message_at: Mapped[datetime | None] = mapped_column(index=True)
    # Ruled customer. Null when nobody matches or the rules disagree.
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customer.id"), index=True)
    # `manual` is kept when rules change. Email and domain are recomputed from the rules.
    assignment_source: Mapped[AssignmentSource | None] = mapped_column(
        enum_type(AssignmentSource, "assignment_source")
    )
    # Two rules named different customers. The thread stays unassigned.
    assignment_conflict: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    assignment_candidates: Mapped[list[int]] = mapped_column(
        ARRAY(Integer), default=list, server_default=EMPTY_ARRAY
    )

    messages: Mapped[list["Message"]] = relationship(
        back_populates="thread", order_by="Message.internal_date"
    )
    license_decision: Mapped["LicenseDecision | None"] = relationship(passive_deletes="all")
    classification: Mapped["Classification | None"] = relationship(back_populates="thread")
    customer: Mapped["Customer | None"] = relationship()
