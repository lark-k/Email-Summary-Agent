from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, Column, ForeignKey, String, Table, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin
from app.models.enums import DigestLanguage, DigestPeriod, enum_type

if TYPE_CHECKING:
    from app.models.category import Category
    from app.models.customer import Customer
    from app.models.mail_group import MailGroup


recipient_rule_group = Table(
    "recipient_rule_group",
    Base.metadata,
    Column(
        "recipient_rule_id",
        ForeignKey("recipient_rule.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("mail_group_id", ForeignKey("mail_group.id"), primary_key=True),
)

recipient_rule_category = Table(
    "recipient_rule_category",
    Base.metadata,
    Column(
        "recipient_rule_id",
        ForeignKey("recipient_rule.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("category_id", ForeignKey("category.id"), primary_key=True),
)

recipient_rule_customer = Table(
    "recipient_rule_customer",
    Base.metadata,
    Column(
        "recipient_rule_id",
        ForeignKey("recipient_rule.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("customer_id", ForeignKey("customer.id"), primary_key=True),
)


class RecipientRule(TimestampMixin, Base):
    """Who receives which digest.

    Every chosen side must match, and any chosen value on that side is enough.
    A side with nothing chosen is open. `include_unassigned` is its own customer
    choice for threads that have no customer; leaving customers empty does not
    imply it. Each rule still produces its own digest when recipients overlap.
    """

    __tablename__ = "recipient_rule"
    __table_args__ = (CheckConstraint("cardinality(recipients) > 0", name="has_recipients"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    period: Mapped[DigestPeriod] = mapped_column(enum_type(DigestPeriod, "digest_period"))
    # Stored lowercase.
    recipients: Mapped[list[str]]
    language: Mapped[DigestLanguage] = mapped_column(
        enum_type(DigestLanguage, "digest_language"),
        default=DigestLanguage.EN,
        server_default=DigestLanguage.EN.value,
    )
    skip_if_empty: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    enabled: Mapped[bool] = mapped_column(default=True, server_default=text("true"))
    # Threads with no customer. Combined with `customers` it matches either.
    include_unassigned: Mapped[bool] = mapped_column(default=False, server_default=text("false"))

    groups: Mapped[list["MailGroup"]] = relationship(secondary=recipient_rule_group)
    categories: Mapped[list["Category"]] = relationship(secondary=recipient_rule_category)
    customers: Mapped[list["Customer"]] = relationship(secondary=recipient_rule_customer)
